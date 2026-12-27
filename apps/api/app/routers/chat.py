import json
import logging
import time
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.agent import run_agent
from app.db import get_db
from app.dependencies import get_current_user
from app.models import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["chat"])


class ChatHistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=50)
    confirmation_id: str | None = Field(default=None, max_length=36)


def _encode_event(event: dict[str, Any]) -> str:
    return f"event: {event['event']}\ndata: {json.dumps(event['data'], default=str)}\n\n"


@router.post("/chat")
def chat(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    request_started = time.perf_counter()
    user_id = user.id
    db.close()
    history = [message.model_dump() for message in payload.history]

    def stream() -> Iterator[str]:
        try:
            for event in run_agent(
                user_id,
                payload.message,
                history,
                payload.confirmation_id,
            ):
                yield _encode_event(event)
        except Exception:
            logger.exception("Chat agent stream failed")
            yield _encode_event(
                {
                    "event": "error",
                    "data": {"message": "The assistant could not complete this request. Please retry."},
                }
            )
        finally:
            duration_ms = (time.perf_counter() - request_started) * 1000
            logger.info("chat_request_complete duration_ms=%.2f", duration_ms)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
