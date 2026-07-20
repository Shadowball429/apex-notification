"""One polling pass: fetch friends' current games and notify on Apex launch.

Invoked periodically by EventBridge Scheduler (see handlers/poller.py). Edge
detection: we notify only on the transition (not-Apex -> Apex), never on a
friend who was already in Apex when we started observing them. State is stored
per (user, friend) in DynamoDB so repeated invocations don't re-fire.
"""
import logging
from datetime import datetime, timezone

from . import repo
from .config import get_settings
from .discord import send_game_launch_notification
from .steam import SteamClient

log = logging.getLogger("poller")


async def poll_once(steam: SteamClient | None = None) -> int:
    """Run one polling pass over all users. Returns number of notifications sent.

    Steam API calls are aggregated across users: we fetch the *union* of all
    monitored friends once (batched by 100), rather than once per user. This
    makes call volume scale with unique monitored friends instead of user count,
    which keeps us well under the daily API quota as the user base grows.
    """
    settings = get_settings()
    steam = steam or SteamClient()
    target_id = settings.target_app_id
    notifications = 0

    # 1. Gather eligible users' webhooks and the global set of unique friend ids.
    users = repo.get_pollable_users()
    if not users:
        return 0
    webhooks = {u.steam_id: u.discord_webhook_url for u in users}

    friends = repo.get_enabled_friends(set(webhooks.keys()))
    unique_ids = sorted({f.friend_steam_id for f in friends})
    if not unique_ids:
        return 0

    # 2. One batched fetch covering every user's friends at once.
    summaries = await steam.get_summaries(unique_ids)
    by_id = {s.steam_id: s for s in summaries}

    # 3. Edge detection is still per (user, friend): state lives on each row.
    for friend in friends:
        summary = by_id.get(friend.friend_steam_id)
        if summary is None:
            continue
        new_gameid = summary.gameid
        launched_apex = friend.last_gameid != target_id and new_gameid == target_id

        # Keep persona/avatar fresh.
        if summary.persona_name:
            friend.friend_persona = summary.persona_name
        if summary.avatar_url:
            friend.friend_avatar_url = summary.avatar_url
        friend.last_gameid = new_gameid

        if launched_apex:
            ok = await send_game_launch_notification(
                webhooks[friend.user_steam_id],
                summary.persona_name or friend.friend_persona or friend.friend_steam_id,
                settings.target_game_name,
                summary.avatar_url or friend.friend_avatar_url,
            )
            if ok:
                friend.last_notified_at = datetime.now(timezone.utc).isoformat()
                notifications += 1
                log.info(
                    "notified user=%s friend=%s",
                    friend.user_steam_id,
                    friend.friend_steam_id,
                )

        repo.save_friend(friend)

    return notifications
