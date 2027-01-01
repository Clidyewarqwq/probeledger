# Design notes

## Why config-as-code
Endpoints, conditions and maintenance windows live in one TOML file that can
be reviewed in a pull request, unlike click-configured monitors whose state
only exists in a database. History and alert state live in SQLite.

## Alerting model
- A probe result is `ok` only if every configured condition passes.
- Pages require `failure_threshold` consecutive failures; recovery requires
  `success_threshold` consecutive successes. Single flaky probes do neither.
- Maintenance-window results are stored and shown, but excluded from SLO
  ratios and never move the alert state machine.

## Burn-rate alerts
Burn rate is observed error ratio divided by budgeted error ratio
(`1 - slo_target`). Alert pairs follow the Google SRE multi-window scheme:
1h+6h at 14.4x and 6h+3d at 6x page; 24h+7d at 3x and 3d+30d at 1x ticket.
Both windows must breach, which suppresses alerts from a single burst that
has already stopped.

## Known limits
- Single vantage point: a network partition at the probe host looks like
  every target being down.
- JSONPath subset only (`$.a.b[0].c`); no wildcards or filters by design.
- Availability is sample-based, not time-weighted; keep intervals regular
  for meaningful ratios.
