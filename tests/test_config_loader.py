from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.config_loader import load_credentials
from src.domain import ConfigValidationError


class TestConfigLoader(unittest.TestCase):
    def test_loads_valid_json_and_hides_secrets_in_repr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "creds.json"
            path.write_text(
                json.dumps({
                    "client_id": "id-123",
                    "client_secret": "secret-xyz",
                    "refresh_token": "refresh-999",
                }),
                encoding="utf-8",
            )
            creds = load_credentials(path)
            self.assertEqual(creds.client_id, "id-123")
            self.assertNotIn("secret-xyz", repr(creds))
            self.assertNotIn("refresh-999", repr(creds))

    def test_raises_when_file_missing(self) -> None:
        with self.assertRaises(ConfigValidationError):
            load_credentials(Path("/ruta/inexistente/creds.json"))

    def test_raises_when_required_fields_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "creds.json"
            path.write_text(json.dumps({"client_id": "solo-id"}), encoding="utf-8")
            with self.assertRaises(ConfigValidationError):
                load_credentials(path)
