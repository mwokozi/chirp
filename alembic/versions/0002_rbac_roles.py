"""RBAC: Postgres roles app_admin (full DML) and app_end_user (restricted)

Revision ID: 0002
Revises: 0001
"""
from alembic import op  # Migration operations

from app.config import get_db_settings  # Role names and database name
from app.vault import read_secret_sync  # Role passwords live in Vault, never in the repo

revision = "0002"  # This revision id
down_revision = "0001"  # Previous revision
branch_labels = None  # No branches
depends_on = None  # No dependencies


def _literal(value: str) -> str:  # Escape a string for a SQL literal
    return "'" + value.replace("'", "''") + "'"  # Double single quotes


def upgrade() -> None:
    s = get_db_settings()  # Names
    secrets = read_secret_sync(s.vault_secret_path)  # {role: password}
    for role in (s.username, s.admin_username):  # Create or refresh both login roles
        pw = _literal(secrets[role])  # Escaped password literal
        op.execute(f"DO $body$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN CREATE ROLE {role} LOGIN PASSWORD {pw}; ELSE ALTER ROLE {role} LOGIN PASSWORD {pw}; END IF; END $body$;")  # Idempotent
        op.execute(f'GRANT CONNECT ON DATABASE "{s.name}" TO {role}')  # Allow connecting
        op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")  # Allow using the schema
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")  # Nobody but the owner may create objects

    u, a = s.username, s.admin_username  # Short aliases
    # ---- end_user: no DDL, no role changes, no hard deletes except feed housekeeping ----
    op.execute(f"GRANT SELECT, INSERT ON users, friends, posts, comments, interactions TO {u}")  # Read and create
    op.execute(f"GRANT UPDATE (friend_count) ON users TO {u}")  # Only the counter, never role/password/is_active
    op.execute(f"GRANT UPDATE (status) ON friends TO {u}")  # Respond to requests
    op.execute(f"GRANT UPDATE (deleted) ON posts TO {u}")  # Soft delete own posts
    op.execute(f"GRANT SELECT, INSERT, DELETE ON feed TO {u}")  # Fan-out and trimming
    op.execute(f"GRANT UPDATE (engagement_rating_score, seen) ON feed TO {u}")  # Rescoring and seen flag
    # ---- admin: full DML on every table (still no DDL; migrations use the owner role) ----
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {a}")  # Full DML


def downgrade() -> None:
    s = get_db_settings()  # Names
    for role in (s.username, s.admin_username):  # Remove both roles
        op.execute(f"DROP OWNED BY {role}")  # Revoke every privilege
        op.execute(f"DROP ROLE IF EXISTS {role}")  # Drop the role
