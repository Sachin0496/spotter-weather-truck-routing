"""Converting driving time into wall-clock time for a truck driver.

A truck cannot drive a 30-hour route in 30 hours: US Hours-of-Service rules
(FMCSA, property-carrying) require a 30-minute break after 8 hours of driving
and a 10-hour off-duty rest after 11 hours of driving. The arrival time at a
checkpoint therefore depends on how many breaks came before it, and that
arrival time is what decides which hour's forecast applies.

Simplified model (documented in the README): every shift is 8 h driving,
30 min break, 3 h driving, then a 10 h rest. The 14-hour on-duty window and
the 70-hour/8-day limit are not modelled.
"""

from __future__ import annotations

from dataclasses import dataclass

H = 3600.0
SHIFT_DRIVE_S = 11 * H
BREAK_AFTER_S = 8 * H
BREAK_S = 0.5 * H
REST_S = 10 * H


@dataclass(frozen=True)
class Stop:
    kind: str  # "break" (30 min) or "rest" (10 h)
    drive_s: float  # driving seconds completed when the stop starts
    start_offset_s: float  # wall-clock seconds after departure
    duration_s: float


def clock_offset(drive_s: float, enabled: bool = True) -> float:
    """Wall-clock seconds after departure at which `drive_s` of driving is done.

    A driver arriving exactly at a shift boundary has not started the rest yet.
    """
    if not enabled or drive_s <= 0:
        return max(drive_s, 0.0)
    shifts_done = int(drive_s // SHIFT_DRIVE_S)
    within = drive_s - shifts_done * SHIFT_DRIVE_S
    if within == 0 and shifts_done > 0:
        shifts_done -= 1
        within = SHIFT_DRIVE_S
    offset = drive_s + shifts_done * (BREAK_S + REST_S)
    if within > BREAK_AFTER_S:
        offset += BREAK_S
    return offset


def stops_for(total_drive_s: float, enabled: bool = True) -> list[Stop]:
    """All breaks/rests that happen strictly before the trip's driving ends."""
    if not enabled:
        return []
    stops: list[Stop] = []
    shift_start = 0.0
    while True:
        brk = shift_start + BREAK_AFTER_S
        if brk >= total_drive_s:
            break
        stops.append(Stop("break", brk, clock_offset(brk), BREAK_S))
        rest = shift_start + SHIFT_DRIVE_S
        if rest >= total_drive_s:
            break
        stops.append(Stop("rest", rest, clock_offset(rest), REST_S))
        shift_start = rest
    return stops
