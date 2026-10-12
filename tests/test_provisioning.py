import pytest

from metatraderapi import (
    AuthError,
    ConnectionNotReady,
    PaymentRequired,
    PermissionDenied,
    ProvisioningClient,
    RateLimited,
    SeatError,
    WaitTimeout,
)

from .mock_server import MGMT_KEY, SEAT, SEAT_VIEW


def test_bearer_header_only(prov, mock):
    prov.list_seats()
    req = mock.calls("/v1/seats")[0]
    assert req.headers["authorization"] == f"Bearer {MGMT_KEY}"
    assert "x-api-key" not in req.headers
    assert req.query == {}


def test_wrong_management_key(mock, sleeps):
    client = ProvisioningClient("mt5mgmt_wrong", base_url=mock.url, sleep=sleeps)
    with pytest.raises(AuthError) as info:
        client.balance()
    assert info.value.code == "invalid or revoked management key"
    assert sleeps.calls == []


def test_create_seat(prov, mock):
    created = prov.create_seat("ICMarketsSC-Demo", 12345678, "pw", platform="MT5", label="user-4711")
    assert created["seat"]["id"] == SEAT and created["apiKey"] == "mt5api_new"
    req = mock.calls("/v1/seats")[0]
    assert req.method == "POST"
    assert req.headers["content-type"] == "application/json"
    assert req.body == {
        "brokerServer": "ICMarketsSC-Demo",
        "brokerLogin": "12345678",
        "brokerPassword": "pw",
        "platform": "MT5",
        "label": "user-4711",
    }


def test_create_seat_private_hosting(prov, mock):
    prov.create_seat("Srv", "1", "pw", private_hosting=True, region="ash")
    assert mock.calls("/v1/seats")[0].body == {
        "brokerServer": "Srv",
        "brokerLogin": "1",
        "brokerPassword": "pw",
        "privateHosting": True,
        "region": "ash",
    }


def test_seat_crud_and_keys(prov, mock):
    assert prov.get_seat(SEAT)["status"] == "ACTIVE"  # the {seat} wrapper is removed
    assert prov.delete_seat(SEAT)["status"] == "DELETED"
    key = prov.create_key(SEAT, label="user-4711-frontend", read_only=True, account_scoped=True)
    assert key["readOnly"] and key["accountScoped"]
    req = mock.calls(f"/v1/seats/{SEAT}/keys")[0]
    assert req.body == {"label": "user-4711-frontend", "readOnly": True, "accountScoped": True}
    prov.create_key(SEAT)
    assert mock.calls(f"/v1/seats/{SEAT}/keys")[1].body == {}
    assert [r.method for r in mock.calls(f"/v1/seats/{SEAT}")] == ["GET", "DELETE"]


def test_seat_id_is_path_encoded(prov, mock):
    mock.add("GET", "/v1/seats/a%2Fb", body={"seat": SEAT_VIEW})
    prov.get_seat("a/b")
    assert mock.requests[-1].path == "/v1/seats/a%2Fb"
    with pytest.raises(ValueError):
        prov.get_seat("")


def test_billing_endpoints(prov, mock):
    prov.balance()
    assert prov.seat_capacity()["privateHostingAvailable"] is True
    prov.buy_seat_capacity(2, private_hosting=True)
    prov.release_seat_capacity(1)
    assert mock.calls("/v1/seat-capacity/buy")[0].body == {"count": 2, "privateHosting": True}
    assert mock.calls("/v1/seat-capacity/release")[0].body == {"count": 1}
    with pytest.raises(ValueError):
        prov.buy_seat_capacity(0)


def test_provisioning_not_retried_except_429(prov, mock, sleeps):
    mock.add("POST", "/v1/seats", status=503, body={"error": "BILLING_UNAVAILABLE"})
    with pytest.raises(ConnectionNotReady):
        prov.create_seat("Srv", "1", "pw")
    assert len(mock.calls("/v1/seats")) == 1
    mock.add("POST", "/v1/seats", status=402, body={"error": "PAYMENT_FAILED", "portalAt": "/x"})
    with pytest.raises(PaymentRequired):
        prov.create_seat("Srv", "1", "pw")
    mock.add("POST", "/v1/seats", status=403, body={"error": "SEAT_LIMIT", "message": "capped at 50 seats"})
    with pytest.raises(PermissionDenied):
        prov.create_seat("Srv", "1", "pw")
    assert sleeps.calls == []
    mock.add(
        "POST",
        "/v1/seats",
        status=429,
        body={"error": "RATE_LIMITED", "retryAfterSeconds": 1},
        headers={"retry-after": "1"},
    )
    assert prov.create_seat("Srv", "1", "pw")["apiKey"]
    assert sleeps.calls == [1.0]


def test_provisioning_auth_flood_not_retried(prov, mock, sleeps):
    mock.add(
        "GET",
        "/v1/balance",
        status=429,
        body={"error": "too many failed auth attempts -- slow down"},
        headers={"retry-after": "600"},
    )
    with pytest.raises(RateLimited):
        prov.balance()
    assert sleeps.calls == []


def test_wait_until_active(prov, mock, sleeps):
    path = f"/v1/seats/{SEAT}"
    for status in ("PENDING", "CONNECTING", "BUILDING_SERVER"):
        mock.add("GET", path, body={"seat": dict(SEAT_VIEW, status=status)})
    mock.add("GET", path, body={"seat": dict(SEAT_VIEW, status="ACTIVE")})
    seat = prov.wait_until_active(SEAT)
    assert seat["status"] == "ACTIVE"
    assert len(mock.calls(path)) == 4
    assert sleeps.calls == [3.0, 3.0, 3.0]


def test_wait_until_active_error(prov, mock):
    reason = "The broker refused the login: wrong login number or password for this server."
    mock.add("GET", f"/v1/seats/{SEAT}", body={"seat": dict(SEAT_VIEW, status="CONNECTING")})
    mock.add("GET", f"/v1/seats/{SEAT}", body={"seat": dict(SEAT_VIEW, status="ERROR", statusReason=reason)})
    with pytest.raises(SeatError) as info:
        prov.wait_until_active(SEAT)
    assert info.value.status == "ERROR" and info.value.status_reason == reason


def test_wait_until_active_timeout(mock):
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    client = ProvisioningClient(MGMT_KEY, base_url=mock.url, sleep=sleep, clock=lambda: now[0])
    mock.add("GET", f"/v1/seats/{SEAT}", body={"seat": dict(SEAT_VIEW, status="PENDING")}, times=100)
    with pytest.raises(WaitTimeout) as info:
        client.wait_until_active(SEAT, timeout_seconds=10, poll=3)
    assert isinstance(info.value, TimeoutError)
    assert info.value.last["status"] == "PENDING"
    assert slept == [3, 3, 3, 1]


def test_provisioning_other_429_not_retried(prov, mock, sleeps):
    mock.add("GET", "/v1/balance", status=429, body={"error": "too many pending purchases -- finish or wait"})
    with pytest.raises(RateLimited):
        prov.balance()
    assert len(mock.calls("/v1/balance")) == 1 and sleeps.calls == []


@pytest.mark.parametrize("count", [0, 101, -1, True, 2.0, "3"])
def test_capacity_count_validated_locally(prov, mock, count):
    with pytest.raises(ValueError):
        prov.buy_seat_capacity(count)
    with pytest.raises(ValueError):
        prov.release_seat_capacity(count)
    assert mock.requests == []


def test_capacity_count_bounds_accepted(prov, mock):
    prov.buy_seat_capacity(100)
    prov.release_seat_capacity(1)
    assert mock.calls("/v1/seat-capacity/buy")[0].body == {"count": 100}


@pytest.mark.parametrize("login", ["me@x.com", "", "12a4", "١٢٣", -5, True, None, 1.5, " "])
def test_broker_login_digits_only(prov, mock, login):
    with pytest.raises(ValueError):
        prov.create_seat("Srv", login, "pw")
    assert mock.requests == []


def test_broker_login_int_or_digit_string(prov, mock):
    prov.create_seat("Srv", 12345678, "pw")
    prov.create_seat("Srv", "87654321", "pw")
    assert [r.body["brokerLogin"] for r in mock.calls("/v1/seats")] == ["12345678", "87654321"]
    with pytest.raises(ValueError):
        prov.create_seat("Srv", " 87654321 ", "pw")  # not trimmed: refused


def test_repr_hides_management_key(prov):
    assert MGMT_KEY not in repr(prov)
