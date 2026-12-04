"""Shared fixtures: the test suite must never reach the real network."""

from __future__ import annotations

import http.client

import pytest


@pytest.fixture(autouse=True)
def _block_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if any test opens a real HTTP(S) connection (e.g. to mempool.space)."""

    def _refuse(self: http.client.HTTPConnection) -> None:
        raise RuntimeError(f"Real network access attempted in tests: {self.host}")

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _refuse)
