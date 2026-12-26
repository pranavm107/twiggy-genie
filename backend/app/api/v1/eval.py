"""Competition evaluation token endpoint: POST /api/eval/token."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.rate_limit import require_rate_limit
from app.database.session import get_db
from app.schemas.eval import EvalTokenRequest, EvalTokenResponse
from app.services.eval_service import issue_evaluation_token

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post(
    "/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[
        Depends(
            require_rate_limit(
                "eval_token",
                max_requests_attr="eval_rate_limit_max_requests",
                window_seconds_attr="eval_rate_limit_window_seconds",
            )
        )
    ],
)
def create_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> EvalTokenResponse:
    """Create a fresh isolated evaluation user with the given profile and return a Bearer JWT."""
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    return issue_evaluation_token(db, payload, ip_address=ip, user_agent=ua)

