import logging

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer

from . import repo, steam_openid
from .config import get_settings
from .discord import is_valid_webhook_url
from .repo import User
from .steam import SteamClient

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

app = FastAPI(title="Apex Friend Notifier")
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="app/static"), name="static")

SESSION_COOKIE = "session"


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(get_settings().session_secret, salt="session")


def _base_url(request: Request) -> str:
    """Public base URL for OpenID realm/return_to.

    Prefer the configured PUBLIC_BASE_URL; otherwise derive it from the incoming
    request (the Lambda Function URL host). Deriving at request time avoids a
    chicken-and-egg between creating the function and knowing its URL.
    """
    configured = get_settings().public_base_url.strip()
    if configured:
        return configured.rstrip("/")
    return str(request.base_url).rstrip("/")


def _set_session(resp: RedirectResponse, steam_id: str, request: Request) -> None:
    token = _serializer().dumps({"sid": steam_id})
    # Mark the cookie Secure whenever we're served over HTTPS (always true on a
    # Lambda Function URL), while keeping plain-HTTP local dev usable.
    secure = _base_url(request).lower().startswith("https")
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=60 * 60 * 24 * 30,
    )


def current_steam_id(request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    try:
        return _serializer().loads(token).get("sid")
    except BadSignature:
        return None


def require_user(request: Request) -> User | None:
    steam_id = current_steam_id(request)
    if steam_id is None:
        return None
    return repo.get_user(steam_id)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    if require_user(request):
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/auth/steam/login")
async def steam_login(request: Request):
    url = steam_openid.build_login_url(_base_url(request))
    return RedirectResponse(url, status_code=302)


@app.get("/auth/steam/callback")
async def steam_callback(request: Request):
    params = dict(request.query_params)
    steam_id = await steam_openid.verify_callback(params)
    if not steam_id:
        return RedirectResponse("/?error=auth_failed", status_code=302)
    repo.upsert_user(steam_id)
    resp = RedirectResponse("/dashboard", status_code=302)
    _set_session(resp, steam_id, request)
    return resp


@app.post("/auth/dev-login")
async def dev_login(request: Request, steam_id: str = Form(...)):
    """Bypass OpenID for local dev / tests. Disabled unless DEV_LOGIN=true."""
    if not get_settings().dev_login:
        return RedirectResponse("/?error=dev_login_disabled", status_code=302)
    repo.upsert_user(steam_id)
    resp = RedirectResponse("/dashboard", status_code=302)
    _set_session(resp, steam_id, request)
    return resp


@app.get("/logout")
async def logout():
    resp = RedirectResponse("/", status_code=302)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ---------------------------------------------------------------------------
# Dashboard & settings
# ---------------------------------------------------------------------------
@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = require_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    settings = get_settings()
    friends = repo.get_friends(user.steam_id)
    friends_data = [
        {
            "steam_id": f.friend_steam_id,
            "persona": f.friend_persona or f.friend_steam_id,
            "avatar": f.friend_avatar_url,
            "enabled": f.enabled,
            "in_target": f.last_gameid == settings.target_app_id,
        }
        for f in friends
    ]
    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "user": user,
            "friends": friends_data,
            "game_name": settings.target_game_name,
            "has_webhook": bool(user.discord_webhook_url),
        },
    )


@app.post("/settings/webhook")
async def set_webhook(request: Request, webhook_url: str = Form("")):
    user = require_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    # Reject anything that isn't a genuine Discord webhook URL. This is the
    # trust boundary for the URL the poller later POSTs to (SSRF guard).
    if not is_valid_webhook_url(webhook_url):
        return RedirectResponse("/dashboard?error=invalid_webhook", status_code=302)
    repo.set_webhook(user.steam_id, webhook_url)
    return RedirectResponse("/dashboard", status_code=302)


@app.post("/friends/sync")
async def sync_friends(request: Request):
    user = require_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    await _sync_friends(user.steam_id)
    return RedirectResponse("/dashboard", status_code=302)


@app.post("/friends/toggle")
async def toggle_friend(request: Request, friend_steam_id: str = Form(...), enabled: str = Form("")):
    user = require_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    repo.toggle_friend(user.steam_id, friend_steam_id, enabled == "on")
    return RedirectResponse("/dashboard", status_code=302)


async def _sync_friends(steam_id: str) -> int:
    """Fetch the user's friend list and upsert MonitoredFriend rows.

    Newly seen friends get last_gameid seeded to their *current* game so we only
    notify on transitions that happen after they were added. Existing friends
    keep their enabled flag and edge-detection state.
    """
    steam = SteamClient()
    friend_ids = await steam.get_friend_ids(steam_id)
    if not friend_ids:
        return 0
    summaries = {s.steam_id: s for s in await steam.get_summaries(friend_ids)}

    existing = {f.friend_steam_id: f for f in repo.get_friends(steam_id)}
    for fid in friend_ids:
        summary = summaries.get(fid)
        if fid in existing:
            f = existing[fid]
            if summary:
                f.friend_persona = summary.persona_name or f.friend_persona
                f.friend_avatar_url = summary.avatar_url or f.friend_avatar_url
                repo.save_friend(f)
        else:
            repo.save_friend(
                repo.MonitoredFriend(
                    user_steam_id=steam_id,
                    friend_steam_id=fid,
                    friend_persona=summary.persona_name if summary else "",
                    friend_avatar_url=summary.avatar_url if summary else "",
                    enabled=True,
                    # Seed with current game to avoid a false launch notification.
                    last_gameid=summary.gameid if summary else None,
                )
            )
    return len(friend_ids)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
