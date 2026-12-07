# Authentication

| What | Where | SDK |
|---|---|---|
| API key `mt5api_...` | header `x-api-key` | `MetaTraderAPI(api_key, ...)`, `Stream(api_key, ...)` |
| Account id (UUID) | query `?id=` | `MetaTraderAPI(api_key, account_id)`; every method also takes `account_id=` |
| Management key `mt5mgmt_...` | `Authorization: Bearer ...` | `ProvisioningClient(management_key)` |

A key without `accountScoped` can address every account of the same customer, so one client can serve
several accounts:

```python
multi = MetaTraderAPI(key)  # no default account
multi.account_summary(account_id=account_a)
multi.account_summary(account_id=account_b)
```

Keys are checked locally: an `mt5api_` key must contain only letters, digits, `_` and `-` (no spaces or
line breaks, e.g. from a file read without `.strip()`). A malformed key raises `InvalidCredentials`; the
message shows the key masked, never in full.

Never put an API key into a browser, a mobile app or a public repository. For a front end, create an
`accountScoped`, `readOnly` key with `ProvisioningClient.create_key(...)`.
