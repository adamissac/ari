"""GET /api/v1/usage: the signed-in user's organization's plan and usage this month.

``org_id`` (optional) picks one of the user's organizations; the default is the user's
personal organization, else the first one they belong to. Not a member: 404. There is no
route that changes a plan: that is the operator command ``python -m backend.usage set-plan``.
"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Request

from backend import usage
from backend.api.deps import not_found, org_role, require_user
from backend.db import memberships, transaction, users
from shared.api import UsageSummary

router = APIRouter()


@router.get("/usage", response_model=UsageSummary)
def get_usage(request: Request, org_id: str | None = None) -> UsageSummary:
    with transaction() as conn:
        user = require_user(conn, request)
        if org_id is None:
            personal = conn.execute(
                sa.select(users.c.personal_org_id).where(users.c.id == user.id)
            ).scalar_one_or_none()
            org_id = personal if personal and org_role(conn, user.id, personal) else None
        if org_id is None:
            org_id = conn.execute(
                sa.select(memberships.c.org_id)
                .where(memberships.c.user_id == user.id)
                .order_by(memberships.c.org_id)
                .limit(1)
            ).scalar_one_or_none()
        if org_id is None or org_role(conn, user.id, org_id) is None:
            raise not_found("organization")
        return UsageSummary.model_validate(usage.summary(conn, org_id))
