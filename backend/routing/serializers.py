"""Request validation for the planning and heatmap endpoints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.utils.dateparse import parse_datetime
from rest_framework import serializers

MAX_DEPARTURE_AHEAD = timedelta(days=7)
MAX_DEPARTURE_PAST = timedelta(hours=1)


class PlaceField(serializers.Field):
    """Either free text ("Dallas, TX", "32.77,-96.79") or {lat, lon, label?}."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            if not data.strip():
                raise serializers.ValidationError("Enter a place.")
            return data.strip()
        if isinstance(data, dict):
            try:
                lat, lon = float(data["lat"]), float(data["lon"])
            except (KeyError, TypeError, ValueError) as exc:
                raise serializers.ValidationError("Place needs numeric lat and lon.") from exc
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise serializers.ValidationError("Coordinates are out of range.")
            return {"lat": lat, "lon": lon, "label": str(data.get("label") or "")[:200]}
        raise serializers.ValidationError("Place must be text or an object with lat and lon.")

    def to_representation(self, value):
        return value


class DepartureField(serializers.DateTimeField):
    """ISO 8601 datetime that must carry a timezone offset.

    DRF would silently read a naive time as UTC; for a driver that could shift
    every ETA by hours, so we insist on an explicit offset instead."""

    def to_internal_value(self, value):
        if isinstance(value, str):
            parsed = parse_datetime(value.strip())
            if parsed is not None and parsed.tzinfo is None:
                raise serializers.ValidationError("Include a timezone offset (e.g. 2026-12-15T08:00:00-06:00).")
        return super().to_internal_value(value)


def validate_departure(value: datetime) -> datetime:
    now = datetime.now(UTC)
    if value < now - MAX_DEPARTURE_PAST:
        raise serializers.ValidationError("Departure can't be in the past.")
    if value > now + MAX_DEPARTURE_AHEAD:
        raise serializers.ValidationError("Departure must be within the next 7 days (forecast range).")
    return value.astimezone(UTC)


class PlanRequestSerializer(serializers.Serializer):
    origin = PlaceField()
    destination = PlaceField()
    departure = DepartureField(validators=[validate_departure])
    load_lb = serializers.FloatField(min_value=0, max_value=200_000)
    interval_mi = serializers.ChoiceField(choices=[10, 25, 50], default=25)
    hos = serializers.BooleanField(default=True)


class CoordListField(serializers.ListField):
    child = serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2)


class HeatmapRequestSerializer(serializers.Serializer):
    routes = serializers.ListField(child=CoordListField(min_length=2, max_length=2000), min_length=1, max_length=5)
    departure = DepartureField(validators=[validate_departure])
    load_lb = serializers.FloatField(min_value=0, max_value=200_000)
