"""Core data types shared by probes, storage, SLO math and reporting."""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Endpoint:
    name: str
    url: str = ""
    kind: str = "http"                 # http | tcp | dns | tls
    interval_s: float = 60.0
    timeout_s: float = 5.0
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    # conditions (all configured conditions must pass)
    expect_status: list[int] = field(default_factory=lambda: [200])
    body_contains: str = ""
    body_regex: str = ""
    json_path: str = ""                # e.g. $.status or $.data.items[0].id
    json_equals: Any = None
    json_equals_set: bool = False
    header_equals: dict[str, str] = field(default_factory=dict)
    max_latency_ms: float | None = None
    min_cert_days: float | None = None
    dns_expect: str = ""               # substring expected in resolved addresses
    # alerting / SLO
    failure_threshold: int = 3
    success_threshold: int = 2
    slo_target: float = 0.99           # e.g. 0.999
    group: str = "default"
    tags: list[str] = field(default_factory=list)

    def validate(self) -> list[str]:
        errs: list[str] = []
        if not self.name.strip():
            errs.append("endpoint name must not be empty")
        if self.kind not in ("http", "tcp", "dns", "tls"):
            errs.append(f"{self.name}: kind must be http|tcp|dns|tls, got {self.kind!r}")
        if not self.url:
            errs.append(f"{self.name}: url/target is required")
        if self.kind == "http" and not self.url.startswith(("http://", "https://")):
            errs.append(f"{self.name}: http url must start with http:// or https://")
        if self.interval_s <= 0:
            errs.append(f"{self.name}: interval_s must be > 0")
        if self.timeout_s <= 0:
            errs.append(f"{self.name}: timeout_s must be > 0")
        if not (0 < self.slo_target < 1):
            errs.append(f"{self.name}: slo_target must be in (0, 1)")
        if self.failure_threshold < 1 or self.success_threshold < 1:
            errs.append(f"{self.name}: thresholds must be >= 1")
        for s in self.expect_status:
            if not (100 <= int(s) <= 599):
                errs.append(f"{self.name}: expect_status {s} out of range")
        return errs


@dataclass
class MaintenanceWindow:
    name: str
    start: float   # epoch seconds, inclusive
    end: float     # epoch seconds, exclusive
    endpoints: list[str] = field(default_factory=list)  # empty = all

    def active(self, now: float, endpoint: str) -> bool:
        if not (self.start <= now < self.end):
            return False
        return not self.endpoints or endpoint in self.endpoints


@dataclass
class Webhook:
    name: str
    url: str
    style: str = "generic"   # generic | slack | discord
    headers: dict[str, str] = field(default_factory=dict)
    timeout_s: float = 5.0


@dataclass
class Config:
    endpoints: list[Endpoint] = field(default_factory=list)
    webhooks: list[Webhook] = field(default_factory=list)
    maintenance: list[MaintenanceWindow] = field(default_factory=list)
    db_path: str = "probeledger.db"

    def validate(self) -> list[str]:
        errs: list[str] = []
        names = [e.name for e in self.endpoints]
        if len(names) != len(set(names)):
            errs.append("endpoint names must be unique")
        if not self.endpoints:
            errs.append("at least one endpoint is required")
        for e in self.endpoints:
            errs.extend(e.validate())
        for w in self.webhooks:
            if w.style not in ("generic", "slack", "discord"):
                errs.append(f"webhook {w.name}: style must be generic|slack|discord")
            if not w.url.startswith(("http://", "https://")):
                errs.append(f"webhook {w.name}: url must be http(s)")
        for m in self.maintenance:
            if m.end <= m.start:
                errs.append(f"maintenance {m.name}: end must be after start")
        return errs

    def in_maintenance(self, endpoint: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return any(m.active(now, endpoint) for m in self.maintenance)


@dataclass
class ProbeResult:
    endpoint: str
    ts: float
    ok: bool
    latency_ms: float
    status: int | None = None
    error: str = ""
    checks: dict[str, bool] = field(default_factory=dict)
    detail: dict[str, Any] = field(default_factory=dict)
    maintenance: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ProbeResult":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})
