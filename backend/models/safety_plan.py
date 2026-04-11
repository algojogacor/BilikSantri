from pydantic import BaseModel, Field


class SafetyPlanPayload(BaseModel):
    warning_signs: str = Field(default="", max_length=2000)
    calming_actions: str = Field(default="", max_length=2000)
    support_people: str = Field(default="", max_length=2000)
    grounding_dua: str = Field(default="", max_length=2000)
    reasons_to_stay: str = Field(default="", max_length=2000)
    emergency_steps: str = Field(default="", max_length=2000)


class SafetyPlanResponse(SafetyPlanPayload):
    id: str
    updated_at: str
    created_at: str
