import pytest

from routing.services.risk import Risk, assess, rain_risk, snow_risk, wind_risk, wind_risk_for_load

L, M, H, S, N = Risk.LOW, Risk.MODERATE, Risk.HIGH, Risk.SEVERE, Risk.NO_TRAVEL


@pytest.mark.parametrize(
    ("mph", "level"),
    [(0, L), (24.9, L), (25, M), (34, M), (34.9, M), (35, H), (44, H), (45, S), (54, S), (54.9, S), (55, N), (80, N)],
)
def test_wind_table(mph, level):
    assert wind_risk(mph) == level


@pytest.mark.parametrize(
    ("rate", "level"),
    [(0, L), (0.099, L), (0.10, M), (0.249, M), (0.25, H), (0.499, H), (0.50, S), (1.00, S), (1.001, N)],
)
def test_rain_table(rate, level):
    assert rain_risk(rate) == level


@pytest.mark.parametrize(
    ("rate", "level"),
    [(0, L), (0.49, L), (0.5, M), (0.99, M), (1.0, H), (1.99, H), (2.0, S), (3.0, S), (3.01, N)],
)
def test_snow_table(rate, level):
    assert snow_risk(rate) == level


@pytest.mark.parametrize(
    ("mph", "load", "level"),
    [
        (55, 0, N),  # >=55 mph is No Travel for any load
        (60, 10_000, N),
        (45, 30_000, S),  # exactly 30,000 lb is not ">30,000"
        (45, 30_001, N),  # 45-54 mph + >30,000 lb
        (54, 80_000, N),
        (35, 40_000, H),  # exactly 40,000 lb is not ">40,000"
        (35, 40_001, S),  # 35-44 mph + >40,000 lb
        (44, 80_000, S),
        (34, 80_000, M),  # below 35 mph the load rules don't apply
        (20, 80_000, L),
    ],
)
def test_load_rules(mph, load, level):
    assert wind_risk_for_load(mph, load) == level


def test_overall_is_worst_condition_and_names_drivers():
    a = assess(wind_mph=30, rain_in_hr=0.3, snow_in_hr=0.0, load_lb=20_000)
    assert a.risk == H
    assert a.drivers == ("rain",)
    a = assess(wind_mph=40, rain_in_hr=0.3, snow_in_hr=1.5, load_lb=20_000)
    assert a.risk == H
    assert a.drivers == ("wind", "rain", "snow")


def test_low_has_no_drivers():
    a = assess(5, 0, 0, 80_000)
    assert a.risk == L
    assert a.drivers == ()


def test_load_rule_flag():
    assert assess(40, 0, 0, 45_000).load_rule_applied is True
    assert assess(40, 0, 0, 35_000).load_rule_applied is False
    assert assess(60, 0, 0, 45_000).load_rule_applied is False  # No Travel regardless of load
