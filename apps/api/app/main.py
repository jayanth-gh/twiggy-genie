import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import database_status
from app import agent
from app.routers import auth, chat, commerce, eval
from app.routers.mcp import mcp_http_app, mcp_server

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    provider = agent.active_llm_provider()
    logger.info("llm_provider=%s", provider)
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie API", version="0.2.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(eval.router)
app.include_router(commerce.router)
app.include_router(chat.router)


@app.get("/health")
def health() -> dict[str, str | bool]:
    return {"status": "ok", **database_status()}


app.mount("/", mcp_http_app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.mcp_allowed_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Accept",
        "Authorization",
        "Content-Type",
        "Last-Event-ID",
        "MCP-Protocol-Version",
        "MCP-Session-Id",
    ],
    expose_headers=["MCP-Protocol-Version", "MCP-Session-Id", "WWW-Authenticate"],
)
