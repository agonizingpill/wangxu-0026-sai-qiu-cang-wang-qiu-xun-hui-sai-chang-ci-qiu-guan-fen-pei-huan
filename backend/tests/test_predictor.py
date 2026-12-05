"""The GP still qualifies only on measured readings and rejects out-of-range targets."""
import pytest

from core.errors import DomainError
from domain.bounce_predictor import simulate


def _readings(baseline=145.3):
    rows = []
    for sample in range(1, 4):
        for age in (15, 60, 120):
            for rh in (35, 55, 75):
                rows.append({
                    "sample_can": f"LAB-{sample}",
                    "open_minutes": age, "humidity_pct": rh,
                    "rebound_cm": round(baseline - .035 * age - .018 * (rh - 50)
                                        + (sample - 2) * .16, 2),
                })
    return rows


def test_healthy_lot_qualifies_inside_internal_band():
    result = simulate(_readings(), target_minutes=60, humidity=55)
    assert result["decision"] == "qualified"
    lower, upper = result["modeled_interval_cm"]
    assert 135.0 <= lower and upper <= 151.0
    assert result["observations"] == 27 and result["sample_cans"] == 3


def test_soft_lot_is_held_outside_band():
    result = simulate(_readings(baseline=133.5), target_minutes=60, humidity=55)
    assert result["decision"] == "hold"
    assert result["modeled_interval_cm"][0] < 135.0


def test_target_outside_experiment_window_is_rejected():
    with pytest.raises(DomainError) as exc:
        simulate(_readings(), target_minutes=200, humidity=55)
    assert "outside" in exc.value.detail


def test_requires_three_cans_and_twelve_readings():
    readings = [row for row in _readings() if row["sample_can"] != "LAB-3"][:11]
    with pytest.raises(DomainError):
        simulate(readings, target_minutes=60, humidity=55)
