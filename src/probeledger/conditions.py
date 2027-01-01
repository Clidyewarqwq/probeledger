"""Condition evaluation: status, body, regex, JSON path, headers, latency."""
from __future__ import annotations

import json
import re
from typing import Any

_TOKEN = re.compile(r"\.([A-Za-z0-9_-]+)|\[(\d+)\]|\['([^']+)'\]|\[\"([^\"]+)\"\]")


def json_path_get(document: Any, path: str) -> tuple[bool, Any]:
    """Resolve a small JSONPath subset: $.a.b[0].c, $['a b'].

    Returns (found, value). Wildcards/filters are intentionally unsupported;
    a health condition should name exactly one field.
    """
    if not path.startswith("$"):
        raise ValueError(f"json_path must start with '$': {path!r}")
    rest = path[1:]
    cur = document
    pos = 0
    while pos < len(rest):
        m = _TOKEN.match(rest, pos)
        if not m:
            raise ValueError(f"unsupported json_path syntax at {rest[pos:]!r} in {path!r}")
        key = next(g for g in m.groups() if g is not None)
        if m.group(2) is not None:
            idx = int(key)
            if not isinstance(cur, list) or not (-len(cur) <= idx < len(cur)):
                return False, None
            cur = cur[idx]
        else:
            if not isinstance(cur, dict) or key not in cur:
                return False, None
            cur = cur[key]
        pos = m.end()
    return True, cur


def evaluate_http(ep, *, status: int, headers: dict[str, str], body: bytes,
                  latency_ms: float, cert_days: float | None) -> tuple[dict[str, bool], dict[str, Any]]:
    checks: dict[str, bool] = {}
    detail: dict[str, Any] = {}
    checks["status"] = status in ep.expect_status
    text = body.decode("utf-8", "replace")
    if ep.body_contains:
        checks["body_contains"] = ep.body_contains in text
    if ep.body_regex:
        checks["body_regex"] = re.search(ep.body_regex, text) is not None
    if ep.json_path:
        try:
            doc = json.loads(text)
            found, value = json_path_get(doc, ep.json_path)
            detail["json_value"] = value if found else None
            checks["json_path"] = found and (not ep.json_equals_set or value == ep.json_equals)
        except (ValueError, json.JSONDecodeError) as exc:
            checks["json_path"] = False
            detail["json_error"] = str(exc)
    lower = {k.lower(): v for k, v in headers.items()}
    for name, expected in ep.header_equals.items():
        checks[f"header:{name.lower()}"] = lower.get(name.lower()) == expected
    if ep.max_latency_ms is not None:
        checks["latency"] = latency_ms <= ep.max_latency_ms
    if ep.min_cert_days is not None:
        checks["cert_days"] = cert_days is not None and cert_days >= ep.min_cert_days
        detail["cert_days"] = cert_days
    return checks, detail
