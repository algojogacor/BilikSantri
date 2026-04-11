import json
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends

from backend.database import get_safety_plan_by_user, upsert_safety_plan
from backend.dependencies import require_role_santri
from backend.models.safety_plan import SafetyPlanPayload, SafetyPlanResponse
from backend.services.encryption import decrypt_text, encrypt_text

router = APIRouter(prefix="/api/safety-plan", tags=["Safety Plan"])


def _default_plan() -> dict:
    return {
        "warning_signs": "",
        "calming_actions": "",
        "support_people": "",
        "grounding_dua": "",
        "reasons_to_stay": "",
        "emergency_steps": "",
    }


@router.get("", response_model=SafetyPlanResponse)
async def get_safety_plan(
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    row = await get_safety_plan_by_user(current_user["id"])
    if not row:
        now = datetime.now(timezone.utc).isoformat()
        return SafetyPlanResponse(id="", created_at=now, updated_at=now, **_default_plan())

    payload = _default_plan()
    encrypted = row.get("plan_encrypted")
    if encrypted:
        try:
            payload.update(json.loads(decrypt_text(encrypted) or "{}"))
        except Exception:
            pass
    return SafetyPlanResponse(
        id=row["id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        **payload,
    )


@router.put("", response_model=SafetyPlanResponse)
async def save_safety_plan(
    payload: SafetyPlanPayload,
    current_user: Annotated[dict, Depends(require_role_santri)],
):
    existing = await get_safety_plan_by_user(current_user["id"])
    now = datetime.now(timezone.utc).isoformat()
    plan_id = existing["id"] if existing else str(uuid.uuid4())
    created_at = existing["created_at"] if existing else now

    await upsert_safety_plan(
        {
            "id": plan_id,
            "user_id": current_user["id"],
            "plan_encrypted": encrypt_text(payload.model_dump_json()),
            "created_at": created_at,
            "updated_at": now,
        }
    )

    return SafetyPlanResponse(
        id=plan_id,
        created_at=created_at,
        updated_at=now,
        **payload.model_dump(),
    )
