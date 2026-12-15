import pytest

from routing.services.hos import clock_offset, stops_for

H = 3600


@pytest.mark.parametrize(
    ("drive_h", "clock_h"),
    [
        (0, 0),
        (5, 5),
        (8, 8),  # break starts after 8 h, so arriving at exactly 8 h has no break yet
        (9, 9.5),  # 30-min break taken
        (11, 11.5),  # end of the first shift, rest not started
        (12, 22.5),  # 11 h + 0.5 h break + 10 h rest, then 1 h
        (19, 29.5),  # second shift: 8 h driven -> no break yet
        (20, 31),  # second shift break
        (22, 33),  # end of second shift
        (23, 44),  # after the second rest
    ],
)
def test_clock_offset(drive_h, clock_h):
    assert clock_offset(drive_h * H) == pytest.approx(clock_h * H)


def test_disabled_is_identity():
    assert clock_offset(30 * H, enabled=False) == 30 * H
    assert stops_for(30 * H, enabled=False) == []


def test_stops_sequence():
    stops = stops_for(23 * H)
    assert [s.kind for s in stops] == ["break", "rest", "break", "rest"]
    assert [s.drive_s / H for s in stops] == [8, 11, 19, 22]
    assert [s.start_offset_s / H for s in stops] == [8, 11.5, 29.5, 33]


def test_short_trip_has_no_stops():
    assert stops_for(8 * H) == []
    assert [s.kind for s in stops_for(10 * H)] == ["break"]


def test_clock_is_monotonic():
    prev = -1.0
    for minutes in range(0, 60 * 60, 7):
        cur = clock_offset(minutes * 60)
        assert cur >= prev
        prev = cur
