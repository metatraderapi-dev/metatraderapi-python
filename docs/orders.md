# Orders: always check state

**HTTP 200 does not mean the order was filled.** A broker refusal is HTTP 200 with the broker's
result code in `state`; `10009` is the only success.

```python
from metatraderapi import MetaTraderAPI, Operation, is_filled, describe_retcode

order = api.order_send("EURUSD", Operation.BUY, 0.01, stoploss=1.0800, takeprofit=1.0950, expert_id=42)
if not is_filled(order):
    print("refused:", order["state"], describe_retcode(order["state"]))
else:
    print("filled", order["ticket"], order["openPrice"])
```

- `volume` is in lots; `price`, `stoploss`, `takeprofit` are absolute prices; `slippage` is in points.
- `operation` is an `Operation`, a name (any case; spaces, `_` and `-` are ignored, so `"BUY_LIMIT"`,
  `" buy "` and `"buy-limit"` work) or the code 0-7; the SDK always sends the canonical name.
- `is_filled(order)` is True only when `state` is the number `10009` (`10009.0` and the string `"10009"` are
  accepted too; `10009.5` is not).
- Tickets, `num_bars`, `orders_per_page` and `page_number` must be integers (tickets >= 0, also as a digit
  string; the others >= 1);
  `get_quote_many` takes a list of names.
- Numbers are sent as plain decimals with at most 10 decimals; NaN and infinities are refused locally.
- Every `order_send` carries a `clientOrderId`. If you pass none, the SDK generates one (`mtapi-` + 24 hex
  characters). A resend with the same id returns the original result instead of opening a second order.
  Your own ids are checked locally against `^[A-Za-z0-9_.:-]{1,64}$`.
- `raise_on_reject=True` (per call, or on the client) raises `OrderRejected(retcode, order)` instead of
  returning a refused order.
- Close, modify and delete are not de-duplicated by the API: check `opened_orders()` before repeating one.

```python
api.order_modify(order["ticket"], stoploss=1.0810)
api.order_close(order["ticket"])  # lots=... for a partial close
api.order_delete(pending_ticket)
api.order_close_by(ticket, opposite_ticket)
```

Before sending: resolve the symbol with `symbol_list()`, round the volume to `volumeStep` from
`symbol_params()` (lots x 10000), check `is_trade_session()` and `required_margin()`.
