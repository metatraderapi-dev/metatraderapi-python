# Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                    # unit tests against a local mock server
MTAPI_KEY=... MTAPI_ID=... .venv/bin/pytest tests/test_live_smoke.py   # optional, read-only + one volume-0 order
```

The SDK sends no telemetry and contacts no host other than the `base_url` you give it.


## License

MIT, Copyright (c) 2026 Apex Vanguard Dynamics LLC.
