"""initial schema: users, friends, posts, comments, feed, interactions

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa  # Column types
from alembic import op  # Migration operations
from sqlalchemy.dialects import postgresql  # Postgres-specific types

revision = "0001"  # This revision id
down_revision = None  # First migration
branch_labels = None  # No branches
depends_on = None  # No dependencies

UUID = postgresql.UUID(as_uuid=True)  # Native uuid column type


def _role_enum(**kw):  # Reference to the user_role enum type
    return postgresql.ENUM("admin", "end_user", name="user_role", **kw)  # Enum definition


def _status_enum(**kw):  # Reference to the friend_status enum type
    return postgresql.ENUM("pending", "accepted", "declined", name="friend_status", **kw)  # Enum definition


def upgrade() -> None:
    bind = op.get_bind()  # Connection used to create enum types
    _role_enum().create(bind, checkfirst=True)  # CREATE TYPE user_role
    _status_enum().create(bind, checkfirst=True)  # CREATE TYPE friend_status

    op.create_table(  # users
        "users",
        sa.Column("user_id", UUID, primary_key=True),  # UUIDv7 key
        sa.Column("username", sa.String(32), nullable=False),  # Unique handle
        sa.Column("hashed_password", sa.String(255), nullable=False),  # Argon2 hash
        sa.Column("role", _role_enum(create_type=False), nullable=False, server_default="end_user"),  # RBAC role
        sa.Column("friend_count", sa.Integer, nullable=False, server_default="0"),  # Popularity counter
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),  # Account switch
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),  # UTC creation time
        sa.CheckConstraint("friend_count >= 0", name="ck_users_friend_count_nonneg"),  # Counter sanity
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)  # Unique handle index

    op.create_table(  # friends
        "friends",
        sa.Column("user_id", UUID, sa.ForeignKey("users.user_id"), primary_key=True),  # Requester / edge owner
        sa.Column("friend_id", UUID, sa.ForeignKey("users.user_id"), primary_key=True),  # Addressee
        sa.Column("status", _status_enum(create_type=False), nullable=False, server_default="pending"),  # Request state
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),  # Creation time
        sa.CheckConstraint("user_id <> friend_id", name="ck_friends_not_self"),  # No self edges
    )
    op.create_index("ix_friends_friend_id", "friends", ["friend_id"])  # Incoming-request lookups
    op.create_index("ix_friends_user_status", "friends", ["user_id", "status"])  # Friend-list lookups

    op.create_table(  # posts
        "posts",
        sa.Column("post_id", UUID, primary_key=True),  # UUIDv7 key
        sa.Column("author_id", UUID, sa.ForeignKey("users.user_id"), nullable=False),  # Author
        sa.Column("content", sa.String(255), nullable=False),  # VARCHAR(255)
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),  # UTC creation time
        sa.Column("deleted", sa.Boolean, nullable=False, server_default=sa.false()),  # Soft delete
        sa.CheckConstraint("char_length(content) >= 5", name="ck_posts_content_min_len"),  # Minimum 5 characters
    )
    op.create_index("ix_posts_created_at", "posts", ["created_at"])  # Window queries
    op.create_index("ix_posts_author_created", "posts", ["author_id", "created_at"])  # Pull-model queries

    op.create_table(  # comments
        "comments",
        sa.Column("comment_id", UUID, primary_key=True),  # UUIDv7 key
        sa.Column("post_id", UUID, sa.ForeignKey("posts.post_id"), nullable=False),  # Parent post
        sa.Column("author_id", UUID, sa.ForeignKey("users.user_id"), nullable=False),  # Commenter
        sa.Column("response_to_id", UUID, sa.ForeignKey("comments.comment_id"), nullable=True),  # Parent comment
        sa.Column("content", sa.String(255), nullable=False),  # Body
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),  # UTC creation time
        sa.Column("deleted", sa.Boolean, nullable=False, server_default=sa.false()),  # Soft delete
    )
    op.create_index("ix_comments_post_id", "comments", ["post_id"])  # List by post
    op.create_index("ix_comments_response_to_id", "comments", ["response_to_id"])  # Thread traversal

    op.create_table(  # feed
        "feed",
        sa.Column("owner_id", UUID, sa.ForeignKey("users.user_id"), primary_key=True),  # Feed owner
        sa.Column("feed_object", UUID, sa.ForeignKey("posts.post_id"), primary_key=True),  # Post shown
        sa.Column("engagement_rating_score", sa.Float, nullable=False, server_default="0"),  # Weighted engagement
        sa.Column("seen", sa.Boolean, nullable=False, server_default=sa.false()),  # Seen flag
    )
    op.create_index("ix_feed_feed_object", "feed", ["feed_object"])  # Rescoring lookups
    op.create_index("ix_feed_owner_score", "feed", ["owner_id", "engagement_rating_score"])  # Ranked reads

    op.create_table(  # interactions
        "interactions",
        sa.Column("interaction_id", UUID, primary_key=True),  # UUIDv7 key
        sa.Column("user_id", UUID, sa.ForeignKey("users.user_id"), nullable=False),  # Who
        sa.Column("post_id", UUID, sa.ForeignKey("posts.post_id"), nullable=False),  # Which post
        sa.Column("seconds", sa.Float, nullable=False),  # Dwell time
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),  # When
    )
    op.create_index("ix_interactions_user_id", "interactions", ["user_id"])  # Behaviour lookups
    op.create_index("ix_interactions_post_user", "interactions", ["post_id", "user_id"])  # Per-post aggregation


def downgrade() -> None:
    for table in ("interactions", "feed", "comments", "posts", "friends", "users"):  # Reverse dependency order
        op.drop_table(table)  # Drop the table (indexes go with it)
    bind = op.get_bind()  # Connection for enum cleanup
    _status_enum().drop(bind, checkfirst=True)  # DROP TYPE friend_status
    _role_enum().drop(bind, checkfirst=True)  # DROP TYPE user_role
