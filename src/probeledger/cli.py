"""CLI: validate | check | watch | report | history | incidents | prune."""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from .alerts import AlertEngine
from .config import load_config
from .models import Config, ProbeResult
from .probes import probe
from .report import html_status, json_report, prometheus, text_report
from .slo import slo_report
from .store import Store


def run_once(config: Config, store: Store, engine: AlertEngine | None = None,
             only: set[str] | None = None) -> list[ProbeResult]:
    endpoints = [e for e in config.endpoints if not only or e.name in only]
    with ThreadPoolExecutor(max_workers=min(16, max(1, len(endpoints)))) as pool:
        results = list(pool.map(probe, endpoints))
    for ep, result in zip(endpoints, results):
        result.maintenance = config.in_maintenance(ep.name, result.ts)
        store.record(result)
        if engine is not None:
            event = engine.process(ep, result)
            if event:
                print(f"ALERT {event['event']}: {event['endpoint']} - {event['reason']}",
                      file=sys.stderr)
    return results


def _reports(config: Config, store: Store):
    reports, latest = [], {}
    for ep in config.endpoints:
        reports.append(slo_report(ep.name, ep.slo_target, store.results(ep.name)))
        latest[ep.name] = store.latest(ep.name)
    return reports, latest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="probeledger",
                                     description="Endpoint probes with an SLO error-budget ledger.")
    parser.add_argument("-c", "--config", default="probeledger.toml")
    parser.add_argument("--db", default=None, help="override db_path from config")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="validate config and exit")
    p_check = sub.add_parser("check", help="probe every endpoint once")
    p_check.add_argument("--json", action="store_true")
    p_check.add_argument("--no-alerts", action="store_true")
    p_watch = sub.add_parser("watch", help="probe on each endpoint's interval")
    p_watch.add_argument("--iterations", type=int, default=0,
                         help="stop after N rounds (0 = forever)")
    p_report = sub.add_parser("report", help="SLO report from stored history")
    p_report.add_argument("--format", choices=["text", "json", "prometheus", "html"],
                          default="text")
    p_report.add_argument("--out", default=None)
    p_hist = sub.add_parser("history", help="recent probe results as JSON lines")
    p_hist.add_argument("--endpoint", default=None)
    p_hist.add_argument("--limit", type=int, default=50)
    sub.add_parser("incidents", help="incident ledger as JSON")
    p_prune = sub.add_parser("prune", help="delete results older than N days")
    p_prune.add_argument("--days", type=float, required=True)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except Exception as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if args.command == "validate":
        print(f"ok: {len(config.endpoints)} endpoints, {len(config.webhooks)} webhooks, "
              f"{len(config.maintenance)} maintenance windows")
        return 0

    with Store(args.db or config.db_path) as store:
        if args.command == "check":
            engine = None if args.no_alerts else AlertEngine(config, store)
            results = run_once(config, store, engine)
            if args.json:
                print(json.dumps([r.to_dict() for r in results], indent=2))
            else:
                for r in results:
                    mark = "up  " if r.ok else "DOWN"
                    extra = f" ({r.error})" if r.error else ""
                    print(f"{mark} {r.endpoint:<24} {r.latency_ms:8.1f} ms "
                          f"status={r.status}{extra}")
            return 0 if all(r.ok or r.maintenance for r in results) else 1
        if args.command == "watch":
            engine = AlertEngine(config, store)
            due = {e.name: 0.0 for e in config.endpoints}
            rounds = 0
            try:
                while args.iterations == 0 or rounds < args.iterations:
                    now = time.monotonic()
                    ready = {name for name, t in due.items() if t <= now}
                    if ready:
                        run_once(config, store, engine, only=ready)
                        for ep in config.endpoints:
                            if ep.name in ready:
                                due[ep.name] = time.monotonic() + ep.interval_s
                        rounds += 1
                    if args.iterations and rounds >= args.iterations:
                        break
                    time.sleep(min(1.0, max(0.05, min(due.values()) - time.monotonic())))
            except KeyboardInterrupt:
                pass
            return 0
        if args.command == "report":
            reports, latest = _reports(config, store)
            rendered = {"text": lambda: text_report(reports, latest),
                        "json": lambda: json_report(reports),
                        "prometheus": lambda: prometheus(reports, latest),
                        "html": lambda: html_status(reports, latest)}[args.format]()
            if args.out:
                with open(args.out, "w", encoding="utf-8") as fh:
                    fh.write(rendered if rendered.endswith("\n") else rendered + "\n")
                print(f"wrote {args.out}")
            else:
                print(rendered)
            return 0
        if args.command == "history":
            for r in store.results(args.endpoint, limit=args.limit):
                print(json.dumps(r.to_dict()))
            return 0
        if args.command == "incidents":
            print(json.dumps(store.incidents(), indent=2))
            return 0
        if args.command == "prune":
            print(f"pruned {store.prune(args.days)} results older than {args.days} days")
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
