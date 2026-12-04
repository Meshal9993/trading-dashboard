"""Untrusted text/image analysis contracts. None authorizes an order."""
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SNAPSHOT_PATTERN = r"^ds_[0-9a-f]{64}$"


class VisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    snapshot_id: str = Field(pattern=SNAPSHOT_PATTERN)
    image_data_url: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    snapshot_id: str = Field(pattern=SNAPSHOT_PATTERN)
    question: str = Field(min_length=1, max_length=1000)
    decision_id: Optional[str] = None
    vision_id: Optional[str] = None

    @field_validator("question")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Enter a question about the saved context")
        return value

    @field_validator("decision_id", "vision_id")
    @classmethod
    def valid_id(cls, value):
        if value is not None:
            try:
                return str(UUID(value))
            except ValueError:
                raise ValueError("Evidence IDs must be UUIDs") from None
        return value


class VisionReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["BUY", "SELL", "HOLD"]
    crossover: Literal["up", "down", "none", "unreadable"]
    evidence: Literal["sufficient", "insufficient"]
    interpretation: str = Field(min_length=1, max_length=2000)

    @field_validator("interpretation")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Interpretation must contain text")
        return value


class ChatReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    answer_key: Literal["summary", "observations", "sma", "trades", "pnl", "decision", "insufficient_evidence"]
    evidence_refs: List[str] = Field(max_length=10)
    interpretation: str = Field(min_length=1, max_length=2000)

    @field_validator("interpretation")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Interpretation must contain text")
        return value
