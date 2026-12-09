from __future__ import annotations

from typing import Any

from vap.api.deps import WorkspaceContext
from vap.models import AuditLog


def audit(
    ctx: WorkspaceContext,
    action: str,
    target_type: str | None = None,
    target_id: object | None = None,
    **data: Any,
) -> None:
    ctx.db.add(
        AuditLog(
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user.id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            data=data,
        )
    )
