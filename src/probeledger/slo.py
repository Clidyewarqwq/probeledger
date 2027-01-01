"""SLO math: availability, error budget, multi-window burn rate, latency.

Burn rate = observed error ratio / budgeted error ratio. A burn rate of 1
consumes the budget exactly as fast as allowed; 14.4 burns a 30-day budget
in about two days, which is why fast-burn windows page and slow ones ticket.
Maintenance-window results are excluded from every ratio.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from .models import ProbeResult

WINDOWS = {  # label -> seconds
    "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600,
    "3d": 3 * 86400, "7d": 7 * 86400, "30d": 30 * 86400,
}

# (fast window, slow window, burn threshold, severity) - Google SRE style
BURN_ALERTS = [
    ("1h", "6h", 14.4, "page"),
    ("6h", "3d", 6.0, "page"),
    ("24h", "7d", 3.0, "ticket"),
    ("3d", "30d", 1.0, "ticket"),
]


def _counted(results: list[ProbeResult]) -> list[ProbeResult]:
    return [r for r in results if not r.maintenance]


def availability(results: list[ProbeResult]) -> float | None:
    counted = _counted(results)
    if not counted:
        return None
    return sum(1 for r in counted if r.ok) / len(counted)


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low, high = math.floor(rank), math.ceil(rank)
    if low == high:
        return ordered[int(rank)]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


@dataclass
class SloReport:
    endpoint: str
    target: float
    samples: int
    failures: int
    availability: float | None
    budget_remaining_ratio: float | None  # 1 = full budget, 0 = exhausted, <0 = over
    burn_rates: dict[str, float | None]
    alerts: list[dict]
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    latency_p99_ms: float | None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def burn_rate(results: list[ProbeResult], target: float, window_s: float,
              now: float) -> float | None:
    window = [r for r in _counted(results) if r.ts >= now - window_s]
    if not window:
        return None
    error_ratio = sum(1 for r in window if not r.ok) / len(window)
    return error_ratio / (1.0 - target)


def slo_report(endpoint: str, target: float, results: list[ProbeResult],
               now: float | None = None) -> SloReport:
    now = time.time() if now is None else now
    counted = _counted(results)
    avail = availability(results)
    failures = sum(1 for r in counted if not r.ok)
    budget = None
    if counted:
        allowed_failures = (1.0 - target) * len(counted)
        budget = 1.0 - failures / allowed_failures if allowed_failures else None
    burns = {label: burn_rate(results, target, secs, now)
             for label, secs in WINDOWS.items()}
    alerts = []
    for fast, slow, threshold, severity in BURN_ALERTS:
        f, s = burns.get(fast), burns.get(slow)
        if f is not None and s is not None and f >= threshold and s >= threshold:
            alerts.append({"severity": severity, "fast_window": fast,
                           "slow_window": slow, "threshold": threshold,
                           "fast_burn": round(f, 3), "slow_burn": round(s, 3)})
    lat = [r.latency_ms for r in counted]
    return SloReport(
        endpoint=endpoint, target=target, samples=len(counted), failures=failures,
        availability=avail, budget_remaining_ratio=budget, burn_rates=burns,
        alerts=alerts, latency_p50_ms=percentile(lat, 50),
        latency_p95_ms=percentile(lat, 95), latency_p99_ms=percentile(lat, 99))
