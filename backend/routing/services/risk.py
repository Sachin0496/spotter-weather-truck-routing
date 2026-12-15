"""Weather risk classification, exactly as specified in the assessment.

| Condition | Low       | Moderate  | High      | Severe    | No Travel |
| Wind      | <25 mph   | 25-34     | 35-44     | 45-54     | >=55 mph  |
| Rain      | <0.10 in/h| 0.10-0.25 | 0.25-0.50 | 0.50-1.00 | >1.00     |
| Snow      | <0.5 in/h | 0.5-1.0   | 1.0-2.0   | 2.0-3.0   | >3.0      |

Load rules (applied to wind):
  >=55 mph                 -> No Travel for any load
  45-54 mph and >30,000 lb -> No Travel
  35-44 mph and >40,000 lb -> Severe

Boundary handling: the table's ranges share endpoints (e.g. rain 0.25 is both
"0.10-0.25" and "0.25-0.50"). Each lower bound is inclusive, so 0.25 in/h is
High, except at the top where the table says ">1.00" / ">3.0": exactly 1.00 in/h
of rain and exactly 3.0 in/h of snow are still Severe. Wind uses whole-mph bands
(25-34, 35-44, ...), so 34.6 mph is Moderate and 35.0 mph is High.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Risk(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return RISK_LABELS[self]


RISK_LABELS = {
    Risk.LOW: "Low",
    Risk.MODERATE: "Moderate",
    Risk.HIGH: "High",
    Risk.SEVERE: "Severe",
    Risk.NO_TRAVEL: "No Travel",
}


def wind_risk(mph: float) -> Risk:
    if mph < 25:
        return Risk.LOW
    if mph < 35:
        return Risk.MODERATE
    if mph < 45:
        return Risk.HIGH
    if mph < 55:
        return Risk.SEVERE
    return Risk.NO_TRAVEL


def rain_risk(in_per_hr: float) -> Risk:
    if in_per_hr < 0.10:
        return Risk.LOW
    if in_per_hr < 0.25:
        return Risk.MODERATE
    if in_per_hr < 0.50:
        return Risk.HIGH
    if in_per_hr <= 1.00:
        return Risk.SEVERE
    return Risk.NO_TRAVEL


def snow_risk(in_per_hr: float) -> Risk:
    if in_per_hr < 0.5:
        return Risk.LOW
    if in_per_hr < 1.0:
        return Risk.MODERATE
    if in_per_hr < 2.0:
        return Risk.HIGH
    if in_per_hr <= 3.0:
        return Risk.SEVERE
    return Risk.NO_TRAVEL


def wind_risk_for_load(mph: float, load_lb: float) -> Risk:
    """Wind risk after the spec's load rules (they only ever raise the level)."""
    base = wind_risk(mph)
    if mph >= 55:
        return Risk.NO_TRAVEL
    if 45 <= mph < 55 and load_lb > 30_000:
        return Risk.NO_TRAVEL
    if 35 <= mph < 45 and load_lb > 40_000:
        return max(base, Risk.SEVERE)
    return base


@dataclass(frozen=True)
class Assessment:
    risk: Risk
    wind: Risk
    rain: Risk
    snow: Risk
    # Conditions responsible for the overall level (empty when Low).
    drivers: tuple[str, ...]
    load_rule_applied: bool


def assess(wind_mph: float, rain_in_hr: float, snow_in_hr: float, load_lb: float) -> Assessment:
    w_plain = wind_risk(wind_mph)
    w = wind_risk_for_load(wind_mph, load_lb)
    r = rain_risk(rain_in_hr)
    s = snow_risk(snow_in_hr)
    overall = max(w, r, s)
    drivers: tuple[str, ...] = ()
    if overall > Risk.LOW:
        drivers = tuple(name for name, lvl in (("wind", w), ("rain", r), ("snow", s)) if lvl == overall)
    return Assessment(
        risk=overall,
        wind=w,
        rain=r,
        snow=s,
        drivers=drivers,
        load_rule_applied=w != w_plain,
    )
