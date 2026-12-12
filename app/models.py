# -*- coding: utf-8 -*-
"""SQLModel table definitions."""
import uuid  # UUID type
from datetime import datetime, timezone  # Timestamps (always UTC)
from enum import Enum  # Python enums mapped to Postgres enums

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Float, Index, Integer, String, text  # Column types
from sqlalchemy import Enum as SAEnum  # Native Postgres enum type
from sqlmodel import Field, SQLModel  # SQLModel base and Field

from app.ids import new_uuid7  # UUIDv7 default factory


def utcnow() -> datetime:  # Timezone-aware current time
    return datetime.now(timezone.utc)  # UTC instant


def _ts(index: bool = False) -> Column:  # Fresh timestamptz column (Column objects can't be shared)
    return Column(DateTime(timezone=True), nullable=False, index=index)  # NOT NULL timestamptz


class Role(str, Enum):  # Application and RBAC roles
    admin = "admin"  # Full access
    end_user = "end_user"  # Restricted access


class FriendStatus(str, Enum):  # Lifecycle of a friend request
    pending = "pending"  # Sent, awaiting response
    accepted = "accepted"  # Friendship active
    declined = "declined"  # Rejected by the addressee


class User(SQLModel, table=True):  # Accounts
    __tablename__ = "users"  # Table name
    user_id: uuid.UUID = Field(default_factory=new_uuid7, primary_key=True)  # UUIDv7 primary key
    username: str = Field(sa_column=Column(String(32), nullable=False, unique=True, index=True))  # Unique lowercase handle
    hashed_password: str = Field(sa_column=Column(String(255), nullable=False))  # Argon2 hash
    role: Role = Field(default=Role.end_user, sa_column=Column(SAEnum(Role, name="user_role"), nullable=False, server_default="end_user"))  # RBAC role
    friend_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))  # Denormalised for the popularity check
    is_active: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default=text("true")))  # Soft account switch
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts())  # Creation time (UTC)


class Friend(SQLModel, table=True):  # Directed edge; accepted friendships are stored in both directions
    __tablename__ = "friends"  # Table name
    __table_args__ = (  # Constraints and indexes
        CheckConstraint("user_id <> friend_id", name="ck_friends_not_self"),  # No self-friending
        Index("ix_friends_user_status", "user_id", "status"),  # Fast "my friends" lookups
    )
    user_id: uuid.UUID = Field(foreign_key="users.user_id", primary_key=True)  # Requester (or owner of the accepted edge)
    friend_id: uuid.UUID = Field(foreign_key="users.user_id", primary_key=True, index=True)  # Addressee
    status: FriendStatus = Field(default=FriendStatus.pending, sa_column=Column(SAEnum(FriendStatus, name="friend_status"), nullable=False))  # Request state
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts())  # When the edge was created


class Post(SQLModel, table=True):  # Posts
    __tablename__ = "posts"  # Table name
    __table_args__ = (  # Constraints and indexes
        CheckConstraint("char_length(content) >= 5", name="ck_posts_content_min_len"),  # VARCHAR(5,255): minimum 5
        Index("ix_posts_author_created", "author_id", "created_at"),  # Pull-model and profile queries
    )
    post_id: uuid.UUID = Field(default_factory=new_uuid7, primary_key=True)  # UUIDv7 primary key
    author_id: uuid.UUID = Field(foreign_key="users.user_id")  # Author
    content: str = Field(sa_column=Column(String(255), nullable=False))  # VARCHAR(255) body
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(index=True))  # UTC creation time
    deleted: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false")))  # Soft delete flag


class Comment(SQLModel, table=True):  # Threaded comments
    __tablename__ = "comments"  # Table name
    comment_id: uuid.UUID = Field(default_factory=new_uuid7, primary_key=True)  # UUIDv7 primary key
    post_id: uuid.UUID = Field(foreign_key="posts.post_id", index=True)  # Parent post
    author_id: uuid.UUID = Field(foreign_key="users.user_id")  # Commenter
    response_to_id: uuid.UUID | None = Field(default=None, foreign_key="comments.comment_id", index=True)  # Parent comment, if a reply
    content: str = Field(sa_column=Column(String(255), nullable=False))  # Comment body
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts())  # UTC creation time
    deleted: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false")))  # Soft delete flag


class FeedItem(SQLModel, table=True):  # Materialised feed rows
    __tablename__ = "feed"  # Table name
    __table_args__ = (Index("ix_feed_owner_score", "owner_id", "engagement_rating_score"),)  # Ranked reads
    owner_id: uuid.UUID = Field(foreign_key="users.user_id", primary_key=True)  # Whose feed
    feed_object: uuid.UUID = Field(foreign_key="posts.post_id", primary_key=True, index=True)  # The post shown
    engagement_rating_score: float = Field(default=0.0, sa_column=Column(Float, nullable=False, server_default="0"))  # Weighted engagement
    seen: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false")))  # Has the owner seen it


class Interaction(SQLModel, table=True):  # Dwell-time events feeding engagement scoring
    __tablename__ = "interactions"  # Table name
    __table_args__ = (Index("ix_interactions_post_user", "post_id", "user_id"),)  # Per-post aggregation
    interaction_id: uuid.UUID = Field(default_factory=new_uuid7, primary_key=True)  # UUIDv7 primary key
    user_id: uuid.UUID = Field(foreign_key="users.user_id", index=True)  # Who interacted
    post_id: uuid.UUID = Field(foreign_key="posts.post_id")  # With which post
    seconds: float = Field(sa_column=Column(Float, nullable=False))  # Time spent
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts())  # When it happened
