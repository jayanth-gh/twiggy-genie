import secrets

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies import issue_token
from app.models import User
from app.routers.auth import hash_password
from app.schemas import EvalTokenRequest

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token")
def create_eval_token(
    payload: EvalTokenRequest,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    token, token_hash = issue_token()
    user = User(
        email=f"eval-{secrets.token_hex(16)}@twiggy.invalid",
        password_hash=hash_password(secrets.token_urlsafe(32)),
        city=payload.city,
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        token_hash=token_hash,
    )
    db.add(user)
    db.commit()
    return {"token": token}
