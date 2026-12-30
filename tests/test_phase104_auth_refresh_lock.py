"""Phase 104 regression tests for serialized refresh-token rotation."""

from __future__ import annotations

import unittest
import uuid
from unittest.mock import Mock

from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from backend.auth_routes import _load_refresh_token_for_update
from backend.models import RefreshToken


class TestAtomicRefreshRotation(unittest.TestCase):
    def test_refresh_lookup_requests_postgresql_row_lock(self) -> None:
        session = Mock()
        expected = RefreshToken(user_id=uuid.uuid4(), token_hash="a" * 64)
        session.scalar.return_value = expected

        result = _load_refresh_token_for_update(session, "a" * 64)

        self.assertIs(result, expected)
        statement = session.scalar.call_args.args[0]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        self.assertIn("FOR UPDATE", sql)
        self.assertIn("refresh_tokens.token_hash", sql)


if __name__ == "__main__":
    unittest.main()
