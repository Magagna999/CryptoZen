import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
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
app.add_middleware(CORSMiddleware, allow_origins=env.cors_origins.split(","), allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

dist = Path(env.frontend_dist)
if (dist / "index.html").exists():  # production: one process serves API + built UI
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = dist / path
        return FileResponse(f if path and f.is_file() else dist / "index.html")
