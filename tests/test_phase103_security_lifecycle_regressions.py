"""Phase 103 regression tests for recursive audit redaction and leased tenant shutdown."""
from __future__ import annotations

from collections import OrderedDict
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from backend.security import sanitize_audit_metadata
from backend.tenant_router import TenantClientManager, TenantClients


class TestRecursiveAuditMetadataRedaction(unittest.TestCase):
    def test_redacts_sensitive_keys_inside_arbitrarily_nested_lists(self) -> None:
        metadata = {
            "outer": [
                [
                    {"access_token": "synthetic-access-secret"},
                    {"details": [{"nested": [{"api_key": "synthetic-api-secret", "apiKey": "synthetic-camel-secret", "X-API-Key": "synthetic-header-secret"}]}]},
                ]
            ],
            "safe": [{"status": "ok"}],
        }

        cleaned = sanitize_audit_metadata(metadata)

        self.assertEqual(cleaned["outer"][0][0]["access_token"], "[REDACTED]")
        self.assertEqual(
            cleaned["outer"][0][1]["details"][0]["nested"][0]["api_key"],
            "[REDACTED]",
        )
        self.assertEqual(cleaned["safe"][0]["status"], "ok")
        self.assertNotIn("synthetic-access-secret", repr(cleaned))
        self.assertNotIn("synthetic-api-secret", repr(cleaned))\n        self.assertNotIn("synthetic-camel-secret", repr(cleaned))\n        self.assertNotIn("synthetic-header-secret", repr(cleaned))


class TestTenantClientManagerShutdown(unittest.TestCase):
    def test_close_all_defers_disposal_for_active_lease(self) -> None:
        manager = TenantClientManager(
            settings=SimpleNamespace(tenant_pool_max_cached_clients=2)
        )
        engine = MagicMock()
        client = TenantClients(
            employee_id="synthetic-employee",
            engine=engine,
            session_factory=MagicMock(),
            memory_service=None,
            uri_fingerprint="synthetic-fingerprint",
            active_uses=1,
        )
        manager._cache = OrderedDict([("synthetic-employee", client)])

        # Model a request that already holds the client lease when shutdown begins.
        with patch.object(manager, "_resolve_internal", return_value=client):
            with manager.lease_for_employee(None, employee_id="00000000-0000-0000-0000-000000000001"):
                manager.close_all()
                self.assertEqual(manager.cached_count, 0)
                self.assertTrue(client.retired)
                self.assertFalse(client.is_closed)
                engine.dispose.assert_not_called()

        # lease_for_employee's finally block closes the retired client after release.
        self.assertTrue(client.is_closed)
        engine.dispose.assert_called_once_with()


if __name__ == "__main__":
    unittest.main(verbosity=2)
