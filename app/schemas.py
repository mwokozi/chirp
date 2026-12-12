# -*- coding: utf-8 -*-
"""Request/response schemas (pydantic)."""
import re  # Username validation
import uuid  # UUID type
from datetime import datetime  # Timestamps
from typing import Literal, Optional  # Typing helpers

from pydantic import BaseModel, ConfigDict, Field, field_validator  # Pydantic essentials

from app.models import Role  # Role enum

USERNAME_RE = re.compile(r"^[a-z0-9_]{3,32}$")  # Lowercase handle rules


class RegisterIn(BaseModel):  # Registration payload
    username: str  # Desired handle
    password: str = Field(min_length=12, max_length=128)  # Length bounds (max also limits Argon2 DoS)

    @field_validator("username")  # Normalise and validate the handle
    @classmethod
    def _normalise(cls, value: str) -> str:
        value = value.strip().lower()  # Case-insensitive handles
        if not USERNAME_RE.fullmatch(value):  # Enforce charset and length
            raise ValueError("username must be 3-32 chars: a-z, 0-9, underscore")  # Validation error
        return value  # Normalised handle


class UserOut(BaseModel):  # Public user view
    model_config = ConfigDict(from_attributes=True)  # Allow ORM objects
    user_id: uuid.UUID  # Id
    username: str  # Handle
    role: Role  # Role


class FriendOut(BaseModel):  # Friend list entry
    username: str  # Friend's handle
    since: datetime  # When the edge was created


class FriendRequestIn(BaseModel):  # Send a friend request
    username: str  # Target handle

    @field_validator("username")  # Same normalisation as registration
    @classmethod
    def _normalise(cls, value: str) -> str:
        return value.strip().lower()  # Case-insensitive lookup


class FriendRequestOut(BaseModel):  # Incoming request entry
    username: str  # Who sent it
    created_at: datetime  # When it was sent


class RequestActionIn(BaseModel):  # Respond to a request
    action: Literal["accept", "decline"]  # What to do


class PostIn(BaseModel):  # New post
    model_config = ConfigDict(str_strip_whitespace=True)  # Count length after trimming
    content: str = Field(min_length=5, max_length=255)  # VARCHAR(5,255)


class PostOut(BaseModel):  # Post view
    model_config = ConfigDict(from_attributes=True)  # Allow ORM objects
    post_id: uuid.UUID  # Id
    author_id: uuid.UUID  # Author id
    content: str  # Body
    created_at: datetime  # UTC creation time


class CommentIn(BaseModel):  # New comment
    model_config = ConfigDict(str_strip_whitespace=True)  # Trim whitespace
    post_id: uuid.UUID  # Target post
    content: str = Field(min_length=1, max_length=255)  # Body
    response_to_id: Optional[uuid.UUID] = None  # Parent comment for replies


class CommentOut(BaseModel):  # Comment view
    model_config = ConfigDict(from_attributes=True)  # Allow ORM objects
    comment_id: uuid.UUID  # Id
    post_id: uuid.UUID  # Post
    author_id: uuid.UUID  # Author
    response_to_id: Optional[uuid.UUID]  # Parent comment
    content: str  # Body
    created_at: datetime  # UTC creation time


class InteractionIn(BaseModel):  # Dwell-time report
    post_id: uuid.UUID  # Post viewed
    seconds: float = Field(gt=0, le=3600)  # Time spent (bounded to resist abuse)


class FeedEntry(BaseModel):  # One feed row as returned to clients
    post_id: uuid.UUID  # Post id
    author_id: uuid.UUID  # Author id
    author_username: str  # Author handle
    content: str  # Body
    created_at: datetime  # UTC creation time
    score: float  # Engagement score
    seen: bool  # Already seen by the viewer


class RoleChangeIn(BaseModel):  # Admin: change a role
    role: Role  # New role
