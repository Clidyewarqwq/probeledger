"""Load probeledger config from TOML (stdlib tomllib, Python 3.11+).

Example: see examples/probeledger.toml. Unknown keys are rejected so a typo
in a condition name fails loudly instead of silently not being checked.
"""
from __future__ import annotations

import tomllib
from datetime import datetime, timezone
from pathlib import Path

from .models import Config, Endpoint, MaintenanceWindow, Webhook

_ENDPOINT_KEYS = set(Endpoint.__dataclass_fields__) | {"target"}
_WEBHOOK_KEYS = set(Webhook.__dataclass_fields__)
_MAINT_KEYS = {"name", "start", "end", "endpoints"}


def _epoch(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    text = str(value).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_config(data: dict) -> Config:
    cfg = Config(db_path=str(data.get("db_path", "probeledger.db")))
    for raw in data.get("endpoints", []):
        unknown = set(raw) - _ENDPOINT_KEYS
        if unknown:
            raise ValueError(f"endpoint {raw.get('name', '?')}: unknown keys {sorted(unknown)}")
        item = dict(raw)
        if "target" in item:
            item["url"] = item.pop("target")
        if "json_equals" in item:
            item["json_equals_set"] = True
        cfg.endpoints.append(Endpoint(**item))
    for raw in data.get("webhooks", []):
        unknown = set(raw) - _WEBHOOK_KEYS
        if unknown:
            raise ValueError(f"webhook {raw.get('name', '?')}: unknown keys {sorted(unknown)}")
        cfg.webhooks.append(Webhook(**raw))
    for raw in data.get("maintenance", []):
        unknown = set(raw) - _MAINT_KEYS
        if unknown:
            raise ValueError(f"maintenance {raw.get('name', '?')}: unknown keys {sorted(unknown)}")
        cfg.maintenance.append(MaintenanceWindow(
            name=str(raw["name"]), start=_epoch(raw["start"]), end=_epoch(raw["end"]),
            endpoints=list(raw.get("endpoints", []))))
    errors = cfg.validate()
    if errors:
        raise ValueError("invalid config:\n- " + "\n- ".join(errors))
    return cfg


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as fh:
        return parse_config(tomllib.load(fh))
