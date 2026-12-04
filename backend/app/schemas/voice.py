"""Bounded read-only voice requests. No order/action schema is accepted."""
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class VoiceSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str
    snapshot_id: str = Field(pattern=r"^ds_[0-9a-f]{64}$")
    decision_id: Optional[str] = None
    sdp: Optional[str] = Field(default=None, min_length=1, max_length=65_536)

    @field_validator("request_id", "decision_id")
    @classmethod
    def uuid_identity(cls, value):
        return str(UUID(value)) if value is not None else None

    @field_validator("sdp")
    @classmethod
    def audio_offer(cls, value):
        if value is not None and (not value.startswith("v=0") or "m=audio " not in value or len(value.encode()) > 65_536):
            raise ValueError("A bounded WebRTC audio SDP offer is required")
        return value


class VoiceQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("A question is required")
        return value.strip()
