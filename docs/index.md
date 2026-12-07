# metatraderapi Python SDK

[![PyPI](https://img.shields.io/pypi/v/metatraderapi)](https://pypi.org/project/metatraderapi/) [![Python](https://img.shields.io/pypi/pyversions/metatraderapi)](https://pypi.org/project/metatraderapi/) [![license](https://img.shields.io/badge/license-MIT-blue)](https://github.com/metatraderapi-dev/metatraderapi-python/blob/main/LICENSE)

Read and trade MT4 and MT5 accounts through [MetaTrader API](https://www.metatraderapi.net) with plain Python:
a REST client with a safe retry policy, an async WebSocket stream that reconnects by itself,
and a provisioning client for platforms that connect accounts for their own users.

MetaTrader is a trademark of MetaQuotes Ltd. MetaTrader API is not affiliated with MetaQuotes.

- Python 3.9+; dependencies: `requests`, `websockets>=13`.
- API docs: https://www.metatraderapi.net/docs/quickstart.md, all pages for LLMs and coding agents: https://www.metatraderapi.net/llms.txt
- Rules for coding agents using this SDK: [AGENTS.md](https://github.com/metatraderapi-dev/metatraderapi-python/blob/main/AGENTS.md)

```bash
pip install metatraderapi
```


## Quickstart

You need two values from the dashboard (https://app.metatraderapi.net/) or from the provisioning API:
the **API key** (`mt5api_...`) and the **account id** (a UUID). There is no sandbox: test with a broker
demo account.

```python
import os
from metatraderapi import MetaTraderAPI

api = MetaTraderAPI(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"])

print(api.ping())  # "pong": key, account and connection all work
summary = api.account_summary()
print(summary["equity"], summary["currency"], summary["synced"])

symbols = api.symbol_list()  # broker names, e.g. "EURUSD.m": never guess them
print(api.get_quote(symbols[0]))
```


## Links

- Website: https://www.metatraderapi.net
- Quickstart: https://www.metatraderapi.net/docs/quickstart.md
- Interactive API reference: https://app.metatraderapi.net/docs
- Full docs in one file (for AI coding assistants): https://www.metatraderapi.net/llms-full.txt
- Status: https://status.metatraderapi.net
- Support: support@metatraderapi.net, Telegram https://t.me/apisupport_en

Other official SDKs: [Node.js / TypeScript](https://github.com/metatraderapi-dev/metatraderapi-node), [Java](https://github.com/metatraderapi-dev/metatraderapi-java)
