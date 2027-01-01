# probeledger

Config-as-code endpoint probes with an SLO error-budget ledger. Python 3.11+,
standard library only — no dependencies to install.

Most uptime monitors tell you "down now". probeledger also keeps the books:
every probe lands in SQLite, and reports answer *how much error budget is
left* and *how fast it is burning* (multi-window burn-rate alerts in the
Google SRE style), not just whether the last check passed.

## Features

- **Probe kinds:** HTTP(S), TCP connect, DNS resolution, TLS certificate expiry
- **Conditions** (all must pass): expected status codes, body contains,
  body regex, JSON path equality (`$.status == "ok"`), header equality,
  max latency, minimum certificate days remaining
- **Config as code:** one TOML file, unknown keys rejected so a typo'd
  condition fails loudly instead of silently not being checked
- **Alert state machine:** page only after N consecutive failures, recover
  only after M consecutive successes; incidents recorded in a ledger
- **Maintenance windows:** results stored and shown, excluded from SLO
  ratios, never page
- **SLO math:** availability, error-budget remaining, burn rates for
  1h/6h/24h/3d/7d/30d, page/ticket burn alerts, latency p50/p95/p99
- **Webhooks:** generic JSON, Slack and Discord payload shapes
- **Reports:** text table, JSON, Prometheus exposition format, static HTML
  status page

## Quick start

```bash
git clone https://github.com/Clidyewarqwq/probeledger.git
cd probeledger

# demo target + demo config (two terminals, or background the server)
python3 examples/demo_server.py &
PYTHONPATH=src python3 -m probeledger -c examples/local.toml validate
PYTHONPATH=src python3 -m probeledger -c examples/local.toml check
PYTHONPATH=src python3 -m probeledger -c examples/local.toml report
```

Real output from that demo:

```text
ok: 1 endpoints, 0 webhooks, 0 maintenance windows
up   local-health                 36.3 ms status=200
endpoint                 state        avail   budget   burn1h     p95ms  samples
local-health             up        100.000%   100.0%     0.00      41.2        2
```

Or install it properly:

```bash
pip install .
probeledger -c probeledger.toml check
```

## Configuration

See [`examples/probeledger.toml`](examples/probeledger.toml) for a commented
config with HTTP/TCP/DNS endpoints, a webhook and a maintenance window.
Design rationale and alert thresholds are in [`docs/design.md`](docs/design.md).

## Commands

| Command | What it does |
| --- | --- |
| `validate` | Check the config file and exit |
| `check [--json] [--no-alerts]` | Probe every endpoint once; exit 1 if any is down |
| `watch [--iterations N]` | Probe each endpoint on its own interval |
| `report [--format text\|json\|prometheus\|html] [--out FILE]` | SLO report from stored history |
| `history [--endpoint NAME] [--limit N]` | Recent results as JSON lines |
| `incidents` | Incident ledger as JSON |
| `prune --days N` | Delete results older than N days |

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

21 tests, no network access needed (local HTTP/TCP fixtures).

## Known limits

- Single vantage point: a network partition at the probe host looks like
  every target being down. Run it somewhere you trust.
- JSONPath is a deliberate subset (`$.a.b[0].c`); no wildcards or filters.
- Availability is sample-based, not time-weighted; keep intervals regular.
- Webhook delivery is best-effort with no retry queue.

## Support

If this saved you time, USDT (TRC20) tips are welcome:
`TTdkQmdTAsDrD5cFfNEP3iV3W8T7P7sphG`

## License

MIT
