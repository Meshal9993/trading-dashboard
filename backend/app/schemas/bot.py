"""Validated controls for simulated automation; there is no brokerage adapter."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class BotStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str
    account_id: str = "live"
    symbol: Literal["AAPL"] = "AAPL"
    timeframe: Literal["1m", "5m", "15m", "1h", "1d"] = "1m"
    short_period: int = Field(default=3, ge=1, le=2000)
    long_period: int = Field(default=5, ge=1, le=2000)
    buy_quantity: int = Field(default=1, ge=1, le=1_000_000)
    sell_quantity: int = Field(default=1, ge=1, le=1_000_000)
    sell_all: bool = False

    @field_validator("request_id")
    @classmethod
    def valid_request_id(cls, value):
        try:
            return str(UUID(value))
        except ValueError:
            raise ValueError("Start request ID must be a UUID") from None

    @field_validator("account_id")
    @classmethod
    def valid_account(cls, value):
        if value == "live":
            return value
        try:
            return str(UUID(value))
        except ValueError:
            raise ValueError("Select live or an existing paper-replay account UUID") from None

    @model_validator(mode="after")
    def valid_periods(self):
        if self.short_period >= self.long_period:
            raise ValueError("Short SMA period must be smaller than long period")
        return self


class BotAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    image_data_url: str


class BotCaptureFailureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: Literal["capture_unavailable", "capture_failed", "snapshot_mismatch"] = "capture_failed"
