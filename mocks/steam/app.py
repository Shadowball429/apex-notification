"""Mock Steam Web API for local dev & tests.

Implements the two endpoints the app uses, plus a /__set endpoint so tests can
drive a friend into/out of a game to exercise edge detection.

State shape (in-memory):
  friends[owner_steamid] -> list[str] of friend steamids
  players[steamid] -> {"personaname", "avatarmedium", "gameid"(optional), "gameextrainfo"(optional)}
"""
from fastapi import FastAPI, Request
from pydantic import BaseModel

app = FastAPI(title="Mock Steam API")

# Seed with a small fixture so the app is usable out-of-the-box.
FRIENDS: dict[str, list[str]] = {
    "76561190000000001": ["76561190000000002", "76561190000000003"],
}
PLAYERS: dict[str, dict] = {
    "76561190000000001": {"personaname": "You", "avatarmedium": ""},
    "76561190000000002": {"personaname": "Alice", "avatarmedium": ""},
    "76561190000000003": {"personaname": "Bob", "avatarmedium": ""},
}


@app.get("/ISteamUser/GetFriendList/v1/")
async def get_friend_list(steamid: str, key: str = "", relationship: str = "friend"):
    friends = FRIENDS.get(steamid, [])
    return {"friendslist": {"friends": [{"steamid": f, "relationship": "friend"} for f in friends]}}


@app.get("/ISteamUser/GetPlayerSummaries/v2/")
async def get_player_summaries(steamids: str, key: str = ""):
    ids = [s for s in steamids.split(",") if s]
    players = []
    for sid in ids:
        p = PLAYERS.get(sid)
        if not p:
            continue
        players.append({"steamid": sid, **p})
    return {"response": {"players": players}}


# ---- test control endpoints ------------------------------------------------
class SetState(BaseModel):
    steamid: str
    personaname: str | None = None
    gameid: str | None = None
    gameextrainfo: str | None = None


@app.post("/__set")
async def set_state(state: SetState):
    """Set/clear a player's current game. gameid=null clears it."""
    p = PLAYERS.setdefault(state.steamid, {"personaname": state.steamid, "avatarmedium": ""})
    if state.personaname is not None:
        p["personaname"] = state.personaname
    if state.gameid:
        p["gameid"] = state.gameid
        p["gameextrainfo"] = state.gameextrainfo or "Unknown Game"
    else:
        p.pop("gameid", None)
        p.pop("gameextrainfo", None)
    return {"ok": True, "player": {"steamid": state.steamid, **p}}


@app.post("/__friends")
async def set_friends(request: Request):
    """Set the friend list for an owner: {"owner": id, "friends": [ids]}."""
    body = await request.json()
    FRIENDS[body["owner"]] = body["friends"]
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
