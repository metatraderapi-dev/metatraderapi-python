# Security policy

Please report security problems in this SDK or in MetaTrader API privately to
**support@metatraderapi.net**. Do not open a public issue for them.

Include what you found, how to reproduce it and the SDK version (`metatraderapi.__version__`).
Never send real API keys, management keys or broker passwords in a report; if one was exposed,
revoke it in the dashboard (https://app.metatraderapi.net/) and create a new one.

Real people read this address 7 days a week; the first response usually comes within a few hours.

Supported versions: the latest 1.x release receives security fixes.

## Handling keys

- API keys (`mt5api_...`) and management keys (`mt5mgmt_...`) are secrets. Keep them in environment
  variables or a secret store, never in source code, a browser, a mobile app or a public repository.
- For a front end, create an `accountScoped`, `readOnly` key (`ProvisioningClient.create_key`).
- The SDK sends keys only as headers, only to the `base_url` you configure, never follows redirects, and
  has no telemetry. Keys never appear in reprs, error messages or log records (websockets' DEBUG log shows
  `x-api-key: <redacted>`), and clients and streams refuse to be pickled.
