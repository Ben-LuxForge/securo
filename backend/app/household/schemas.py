"""Request and response bodies for /api/household."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

Method = Literal["A", "B", "C", "D", "E"]
ApproverPolicy = Literal["managers", "all_contributors"]


class SettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    exists: bool = True
    enabled: bool = False
    currency: str = "GBP"
    default_method: Method = "A"
    default_method_params: dict[str, Any] = Field(default_factory=dict)
    approver_policy: ApproverPolicy = "managers"
    match_tolerance_days: int = 3
    match_tolerance_pence: int = 0
    row_version: int = 0
    updated_at: Optional[datetime] = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The version the client read; 0 (or omitted) when no settings exist yet.
    row_version: int = Field(default=0, ge=0)
    enabled: Optional[bool] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    default_method: Optional[Method] = None
    default_method_params: Optional[dict[str, Any]] = None
    approver_policy: Optional[ApproverPolicy] = None
    match_tolerance_days: Optional[int] = Field(default=None, ge=0, le=31)
    match_tolerance_pence: Optional[int] = Field(default=None, ge=0)

    @field_validator("currency")
    @classmethod
    def _upper(cls, value: Optional[str]) -> Optional[str]:
        return value.upper() if value else value


class ParticipantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    user_id: Optional[uuid.UUID]
    group_member_id: Optional[uuid.UUID]
    colour: Optional[str]
    notes: Optional[str]
    sort_order: int
    archived_at: Optional[datetime]
    row_version: int
    created_at: datetime
    updated_at: datetime


class ParticipantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    user_id: Optional[uuid.UUID] = None
    group_member_id: Optional[uuid.UUID] = None
    colour: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: int = 0

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class ParticipantUpdate(BaseModel):
    """Labels only (proposal 8.4). Links can only be cleared, never repointed."""

    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    colour: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None
    archived: Optional[bool] = None
    clear_user_link: bool = False
    clear_group_member_link: bool = False

    @field_validator("name")
    @classmethod
    def _strip(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class OwnershipShare(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    participant_id: uuid.UUID
    share_bp: int = Field(ge=1, le=10000, description="Basis points: 10000 is 100%")


class OwnershipSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shares: list[OwnershipShare] = Field(default_factory=list, max_length=50)


class OwnershipRead(BaseModel):
    account_id: uuid.UUID
    shares: list[OwnershipShare]
