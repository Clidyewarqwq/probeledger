# Contributing

Python 3.11+, standard library only - please keep it that way.

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m probeledger -c examples/probeledger.toml validate
```

New probe kinds or conditions need a test with a local server or fixture;
tests must not depend on the public internet.
