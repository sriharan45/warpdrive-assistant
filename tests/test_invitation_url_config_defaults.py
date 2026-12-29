"""Security-sensitive configuration default regression tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.config import BackendSettings, load_backend_settings


class InvitationUrlConfigurationTests(unittest.TestCase):
    def test_backend_settings_default_hides_development_invitation_url(self) -> None:
        self.assertFalse(BackendSettings().expose_dev_invite_url)

    def test_loader_default_hides_development_invitation_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "backend.json"
            config_path.write_text("{}", encoding="utf-8")
            with patch.dict(os.environ, {"TINYLM_DISABLE_DOTENV": "true"}, clear=True):
                settings = load_backend_settings(config_path=config_path)
        self.assertFalse(settings.expose_dev_invite_url)

    def test_explicit_environment_opt_in_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "backend.json"
            config_path.write_text("{}", encoding="utf-8")
            with patch.dict(
                os.environ,
                {"TINYLM_DISABLE_DOTENV": "true", "EXPOSE_DEV_INVITE_URL": "true"},
                clear=True,
            ):
                settings = load_backend_settings(config_path=config_path)
        self.assertTrue(settings.expose_dev_invite_url)


if __name__ == "__main__":
    unittest.main()
