"""End-to-end state machine for the two-drop shift sheet on an in-memory connection."""
import datetime

import pytest

from core.errors import DomainError
from domain import lab_sampling
from domain.contracts import (
    PlannedReadingInput,
    SamplingDesign,
    SamplingRequestInput,
    UnsealInput,
)
from tests.fakes import FakeConn

SHIFT = datetime.date(2026, 12, 5)
ACTOR = {"username": "operator"}


def _conn():
    conn = FakeConn()
    # 四只封证完好的未领比赛罐，外加一只破封、一只已领用、一只已转实验的干扰罐。
    for code in ("CAN-101", "CAN-102", "CAN-105", "CAN-106"):
        conn.add_match_stock(code)
    conn.add_match_stock("CAN-BROKEN", intact=False)
    conn.add_match_stock("CAN-ISSUED", allocated=True)
    conn.add_match_stock("CAN-LAB", intact=None, category="lab_sample")
    return conn


def _variance_sheet(ref="SHEET-1", cans=("CAN-101", "CAN-102")):
    return SamplingRequestInput(
        request_ref=ref, lot="BL-ROUND", shift_date=SHIFT,
        design=SamplingDesign.CAN_VARIANCE, humidity_pct=55, target_open_minutes=60,
        uncertainty_note="60 分钟、55% 湿度的下场组合最没把握，用两罐同条件看罐间差",
        points=[
            {"point_number": 1, "can_code": cans[0], "open_minutes": 60, "humidity_pct": 55,
             "selection_note": "封证完好未领用，作为同条件第一罐"},
            {"point_number": 2, "can_code": cans[1], "open_minutes": 60, "humidity_pct": 55,
             "selection_note": "同批另一只完好罐，对照罐间差"},
        ],
    )


def _decay_sheet(ref="SHEET-DECAY", can="CAN-101"):
    return SamplingRequestInput(
        request_ref=ref, lot="BL-ROUND", shift_date=SHIFT,
        design=SamplingDesign.DECAY, humidity_pct=55, target_open_minutes=60,
        uncertainty_note="同罐 30 与 90 分钟两点夹住 60 分钟，量化开罐衰减",
        points=[
            {"point_number": 1, "can_code": can, "open_minutes": 30, "humidity_pct": 55,
             "selection_note": "开罐 30 分钟早期读数"},
            {"point_number": 2, "can_code": can, "open_minutes": 90, "humidity_pct": 55,
             "selection_note": "同一罐 90 分钟晚期读数"},
        ],
    )


def test_reservable_list_excludes_broken_issued_lab_and_reserved():
    conn = _conn()
    codes = {row["code"] for row in lab_sampling.reservable_cans(conn, "BL-ROUND")}
    assert codes == {"CAN-101", "CAN-102", "CAN-105", "CAN-106"}

    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    after = {row["code"] for row in lab_sampling.reservable_cans(conn, "BL-ROUND")}
    assert "CAN-101" not in after and "CAN-102" not in after


def test_submit_reserves_only_intact_unopened_cans_and_keeps_one_for_court():
    conn = _conn()
    result = lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    assert result["idempotent"] is False
    assert conn.cans["CAN-101"]["lab_reservation_id"] is not None
    # 同批仍留有完好罐给赛场。
    remaining = [c for c in ("CAN-105", "CAN-106") if conn.cans[c]["lab_reservation_id"] is None]
    assert remaining


def test_reject_broken_seal_or_already_issued_can():
    conn = _conn()
    with pytest.raises(DomainError):
        lab_sampling.submit(conn, _variance_sheet(cans=("CAN-101", "CAN-BROKEN")), ACTOR)
    with pytest.raises(DomainError):
        lab_sampling.submit(conn, _variance_sheet(cans=("CAN-101", "CAN-ISSUED")), ACTOR)


def test_sampling_must_leave_at_least_one_intact_can_for_court():
    conn = FakeConn()
    for code in ("CAN-101", "CAN-102"):
        conn.add_match_stock(code)
    with pytest.raises(DomainError) as exc:
        lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    assert "no intact certified can" in exc.value.detail


def test_one_active_request_per_shift_caps_two_drops():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet("SHEET-1", ("CAN-101", "CAN-102")), ACTOR)
    with pytest.raises(DomainError) as exc:
        lab_sampling.submit(conn, _variance_sheet("SHEET-2", ("CAN-105", "CAN-106")), ACTOR)
    assert "two-drop" in exc.value.detail


def test_retrying_same_request_ref_is_idempotent_and_does_not_re_reserve():
    conn = _conn()
    sheet = _variance_sheet()
    first = lab_sampling.submit(conn, sheet, ACTOR)
    reserved_before = conn.snapshot()["cans"]
    again = lab_sampling.submit(conn, sheet, ACTOR)
    assert again["idempotent"] is True
    assert len(conn.requests) == 1
    assert conn.snapshot()["cans"] == reserved_before


def test_unseal_converts_cans_to_lab_and_retry_does_not_double_convert():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    out = lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-1"), ACTOR)
    assert sorted(out["converted_cans"]) == ["CAN-101", "CAN-102"]
    assert conn.cans["CAN-101"]["category"] == "lab_sample"
    assert conn.certificates["CAN-101"]["intent"] == "lab_sampling"
    assert conn.cans["CAN-101"]["lab_reservation_id"] is None

    # 重试同一张单：转换记录仍是两条，不重复扣罐。
    again = lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-1"), ACTOR)
    assert len(conn.conversions) == 2
    assert again["request"]["status"] == "unsealed"


def test_decay_converts_one_can_once_even_with_two_points():
    conn = _conn()
    lab_sampling.submit(conn, _decay_sheet(), ACTOR)
    out = lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-DECAY"), ACTOR)
    assert out["converted_cans"] == ["CAN-101"]
    assert len(conn.conversions) == 1


def test_reading_blocked_before_unseal_then_accepted_and_completes_sheet():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    with pytest.raises(DomainError) as exc:
        lab_sampling.record_reading(
            conn, PlannedReadingInput(request_ref="SHEET-1", point_number=1,
                                      test_ref="T-1", rebound_cm=143.2, drop_height_cm=254), ACTOR,
        )
    assert "unsealing" in exc.value.detail
    assert conn.observations == {}  # 预计/未拆封阶段绝不落实测读数。

    lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-1"), ACTOR)
    lab_sampling.record_reading(
        conn, PlannedReadingInput(request_ref="SHEET-1", point_number=1,
                                  test_ref="T-1", rebound_cm=143.2, drop_height_cm=254), ACTOR,
    )
    assert conn.requests[1]["status"] == "unsealed"
    lab_sampling.record_reading(
        conn, PlannedReadingInput(request_ref="SHEET-1", point_number=2,
                                  test_ref="T-2", rebound_cm=142.6, drop_height_cm=254), ACTOR,
    )
    assert conn.requests[1]["status"] == "recorded"
    assert set(conn.observations) == {"T-1", "T-2"}


def test_reading_uses_planned_conditions_not_caller_supplied_ones():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-1"), ACTOR)
    lab_sampling.record_reading(
        conn, PlannedReadingInput(request_ref="SHEET-1", point_number=1,
                                  test_ref="T-1", rebound_cm=143.2, drop_height_cm=254), ACTOR,
    )
    obs = conn.observations["T-1"]
    # 开罐时长与湿度来自补测单规划时点，而不是请求体里可篡改的值。
    assert obs["open_minutes"] == 60 and obs["humidity_pct"] == 55
    assert obs["drop_height_cm"] == 254


def test_cancel_releases_reservations_and_frees_the_shift():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    lab_sampling.cancel(conn, "SHEET-1")
    assert conn.cans["CAN-101"]["lab_reservation_id"] is None
    assert conn.requests[1]["status"] == "cancelled"
    # 班次释放后可重新提交。
    lab_sampling.submit(conn, _variance_sheet("SHEET-2", ("CAN-105", "CAN-106")), ACTOR)
    assert len([r for r in conn.requests.values() if r["status"] == "submitted"]) == 1


def test_recorded_sheet_cannot_be_cancelled():
    conn = _conn()
    lab_sampling.submit(conn, _variance_sheet(), ACTOR)
    lab_sampling.unseal(conn, UnsealInput(request_ref="SHEET-1"), ACTOR)
    for number, ref in ((1, "T-1"), (2, "T-2")):
        lab_sampling.record_reading(
            conn, PlannedReadingInput(request_ref="SHEET-1", point_number=number,
                                      test_ref=ref, rebound_cm=143.0, drop_height_cm=254), ACTOR,
        )
    with pytest.raises(DomainError):
        lab_sampling.cancel(conn, "SHEET-1")
