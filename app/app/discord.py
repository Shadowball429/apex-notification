"""Send notifications to a user-supplied Discord webhook URL."""
from urllib.parse import urlparse

import httpx

# Discord serves webhooks only from these hosts. Restricting user-supplied URLs
# to this allowlist prevents SSRF: the poller Lambda POSTs to whatever URL a
# logged-in user stored, so an unrestricted value could target internal or
# arbitrary endpoints.
_ALLOWED_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "canary.discord.com",
        "ptb.discord.com",
    }
)


def is_valid_webhook_url(url: str) -> bool:
    """True only for a well-formed HTTPS Discord webhook URL.

    Parses the URL rather than prefix-matching so userinfo/host tricks
    (e.g. ``https://discord.com@evil.com/...``) cannot slip past.
    """
    if not url:
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        return False
    if (parsed.hostname or "").lower() not in _ALLOWED_WEBHOOK_HOSTS:
        return False
    return parsed.path.startswith("/api/webhooks/")


async def send_game_launch_notification(
    webhook_url: str, persona_name: str, game_name: str, avatar_url: str = ""
) -> bool:
    """Post a rich embed to the given Discord webhook. Returns success."""
    if not webhook_url:
        return False
    embed = {
        "title": f"🎮 {game_name} 起動！",
        "description": f"**{persona_name}** が {game_name} を起動しました。今なら誘えるかも？",
        "color": 0xDA292A,  # Apex red
    }
    if avatar_url:
        embed["thumbnail"] = {"url": avatar_url}
    payload = {"embeds": [embed]}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(webhook_url, json=payload)
        return resp.status_code in (200, 204)
    except httpx.HTTPError:
        return False
