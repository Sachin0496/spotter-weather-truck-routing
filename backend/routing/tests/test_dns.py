import threading

import pytest

from routing.services import dns


@pytest.fixture(autouse=True)
def _reset():
    dns._cache.clear()
    dns._use_doh.clear()


def test_ip_literal_is_returned_as_is():
    assert dns.resolve("1.1.1.1") == "1.1.1.1"


def test_system_lookup_is_used_and_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(dns, "_system_lookup", lambda host: calls.append(host) or "10.0.0.1")
    assert dns.resolve("example.org") == "10.0.0.1"
    assert dns.resolve("example.org") == "10.0.0.1"
    assert calls == ["example.org"]


def test_hung_system_lookup_falls_back_to_doh_and_sticks(monkeypatch):
    release = threading.Event()

    def hang(host):
        release.wait(5)
        return "10.0.0.1"

    monkeypatch.setattr(dns, "SYSTEM_TIMEOUT_S", 0.05)
    monkeypatch.setattr(dns, "_system_lookup", hang)
    monkeypatch.setattr(dns, "_doh_lookup", lambda host: "10.0.0.2")
    try:
        assert dns.resolve("api.example.org") == "10.0.0.2"
        assert "api.example.org" in dns._use_doh
        dns._cache.clear()
        assert dns.resolve("api.example.org") == "10.0.0.2"  # no second wait on system DNS
    finally:
        release.set()
