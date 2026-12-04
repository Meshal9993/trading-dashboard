"""Untrusted review contracts; a review never authorizes an order."""
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision_id: str
    vision_id: Optional[str] = None

    @field_validator("decision_id", "vision_id")
    @classmethod
    def valid_uuid(cls, value):
        if value is None:
            return value
        try:
            return str(UUID(value))
        except ValueError:
            raise ValueError("Decision and vision IDs must be UUIDs") from None


class ReviewerReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    verdict: Literal["APPROVE", "REJECT"]
    reason_code: Literal["supported", "unsupported_signal", "insufficient_cash", "insufficient_position",
                         "unsafe_quantity", "stale_snapshot", "invalid_proposal", "insufficient_evidence"]
    explanation: str = Field(min_length=1, max_length=2000)
    snapshot_id: str = Field(pattern=r"^ds_[0-9a-f]{64}$")
    decision_id: str
    action: Literal["BUY", "SELL", "HOLD"]
    quantity: int = Field(ge=0, le=1_000_000)

    @field_validator("decision_id")
    @classmethod
    def valid_decision_id(cls, value):
        try:
            return str(UUID(value))
        except ValueError:
            raise ValueError("Decision ID must be a UUID") from None

    @field_validator("explanation")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Reviewer explanation must contain text")
        return value

    @model_validator(mode="after")
    def consistent_verdict(self):
        if (self.verdict == "APPROVE") != (self.reason_code == "supported"):
            raise ValueError("Reviewer verdict and reason contradict each other")
        if self.action == "HOLD" and self.quantity != 0:
            raise ValueError("HOLD must have zero quantity")
        if self.action != "HOLD" and self.quantity == 0:
            raise ValueError("BUY and SELL require a positive whole-share quantity")
        return self
