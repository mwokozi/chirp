# -*- coding: utf-8 -*-
"""UUIDv7 helper: time-ordered identifiers that index well in Postgres."""
import uuid  # Standard-library UUID type accepted by SQLAlchemy/asyncpg

import uuid_utils  # Fast RFC 9562 UUIDv7 implementation


def new_uuid7() -> uuid.UUID:  # Build a fresh time-ordered id
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)  # Convert to a stdlib UUID through the raw bytes
