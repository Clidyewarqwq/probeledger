"""Probes: HTTP(S), TCP connect, DNS resolution and TLS certificate expiry.

Every probe returns a ProbeResult and never raises for a target-side
failure; a refused connection is data (ok=False), not a crash.
"""
from __future__ import annotations

import socket
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse

from .conditions import evaluate_http
from .models import Endpoint, ProbeResult

_MAX_BODY = 1_000_000


def _host_port(target: str, default_port: int) -> tuple[str, int]:
    if "://" in target:
        p = urlparse(target)
        return p.hostname or "", p.port or default_port
    host, sep, port = target.rpartition(":")
    if sep and port.isdigit():
        return host, int(port)
    return target, default_port


def cert_days_remaining(host: str, port: int, timeout: float,
                        now: float | None = None) -> float:
    ctx = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            cert = tls.getpeercert()
    expires = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(
        tzinfo=timezone.utc)
    now = time.time() if now is None else now
    return (expires.timestamp() - now) / 86400.0


def probe_http(ep: Endpoint) -> ProbeResult:
    start = time.monotonic()
    ts = time.time()
    req = urllib.request.Request(
        ep.url, method=ep.method.upper(),
        data=ep.body.encode() if ep.body else None,
        headers={"User-Agent": "probeledger/0.1", **ep.headers})
    status, headers, body, error = None, {}, b"", ""
    try:
        with urllib.request.urlopen(req, timeout=ep.timeout_s) as resp:
            status, headers = resp.status, dict(resp.headers.items())
            body = resp.read(_MAX_BODY)
    except urllib.error.HTTPError as exc:      # non-2xx is still a response
        status, headers = exc.code, dict(exc.headers.items()) if exc.headers else {}
        body = exc.read(_MAX_BODY) if hasattr(exc, "read") else b""
    except Exception as exc:                    # DNS, TLS, timeout, refused
        error = f"{type(exc).__name__}: {exc}"
    latency = (time.monotonic() - start) * 1000.0
    if status is None:
        return ProbeResult(ep.name, ts, False, latency, None, error,
                           {"connected": False})
    cert_days = None
    if ep.min_cert_days is not None and ep.url.startswith("https://"):
        host, port = _host_port(ep.url, 443)
        try:
            cert_days = cert_days_remaining(host, port, ep.timeout_s)
        except Exception as exc:
            error = f"cert check failed: {exc}"
    checks, detail = evaluate_http(ep, status=status, headers=headers, body=body,
                                   latency_ms=latency, cert_days=cert_days)
    return ProbeResult(ep.name, ts, all(checks.values()), latency, status,
                       error, checks, detail)


def probe_tcp(ep: Endpoint) -> ProbeResult:
    start, ts = time.monotonic(), time.time()
    host, port = _host_port(ep.url, 80)
    try:
        with socket.create_connection((host, port), timeout=ep.timeout_s):
            pass
        latency = (time.monotonic() - start) * 1000.0
        checks = {"connected": True}
        if ep.max_latency_ms is not None:
            checks["latency"] = latency <= ep.max_latency_ms
        return ProbeResult(ep.name, ts, all(checks.values()), latency, None, "",
                           checks, {"host": host, "port": port})
    except Exception as exc:
        latency = (time.monotonic() - start) * 1000.0
        return ProbeResult(ep.name, ts, False, latency, None,
                           f"{type(exc).__name__}: {exc}", {"connected": False},
                           {"host": host, "port": port})


def probe_dns(ep: Endpoint) -> ProbeResult:
    start, ts = time.monotonic(), time.time()
    host = _host_port(ep.url, 53)[0] if "://" in ep.url else ep.url
    try:
        infos = socket.getaddrinfo(host, None)
        addresses = sorted({info[4][0] for info in infos})
        latency = (time.monotonic() - start) * 1000.0
        checks = {"resolved": bool(addresses)}
        if ep.dns_expect:
            checks["dns_expect"] = any(ep.dns_expect in a for a in addresses)
        return ProbeResult(ep.name, ts, all(checks.values()), latency, None, "",
                           checks, {"addresses": addresses})
    except Exception as exc:
        latency = (time.monotonic() - start) * 1000.0
        return ProbeResult(ep.name, ts, False, latency, None,
                           f"{type(exc).__name__}: {exc}", {"resolved": False})


def probe_tls(ep: Endpoint) -> ProbeResult:
    start, ts = time.monotonic(), time.time()
    host, port = _host_port(ep.url, 443)
    try:
        days = cert_days_remaining(host, port, ep.timeout_s)
        latency = (time.monotonic() - start) * 1000.0
        checks = {"tls": True}
        if ep.min_cert_days is not None:
            checks["cert_days"] = days >= ep.min_cert_days
        return ProbeResult(ep.name, ts, all(checks.values()), latency, None, "",
                           checks, {"host": host, "port": port, "cert_days": days})
    except Exception as exc:
        latency = (time.monotonic() - start) * 1000.0
        return ProbeResult(ep.name, ts, False, latency, None,
                           f"{type(exc).__name__}: {exc}", {"tls": False},
                           {"host": host, "port": port})


_PROBES = {"http": probe_http, "tcp": probe_tcp, "dns": probe_dns, "tls": probe_tls}


def probe(ep: Endpoint) -> ProbeResult:
    return _PROBES[ep.kind](ep)
