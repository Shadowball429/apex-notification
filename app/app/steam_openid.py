"""Steam OpenID 2.0 login flow.

Steam implements OpenID 2.0. The flow:
  1. Redirect the user to Steam's login endpoint with our return_to/realm.
  2. Steam redirects back with openid.* params; claimed_id contains the SteamID64.
  3. We verify authenticity by echoing the params back with mode=check_authentication.
"""
import re
from urllib.parse import urlencode

import httpx

STEAM_OPENID_ENDPOINT = "https://steamcommunity.com/openid/login"
_CLAIMED_ID_RE = re.compile(r"https://steamcommunity\.com/openid/id/(\d+)")


def build_login_url(public_base_url: str) -> str:
    """URL to redirect the user's browser to in order to start login."""
    base = public_base_url.rstrip("/")
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "checkid_setup",
        "openid.return_to": f"{base}/auth/steam/callback",
        "openid.realm": base + "/",
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    return f"{STEAM_OPENID_ENDPOINT}?{urlencode(params)}"


async def verify_callback(query_params: dict[str, str]) -> str | None:
    """Verify the OpenID callback params with Steam. Returns SteamID64 or None."""
    claimed_id = query_params.get("openid.claimed_id", "")
    match = _CLAIMED_ID_RE.match(claimed_id)
    if not match:
        return None
    steam_id = match.group(1)

    # Echo params back to Steam for verification.
    verify_params = dict(query_params)
    verify_params["openid.mode"] = "check_authentication"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(STEAM_OPENID_ENDPOINT, data=verify_params)
    if resp.status_code == 200 and "is_valid:true" in resp.text:
        return steam_id
    return None
