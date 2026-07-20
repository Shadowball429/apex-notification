"""Thin async client for the Steam Web API.

The base URL is configurable so tests can point it at a mock server.
Only the two endpoints we need are implemented.
"""
from dataclasses import dataclass

import httpx

from .config import get_settings


@dataclass
class FriendSummary:
    steam_id: str
    persona_name: str
    avatar_url: str
    # gameid is present only when the friend is currently in a game and their
    # profile / game details are public. None otherwise.
    gameid: str | None
    game_name: str | None


class SteamClient:
    def __init__(self, api_key: str | None = None, base_url: str | None = None):
        settings = get_settings()
        self.api_key = api_key or settings.steam_api_key
        self.base_url = (base_url or settings.steam_api_base).rstrip("/")

    async def get_friend_ids(self, steam_id: str) -> list[str]:
        """Return the SteamID64s of a user's friends.

        Requires the target's friend list to be public. Returns [] on failure.
        """
        url = f"{self.base_url}/ISteamUser/GetFriendList/v1/"
        params = {"key": self.api_key, "steamid": steam_id, "relationship": "friend"}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                return []
            data = resp.json()
        friends = (data.get("friendslist") or {}).get("friends") or []
        return [f["steamid"] for f in friends if "steamid" in f]

    async def get_summaries(self, steam_ids: list[str]) -> list[FriendSummary]:
        """Return player summaries for up to 100 SteamID64s per call."""
        results: list[FriendSummary] = []
        url = f"{self.base_url}/ISteamUser/GetPlayerSummaries/v2/"
        async with httpx.AsyncClient(timeout=15) as client:
            for i in range(0, len(steam_ids), 100):
                batch = steam_ids[i : i + 100]
                params = {"key": self.api_key, "steamids": ",".join(batch)}
                resp = await client.get(url, params=params)
                if resp.status_code != 200:
                    continue
                players = (resp.json().get("response") or {}).get("players") or []
                for p in players:
                    results.append(
                        FriendSummary(
                            steam_id=str(p.get("steamid", "")),
                            persona_name=p.get("personaname", ""),
                            avatar_url=p.get("avatarmedium", "") or p.get("avatar", ""),
                            gameid=str(p["gameid"]) if p.get("gameid") else None,
                            game_name=p.get("gameextrainfo"),
                        )
                    )
        return results
