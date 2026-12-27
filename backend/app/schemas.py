"""Pydantic request/response schemas. Field names mirror the API contract exactly."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

Bucket = Literal["0-5", "6-10", "11+"]
ExtraType = Literal["wide", "noball"]
WicketType = Literal["bowled", "caught", "lbw", "stumped", "run out"]
ALLOWED_BAT_RUNS = {0, 1, 2, 3, 4, 6}


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    name: str = Field(min_length=2, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("Name must contain at least 2 characters")
        return cleaned

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes")
        return value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    role: str


class AuthResponse(BaseModel):
    token: str
    user: UserOut


class PredictionCreate(BaseModel):
    innings: int = Field(ge=1, le=2)
    over: int = Field(ge=1, le=50)
    bucket: Bucket


class ChatCreate(BaseModel):
    text: str = Field(min_length=1, max_length=280)

    @field_validator("text")
    @classmethod
    def clean_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty")
        return cleaned


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=300)

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("Question is too short")
        return cleaned


class ManualDeliveryRequest(BaseModel):
    """Optional body for admin-triggered simulation.

    ``runs`` means runs scored off the bat (0, 1, 2, 3, 4 or 6). For a wide,
    runs must be 0 and the delivery adds one extra run.
    """

    runs: int = 0
    extra_type: ExtraType | None = None
    is_wicket: bool = False
    wicket_type: WicketType | None = None

    @field_validator("runs")
    @classmethod
    def valid_runs(cls, value: int) -> int:
        if value not in ALLOWED_BAT_RUNS:
            raise ValueError("runs must be one of 0, 1, 2, 3, 4, 6")
        return value

    @model_validator(mode="after")
    def validate_combination(self) -> "ManualDeliveryRequest":
        if self.extra_type == "wide" and self.runs != 0:
            raise ValueError("A wide delivery cannot include runs off the bat")
        if self.is_wicket:
            if self.extra_type is not None:
                raise ValueError("Wickets are only supported on legal deliveries in this simulator")
            if self.wicket_type is None:
                raise ValueError("wicket_type is required when is_wicket is true")
        elif self.wicket_type is not None:
            raise ValueError("wicket_type requires is_wicket=true")
        return self
