"""Typed tournament warehouse, bounce evidence and changeover operations."""
import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Code = Annotated[str, Field(min_length=2, max_length=55, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]+$")]


class Surface(StrEnum):
    HARD = "hard"
    CLAY = "clay"


class Category(StrEnum):
    STOCK = "match_stock"
    LAB = "lab_sample"


class IncidentReason(StrEnum):
    BOUNCE = "irregular_bounce"
    WATER = "water_damage"
    LOST = "ball_missing"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class LotInput(Input):
    code: Code
    surface: Surface
    source_ref: Code


class CanInput(Input):
    code: Code
    lot: Code
    factory_seal: Code
    category: Category


class CertificateInput(Input):
    witness_ref: Code
    observed_seal: Code
    witnessed_at: AwareDatetime
    intact: bool


class BounceInput(Input):
    sample_can: Code
    open_minutes: int = Field(ge=0, le=240)
    humidity_pct: int = Field(ge=0, le=100)
    rebound_cm: float = Field(ge=50, le=250)
    drop_height_cm: Literal[254]
    test_ref: Code


class MatchInput(Input):
    code: Code
    court: Code
    warmup_at: AwareDatetime
    closes_at: AwareDatetime
    planned_open_minutes: int = Field(ge=15, le=160)
    humidity_pct: int = Field(ge=20, le=95)
    sets: int = Field(ge=3, le=5)

    @model_validator(mode="after")
    def time_range(self):
        seconds = (self.closes_at - self.warmup_at).total_seconds()
        if not 900 <= seconds <= 21600 or self.planned_open_minutes * 60 > seconds or self.sets not in {3, 5}:
            raise ValueError("Match duration must cover the planned opened-ball time and use a three- or five-set format")
        return self


class AnalysisInput(Input):
    lot: Code


class AllocationInput(Input):
    can_code: Code
    prediction_job: int = Field(gt=0)


class OpeningInput(Input):
    umpire_ref: Code
    opened_at: AwareDatetime
    observed_seal: Code


class IncidentInput(Input):
    incident_ref: Code
    reason: IncidentReason


class SamplingDesign(StrEnum):
    CAN_VARIANCE = "can_variance"
    DECAY = "decay"


class SamplingPointInput(Input):
    point_number: Literal[1, 2]
    can_code: Code
    open_minutes: int = Field(ge=0, le=240)
    humidity_pct: int = Field(ge=0, le=100)
    # 写清这只罐为什么入选，使补测单本身可复核。
    selection_note: str = Field(min_length=4, max_length=300)


class SamplingRequestInput(Input):
    request_ref: Code
    lot: Code
    shift_date: datetime.date
    design: SamplingDesign
    humidity_pct: int = Field(ge=0, le=100)
    target_open_minutes: int = Field(ge=0, le=240)
    match_code: Code | None = None
    uncertainty_note: str = Field(min_length=8, max_length=600)
    points: list[SamplingPointInput] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def design_rules(self):
        points = sorted(self.points, key=lambda item: item.point_number)
        if [item.point_number for item in points] != [1, 2]:
            raise ValueError("A shift sheet must carry exactly point_number 1 and 2")
        first, second = points
        if first.humidity_pct != self.humidity_pct or second.humidity_pct != self.humidity_pct:
            raise ValueError("Both drop tests are run under the shift sheet's humidity")
        if self.design == SamplingDesign.CAN_VARIANCE:
            # 同条件测两罐：同湿度、同开罐时长，罐不同，差异即罐间差。
            if first.can_code == second.can_code:
                raise ValueError("can_variance needs two different cans under identical conditions")
            if first.open_minutes != second.open_minutes or first.open_minutes != self.target_open_minutes:
                raise ValueError("can_variance holds opening time fixed at target_open_minutes")
        else:
            # 同罐测两个时点：同湿度、同罐、开罐时长不同，差值即衰减。
            if first.can_code != second.can_code:
                raise ValueError("decay keeps one can and measures it at two opening times")
            if first.open_minutes >= second.open_minutes:
                raise ValueError("decay point 2 must be a later opening time than point 1")
            if not (first.open_minutes <= self.target_open_minutes <= second.open_minutes):
                raise ValueError("target_open_minutes must bracket the two decay time points")
        return self


class UnsealInput(Input):
    request_ref: Code


class PlannedReadingInput(Input):
    request_ref: Code
    point_number: Literal[1, 2]
    test_ref: Code
    rebound_cm: float = Field(ge=50, le=250)
    drop_height_cm: Literal[254]
