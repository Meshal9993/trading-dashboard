"""Strict contracts for frozen, analysis-only paper-account decisions."""
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.services.sma import MAX_PERIOD


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    symbol: Literal["AAPL"] = "AAPL"
    account_id: str = "live"
    timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m"
    short_period: int = Field(default=3, ge=1, le=MAX_PERIOD)
    long_period: int = Field(default=5, ge=1, le=MAX_PERIOD)
    order_quantity: int = Field(default=1, ge=1, le=1_000_000)

    @field_validator("account_id")
    @classmethod
    def valid_account_id(cls, value):
        if value == "live":
            return value
        try:
            return str(UUID(value))
        except (ValueError, AttributeError) as error:
            raise ValueError("Account must be live or an existing replay-account UUID") from error

    @model_validator(mode="after")
    def valid_periods(self):
        if self.short_period >= self.long_period:
            raise ValueError("Short period must be smaller than long period")
        return self


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    snapshot_id: str = Field(pattern=r"^ds_[0-9a-f]{64}$")
    review: bool = False
    vision_id: Optional[str] = None

    @field_validator("vision_id")
    @classmethod
    def valid_vision_id(cls, value):
        if value is not None:
            try:
                return str(UUID(value))
            except ValueError:
                raise ValueError("Vision evidence must use a saved analysis UUID") from None
        return value

    @model_validator(mode="after")
    def vision_requires_review(self):
        if self.vision_id is not None and not self.review:
            raise ValueError("Vision evidence on the decision route requires review=true")
        return self


class ProviderDecision(BaseModel):
    """The provider proposes an action; Python decides whether it is valid."""

    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["BUY", "SELL", "HOLD"]
    quantity: int = Field(ge=0, le=1_000_000)
    explanation: str = Field(min_length=1, max_length=2000)

    @field_validator("explanation")
    @classmethod
    def nonblank_explanation(cls, value):
        if not value.strip():
            raise ValueError("Explanation must contain text")
        return value

    @model_validator(mode="after")
    def safe_quantity(self):
        if self.action == "HOLD" and self.quantity != 0:
            raise ValueError("HOLD must have zero quantity")
        if self.action in ("BUY", "SELL") and self.quantity == 0:
            raise ValueError("BUY and SELL require a positive whole-share quantity")
        return self
