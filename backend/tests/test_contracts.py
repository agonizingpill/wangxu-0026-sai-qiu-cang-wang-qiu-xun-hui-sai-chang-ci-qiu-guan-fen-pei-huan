"""Pydantic rules that encode how a two-drop shift sheet is selected."""
import datetime

import pytest
from pydantic import ValidationError

from domain.contracts import SamplingRequestInput


def _point(number, can, minutes, humidity=55):
    return {"point_number": number, "can_code": can, "open_minutes": minutes,
            "humidity_pct": humidity, "selection_note": "同批封证完好且未领用，覆盖该湿度区间"}


def _sheet(**overrides):
    base = {
        "request_ref": "SHEET-001", "lot": "BL-ROUND",
        "shift_date": datetime.date(2026, 12, 5), "design": "can_variance",
        "humidity_pct": 55, "target_open_minutes": 60,
        "uncertainty_note": "60 分钟与 55% 湿度是下场最没把握的组合，需要罐间差证据",
        "points": [_point(1, "CAN-101", 60), _point(2, "CAN-102", 60)],
    }
    base.update(overrides)
    return base


def test_can_variance_needs_two_distinct_cans():
    payload = _sheet(points=[_point(1, "CAN-101", 60), _point(2, "CAN-101", 60)])
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "two different cans" in str(exc.value)


def test_can_variance_holds_open_minutes_fixed():
    payload = _sheet(points=[_point(1, "CAN-101", 60), _point(2, "CAN-102", 90)])
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "opening time fixed" in str(exc.value)


def test_decay_needs_one_can_at_two_later_times():
    payload = _sheet(
        design="decay", target_open_minutes=60,
        points=[_point(1, "CAN-101", 30), _point(2, "CAN-102", 90)],
    )
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "one can" in str(exc.value)


def test_decay_rejects_reversed_times():
    payload = _sheet(
        design="decay", target_open_minutes=60,
        points=[_point(1, "CAN-101", 90), _point(2, "CAN-101", 30)],
    )
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "later opening time" in str(exc.value)


def test_decay_target_must_bracket_the_two_points():
    payload = _sheet(
        design="decay", target_open_minutes=120,
        points=[_point(1, "CAN-101", 30), _point(2, "CAN-101", 90)],
    )
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "bracket" in str(exc.value)


def test_humidity_must_match_the_sheet():
    payload = _sheet(points=[_point(1, "CAN-101", 60, 55), _point(2, "CAN-102", 60, 70)])
    with pytest.raises(ValidationError) as exc:
        SamplingRequestInput(**payload)
    assert "humidity" in str(exc.value)


def test_valid_can_variance_sheet():
    sheet = SamplingRequestInput(**_sheet())
    assert sheet.design == "can_variance"
    assert {p.can_code for p in sheet.points} == {"CAN-101", "CAN-102"}


def test_valid_decay_sheet():
    payload = _sheet(
        design="decay", target_open_minutes=60,
        points=[_point(1, "CAN-101", 30), _point(2, "CAN-101", 90)],
    )
    sheet = SamplingRequestInput(**payload)
    assert sheet.design == "decay"
    assert [p.open_minutes for p in sheet.points] == [30, 90]


def test_exactly_two_points_and_numbered_one_two():
    payload = _sheet(points=[_point(1, "CAN-101", 60)])
    with pytest.raises(ValidationError):
        SamplingRequestInput(**payload)


def test_uncertainty_note_cannot_be_skipped():
    payload = _sheet(uncertainty_note="short")
    with pytest.raises(ValidationError):
        SamplingRequestInput(**payload)
