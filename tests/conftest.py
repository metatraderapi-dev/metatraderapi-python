from typing import Iterator, List

import pytest

from metatraderapi import MetaTraderAPI, ProvisioningClient

from .mock_server import ACCOUNT, API_KEY, MGMT_KEY, MockAPI


class SleepRecorder:
    def __init__(self) -> None:
        self.calls: List[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def mock() -> Iterator[MockAPI]:
    server = MockAPI()
    yield server
    server.close()


@pytest.fixture
def sleeps() -> SleepRecorder:
    return SleepRecorder()


@pytest.fixture
def api(mock: MockAPI, sleeps: SleepRecorder) -> Iterator[MetaTraderAPI]:
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, sleep=sleeps)
    yield client
    client.close()


@pytest.fixture
def prov(mock: MockAPI, sleeps: SleepRecorder) -> Iterator[ProvisioningClient]:
    client = ProvisioningClient(MGMT_KEY, base_url=mock.url, sleep=sleeps)
    yield client
    client.close()
