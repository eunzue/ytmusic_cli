from __future__ import annotations

import json
from pathlib import Path

from src.domain import ConfigValidationError, Credentials

REQUIRED_FIELDS = ("client_id", "client_secret", "refresh_token")


def load_credentials(file_path: Path) -> Credentials:
    if not file_path.exists() or not file_path.is_file():
        raise ConfigValidationError(f"No se encontró el fichero de credenciales: {file_path}")

    try:
        raw_data = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigValidationError(f"El fichero JSON está mal formado: {exc.msg}") from exc

    if not isinstance(raw_data, dict):
        raise ConfigValidationError("El fichero de credenciales debe contener un objeto JSON.")

    missing = [
        key
        for key in REQUIRED_FIELDS
        if not isinstance(raw_data.get(key), str) or not raw_data[key].strip()
    ]
    if missing:
        raise ConfigValidationError(
            f"Faltan campos obligatorios o están vacíos: {', '.join(missing)}"
        )

    return Credentials(
        client_id=raw_data["client_id"].strip(),
        client_secret=raw_data["client_secret"].strip(),
        refresh_token=raw_data["refresh_token"].strip(),
    )
