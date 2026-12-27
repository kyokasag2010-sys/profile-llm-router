# Contributing

A useful bug report includes a small synthetic profile, the command, the expected
target sequence and the observed sequence. Replace real endpoints, prompts and
credentials before sharing. Follow [SECURITY.md](SECURITY.md) for sensitive reports.

## Local checks

Use a fresh Python 3.11+ virtual environment in the repository root.

```sh
python -m pip install -e . ruff build
ruff check .
ruff format --check .
python -m unittest discover -s tests -v
python examples/smoke.py
python -m build
```

The HTTP tests use mock transports. The smoke test binds only to ephemeral loopback
ports. Neither needs access to a paid model.

## Making changes

The router uses the same policy loop for real calls and rehearsals. Keep provider
payloads in `profile_router/router.py` and operator validation in `config.py`.
For a routing change, include a regression test asserting which targets receive the
prompt. For an adapter change, test both successful parsing and an unusable response.
Update both guides when the public behavior changes.
