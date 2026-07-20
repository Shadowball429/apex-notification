"""Integration tests for the polling + notification pipeline.

Run against the mock Steam API and mock Discord receiver (see docker-compose.test.yml).
Exercises the core requirement: notify exactly once on the not-Apex -> Apex edge.
"""
import httpx
import pytest

from app import repo
from app.poller import poll_once
from app.steam import SteamClient

APEX = "1172470"
OWNER = "76561190000000001"
FRIEND = "76561190000000002"


def _set_friend_game(steam_url: str, gameid: str | None, name: str | None = None):
    httpx.post(
        f"{steam_url}/__set",
        json={"steamid": FRIEND, "personaname": "Alice", "gameid": gameid, "gameextrainfo": name},
        timeout=5,
    )


def _create_user_with_friend(discord_url: str, last_gameid: str | None):
    repo.upsert_user(OWNER)
    repo.set_webhook(OWNER, f"{discord_url}/webhooks/123/abc")
    repo.save_friend(
        repo.MonitoredFriend(
            user_steam_id=OWNER,
            friend_steam_id=FRIEND,
            friend_persona="Alice",
            enabled=True,
            last_gameid=last_gameid,
        )
    )


def _received(discord_url: str) -> dict:
    return httpx.get(f"{discord_url}/__received", timeout=5).json()


@pytest.mark.asyncio
async def test_notifies_on_apex_launch(steam_url, discord_url):
    # Friend starts NOT in Apex; we've observed that (last_gameid=None).
    _set_friend_game(steam_url, None)
    _create_user_with_friend(discord_url, last_gameid=None)
    steam = SteamClient(base_url=steam_url)

    # No launch yet -> no notification.
    sent = await poll_once(steam)
    assert sent == 0
    assert _received(discord_url)["count"] == 0

    # Friend launches Apex -> exactly one notification.
    _set_friend_game(steam_url, APEX, "Apex Legends")
    sent = await poll_once(steam)
    assert sent == 1
    rec = _received(discord_url)
    assert rec["count"] == 1
    body = rec["items"][0]["body"]
    assert "Apex" in body["embeds"][0]["title"]
    assert "Alice" in body["embeds"][0]["description"]


@pytest.mark.asyncio
async def test_no_duplicate_while_still_in_apex(steam_url, discord_url):
    _set_friend_game(steam_url, APEX, "Apex Legends")
    # We already know they're in Apex -> subsequent polls must NOT re-notify.
    _create_user_with_friend(discord_url, last_gameid=APEX)
    steam = SteamClient(base_url=steam_url)

    assert await poll_once(steam) == 0
    assert await poll_once(steam) == 0
    assert _received(discord_url)["count"] == 0


@pytest.mark.asyncio
async def test_renotifies_after_quitting_and_relaunching(steam_url, discord_url):
    _set_friend_game(steam_url, None)
    _create_user_with_friend(discord_url, last_gameid=None)
    steam = SteamClient(base_url=steam_url)

    _set_friend_game(steam_url, APEX, "Apex Legends")
    assert await poll_once(steam) == 1  # launch #1

    _set_friend_game(steam_url, None)  # quit
    assert await poll_once(steam) == 0

    _set_friend_game(steam_url, APEX, "Apex Legends")  # relaunch
    assert await poll_once(steam) == 1  # launch #2
    assert _received(discord_url)["count"] == 2


@pytest.mark.asyncio
async def test_other_game_does_not_notify(steam_url, discord_url):
    _set_friend_game(steam_url, None)
    _create_user_with_friend(discord_url, last_gameid=None)
    steam = SteamClient(base_url=steam_url)

    _set_friend_game(steam_url, "570", "Dota 2")  # not Apex
    assert await poll_once(steam) == 0
    assert _received(discord_url)["count"] == 0


class _CountingSteam(SteamClient):
    """Wraps SteamClient to record how many batched fetches happen and with what ids."""

    def __init__(self, base_url):
        super().__init__(base_url=base_url)
        self.calls = 0
        self.last_ids = None

    async def get_summaries(self, steam_ids):
        self.calls += 1
        self.last_ids = list(steam_ids)
        return await super().get_summaries(steam_ids)


@pytest.mark.asyncio
async def test_shared_friend_fetched_once_and_both_users_notified(steam_url, discord_url):
    # Two users both monitor the SAME friend, who is not yet in Apex.
    other_owner = "76561190000000009"
    _set_friend_game(steam_url, None)
    _create_user_with_friend(discord_url, last_gameid=None)  # user A (OWNER)
    repo.upsert_user(other_owner)
    repo.set_webhook(other_owner, f"{discord_url}/webhooks/999/xyz")
    repo.save_friend(
        repo.MonitoredFriend(
            user_steam_id=other_owner,
            friend_steam_id=FRIEND,
            enabled=True,
            last_gameid=None,
        )
    )

    steam = _CountingSteam(steam_url)
    _set_friend_game(steam_url, APEX, "Apex Legends")
    sent = await poll_once(steam)

    # Aggregation: the shared friend is fetched exactly once (not once per user)...
    assert steam.calls == 1
    assert steam.last_ids == [FRIEND]
    # ...and both users are notified.
    assert sent == 2
    assert _received(discord_url)["count"] == 2


@pytest.mark.asyncio
async def test_disabled_friend_is_ignored(steam_url, discord_url):
    _set_friend_game(steam_url, None)
    _create_user_with_friend(discord_url, last_gameid=None)
    repo.toggle_friend(OWNER, FRIEND, enabled=False)
    steam = SteamClient(base_url=steam_url)

    _set_friend_game(steam_url, APEX, "Apex Legends")
    assert await poll_once(steam) == 0
