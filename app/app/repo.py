"""DynamoDB data access layer.

Replaces the previous SQLAlchemy/SQLite ORM (db.py + models.py). Two tables:

  Users        PK: steam_id
  Friends      PK: user_steam_id, SK: friend_steam_id

Records are exposed as plain dataclasses so the rest of the app stays ignorant
of DynamoDB. The base URL / region / endpoint come from Settings so tests can
point at DynamoDB Local or moto.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache

import boto3
from boto3.dynamodb.conditions import Attr, Key

from .config import get_settings


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
@dataclass
class User:
    steam_id: str
    persona_name: str = ""
    avatar_url: str = ""
    discord_webhook_url: str = ""
    poll_enabled: bool = True
    created_at: str = field(default_factory=_now_iso)


@dataclass
class MonitoredFriend:
    user_steam_id: str
    friend_steam_id: str
    friend_persona: str = ""
    friend_avatar_url: str = ""
    enabled: bool = True
    # Last observed gameid (None when not in a game). Used for edge detection.
    last_gameid: str | None = None
    last_notified_at: str | None = None


# ---------------------------------------------------------------------------
# Table handles
# ---------------------------------------------------------------------------
@lru_cache
def _resource():
    settings = get_settings()
    kwargs = {"region_name": settings.aws_region}
    if settings.dynamodb_endpoint_url:
        kwargs["endpoint_url"] = settings.dynamodb_endpoint_url
    return boto3.resource("dynamodb", **kwargs)


def _users():
    return _resource().Table(get_settings().users_table)


def _friends():
    return _resource().Table(get_settings().friends_table)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------
def _user_from_item(item: dict) -> User:
    return User(
        steam_id=item["steam_id"],
        persona_name=item.get("persona_name", ""),
        avatar_url=item.get("avatar_url", ""),
        discord_webhook_url=item.get("discord_webhook_url", ""),
        poll_enabled=bool(item.get("poll_enabled", True)),
        created_at=item.get("created_at", ""),
    )


def _friend_from_item(item: dict) -> MonitoredFriend:
    return MonitoredFriend(
        user_steam_id=item["user_steam_id"],
        friend_steam_id=item["friend_steam_id"],
        friend_persona=item.get("friend_persona", ""),
        friend_avatar_url=item.get("friend_avatar_url", ""),
        enabled=bool(item.get("enabled", True)),
        last_gameid=item.get("last_gameid"),
        last_notified_at=item.get("last_notified_at"),
    )


def _friend_to_item(f: MonitoredFriend) -> dict:
    item = {
        "user_steam_id": f.user_steam_id,
        "friend_steam_id": f.friend_steam_id,
        "friend_persona": f.friend_persona,
        "friend_avatar_url": f.friend_avatar_url,
        "enabled": f.enabled,
    }
    # Omit null attributes rather than storing empty values.
    if f.last_gameid is not None:
        item["last_gameid"] = f.last_gameid
    if f.last_notified_at is not None:
        item["last_notified_at"] = f.last_notified_at
    return item


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
def get_user(steam_id: str) -> User | None:
    resp = _users().get_item(Key={"steam_id": steam_id})
    item = resp.get("Item")
    return _user_from_item(item) if item else None


def upsert_user(steam_id: str) -> User:
    """Create the user if absent (idempotent) and return it."""
    existing = get_user(steam_id)
    if existing:
        return existing
    user = User(steam_id=steam_id)
    _users().put_item(
        Item={
            "steam_id": user.steam_id,
            "persona_name": user.persona_name,
            "avatar_url": user.avatar_url,
            "discord_webhook_url": user.discord_webhook_url,
            "poll_enabled": user.poll_enabled,
            "created_at": user.created_at,
        },
        # Guard against a race where two requests create the same user.
        ConditionExpression=Attr("steam_id").not_exists(),
    )
    return user


def set_webhook(steam_id: str, webhook_url: str) -> None:
    _users().update_item(
        Key={"steam_id": steam_id},
        UpdateExpression="SET discord_webhook_url = :w",
        ExpressionAttributeValues={":w": webhook_url.strip()},
    )


def get_pollable_users() -> list[User]:
    """Users with polling enabled AND a configured Discord webhook."""
    resp = _users().scan(
        FilterExpression=Attr("poll_enabled").eq(True)
        & Attr("discord_webhook_url").ne("")
        & Attr("discord_webhook_url").exists()
    )
    return [_user_from_item(i) for i in resp.get("Items", [])]


# ---------------------------------------------------------------------------
# Monitored friends
# ---------------------------------------------------------------------------
def get_friends(user_steam_id: str) -> list[MonitoredFriend]:
    """All monitored friends for a user, sorted by persona (display order)."""
    resp = _friends().query(
        KeyConditionExpression=Key("user_steam_id").eq(user_steam_id)
    )
    friends = [_friend_from_item(i) for i in resp.get("Items", [])]
    friends.sort(key=lambda f: (f.friend_persona or f.friend_steam_id).lower())
    return friends


def get_friend(user_steam_id: str, friend_steam_id: str) -> MonitoredFriend | None:
    resp = _friends().get_item(
        Key={"user_steam_id": user_steam_id, "friend_steam_id": friend_steam_id}
    )
    item = resp.get("Item")
    return _friend_from_item(item) if item else None


def save_friend(f: MonitoredFriend) -> None:
    """Insert or fully overwrite a friend row."""
    _friends().put_item(Item=_friend_to_item(f))


def toggle_friend(user_steam_id: str, friend_steam_id: str, enabled: bool) -> None:
    _friends().update_item(
        Key={"user_steam_id": user_steam_id, "friend_steam_id": friend_steam_id},
        UpdateExpression="SET enabled = :e",
        ExpressionAttributeValues={":e": enabled},
        ConditionExpression=Attr("friend_steam_id").exists(),
    )


def get_enabled_friends(user_steam_ids: set[str]) -> list[MonitoredFriend]:
    """Enabled friends across the given users.

    Uses a Scan with an enabled filter, then narrows to the requested users in
    memory. At the current scale (hundreds of unique friends) this is cheap; a
    GSI keyed on `enabled` would be the next optimization if the table grows.
    """
    friends: list[MonitoredFriend] = []
    scan_kwargs = {"FilterExpression": Attr("enabled").eq(True)}
    while True:
        resp = _friends().scan(**scan_kwargs)
        for item in resp.get("Items", []):
            f = _friend_from_item(item)
            if f.user_steam_id in user_steam_ids:
                friends.append(f)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return friends
