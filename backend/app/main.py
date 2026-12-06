import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from urllib.parse import urlparse

from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import settings_store
from .api import router
from .config import env
from .db import SessionLocal, init_db
from .polymarket.service import markets
from .services import agent as agent_svc


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(agent_svc.sync_loop())
    with SessionLocal() as db:
        if settings_store.get_flag(db, "agent_running", False) and agent_svc.api_key(db):
            agent_svc.runner.start()
    yield
    task.cancel()
    await agent_svc.runner.stop("Agent stopped (server shutdown)")
    try:
        await markets.aclose()
    except RuntimeError:  # connections bound to an already-closed event loop: nothing left to clean up
        pass


app = FastAPI(title="CryptoScope AI", version="1.0.0", lifespan=lifespan)
ALLOWED_HOSTS = {h.strip().lower() for h in env.allowed_hosts.split(",") if h.strip()}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
CORS_LIST = {o.strip() for o in env.cors_origins.split(",") if o.strip()}


@app.middleware("http")
async def local_only_guard(request, call_next):
    """The API controls trading state, so refuse (1) foreign Host headers (DNS rebinding) and (2) state-changing requests
    whose Origin is another web site (a page you visit while the app runs must not be able to stop the agent or close positions)."""
    host = request.headers.get("host", "").lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": f"Host '{host}' not allowed (set ALLOWED_HOSTS to expose the app)"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).hostname not in LOCAL_HOSTS and origin not in CORS_LIST:
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origins=env.cors_origins.split(","), allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

dist = Path(env.frontend_dist)
if (dist / "index.html").exists():  # production: one process serves API + built UI
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = dist / path
        return FileResponse(f if path and f.is_file() else dist / "index.html")
