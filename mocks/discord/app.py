"""Mock Discord webhook receiver.

Accepts any /webhooks/... POST (mimicking Discord), records payloads in memory,
and exposes /__received so tests can assert what was sent.
"""
from fastapi import FastAPI, Request

app = FastAPI(title="Mock Discord")

RECEIVED: list[dict] = []


@app.post("/webhooks/{path:path}")
async def receive(path: str, request: Request):
    body = await request.json()
    RECEIVED.append({"path": path, "body": body})
    return {"ok": True}  # Discord returns 204; 200 is also accepted by our client


@app.get("/__received")
async def received():
    return {"count": len(RECEIVED), "items": RECEIVED}


@app.post("/__reset")
async def reset():
    RECEIVED.clear()
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
