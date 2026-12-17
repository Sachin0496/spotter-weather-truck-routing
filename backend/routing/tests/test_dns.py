from routing.services import dns


def test_parse_overrides():
    assert dns.parse("api.open-meteo.com=188.40.99.226, X.org = 10.0.0.1,bad,=1.2.3.4") == {
        "api.open-meteo.com": "188.40.99.226",
        "x.org": "10.0.0.1",
    }


def test_resolve_uses_override(monkeypatch):
    monkeypatch.setattr(dns, "OVERRIDES", {"api.open-meteo.com": "188.40.99.226"})
    assert dns.resolve("API.open-meteo.com") == "188.40.99.226"
    assert dns.resolve("router.project-osrm.org") == "router.project-osrm.org"
