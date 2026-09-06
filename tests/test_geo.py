from __future__ import annotations

import pytest

from airwatch.geo import (
    Geofence,
    bearing_degrees,
    destination_point,
    haversine_miles,
    point_in_polygon,
)


def test_haversine_known_city_pairs_within_tolerance():
    # Published great-circle distances are approximately 2445 mi and 214 mi.
    assert haversine_miles(40.7128, -74.0060, 34.0522, -118.2437) == pytest.approx(2446, abs=15)
    assert haversine_miles(47.6062, -122.3321, 45.5152, -122.6784) == pytest.approx(145, abs=3)


def test_bearing_cardinal_directions():
    assert bearing_degrees(0, 0, 1, 0) == pytest.approx(0, abs=0.1)
    assert bearing_degrees(0, 0, 0, 1) == pytest.approx(90, abs=0.1)
    assert bearing_degrees(0, 0, -1, 0) == pytest.approx(180, abs=0.1)


def test_destination_point_round_trip_distance_and_bearing(center):
    lat, lon = destination_point(center[0], center[1], 90, 10)
    assert haversine_miles(center[0], center[1], lat, lon) == pytest.approx(10, rel=0.01)
    assert bearing_degrees(center[0], center[1], lat, lon) == pytest.approx(90, abs=0.1)

    back_lat, back_lon = destination_point(lat, lon, 270, 10)
    assert haversine_miles(center[0], center[1], back_lat, back_lon) < 0.05


def test_point_in_polygon_inside_outside_and_too_few_points():
    polygon = [(0, 0), (0, 2), (2, 2), (2, 0)]
    assert point_in_polygon(1, 1, polygon)
    assert not point_in_polygon(3, 1, polygon)
    assert not point_in_polygon(0, 0, [(0, 0), (1, 1)])


def test_geofence_contains_radius_and_polygon():
    radius = Geofence("circle", center_lat=47.0, center_lon=-122.0, radius_miles=2)
    assert radius.contains(47.0, -122.0)
    assert not radius.contains(47.1, -122.0)

    polygon = Geofence("poly", polygon=[(47, -122), (47, -121), (48, -121), (48, -122)])
    assert polygon.contains(47.5, -121.5)
    assert not polygon.contains(46.5, -121.5)


def test_bounding_box_and_centroid_for_radius_and_polygon():
    radius = Geofence("circle", center_lat=47.0, center_lon=-122.0, radius_miles=69)
    min_lat, min_lon, max_lat, max_lon = radius.bounding_box()
    assert min_lat == pytest.approx(46.0, abs=0.02)
    assert max_lat == pytest.approx(48.0, abs=0.02)
    assert min_lon < -122.0 < max_lon
    assert radius.centroid() == (47.0, -122.0)

    polygon = Geofence("poly", polygon=[(1, 2), (3, 2), (3, 6), (1, 6)])
    assert polygon.bounding_box() == (1, 2, 3, 6)
    assert polygon.centroid() == (2.0, 4.0)


def test_invalid_geofence_raises_value_error():
    with pytest.raises(ValueError, match="must define"):
        Geofence("bad")


def test_incomplete_circle_is_not_reinterpreted_as_valid_polygon():
    polygon = [(0, 0), (0, 2), (2, 0)]
    with pytest.raises(ValueError, match="center_lon"):
        Geofence("bad", center_lat=0, radius_miles=1, polygon=polygon)


@pytest.mark.parametrize("radius", [-1, float("nan"), float("inf"), True, "1"])
def test_geofence_rejects_invalid_radius(radius):
    with pytest.raises(ValueError, match="radius_miles"):
        Geofence("bad", center_lat=0, center_lon=0, radius_miles=radius)


def test_zero_radius_circle_contains_only_its_center():
    fence = Geofence("point", center_lat=0, center_lon=0, radius_miles=0)
    assert fence.contains(0, 0)
    assert not fence.contains(0.0001, 0)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"center_lat": 91, "center_lon": 0, "radius_miles": 1}, "center_lat"),
        ({"center_lat": 0, "center_lon": float("nan"), "radius_miles": 1}, "center_lon"),
        ({"polygon": [(0, 0), (1, 1)]}, "at least 3"),
        ({"polygon": [(0, 0), (1, 1), (2,)]}, "exactly 2"),
        ({"polygon": [(0, 0), (1, 1), (91, 2)]}, "latitude"),
        ({"polygon": [(0, 0), (1, 1), (2, True)]}, "longitude"),
        ({"center_lat": 0, "polygon": [(0, 0), (1, 1), (2, 0)]}, "center_lon"),
    ],
)
def test_geofence_rejects_invalid_coordinates_and_polygons(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Geofence("bad", **kwargs)


def test_complete_circle_precedes_polygon_and_round_trips():
    circle = Geofence(
        "both",
        center_lat=0,
        center_lon=0,
        radius_miles=1,
        polygon=[(10, 10), (10, 11), (11, 10)],
        id=7,
    )
    restored = Geofence.from_dict(circle.to_dict())
    assert restored.kind == "radius"
    assert restored.id == 7
    assert restored.contains(0, 0)
    assert not restored.contains(10.1, 10.1)

    polygon = Geofence(
        "poly",
        center_lat=1,
        center_lon=1,
        polygon=[(0, 0), (0, 2), (2, 0)],
        id=8,
    )
    restored_polygon = Geofence.from_dict(polygon.to_dict())
    assert restored_polygon.kind == "polygon"
    assert restored_polygon.centroid() == (1, 1)
    assert restored_polygon.contains(0.5, 0.5)
