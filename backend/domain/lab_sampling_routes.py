"""每班两次落球补测单的提交、拆封转换与实测读数接口。"""
from datetime import date

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import lab_sampling
from domain.contracts import PlannedReadingInput, SamplingRequestInput, UnsealInput

router = APIRouter(tags=["补测单与拆封实验罐"])


@router.get("/ball-lots/{lot}/reservable-cans")
def reservable(lot: str, _actor=Depends(allow())):
    with transaction() as conn:
        return {"lot": lot, "reservable_cans": lab_sampling.reservable_cans(conn, lot)}


@router.post("/lab-sampling-requests", status_code=201)
def submit(body: SamplingRequestInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return lab_sampling.submit(conn, body, actor)


@router.get("/lab-sampling-requests")
def list_requests(shift_date: date | None = None, _actor=Depends(allow())):
    with transaction() as conn:
        return {"requests": lab_sampling.list_requests(conn, shift_date)}


@router.get("/lab-sampling-requests/{request_ref}")
def detail(request_ref: str, _actor=Depends(allow())):
    with transaction() as conn:
        request = lab_sampling._get_request(conn, request_ref)
        return {"request": request, "points": lab_sampling._points(conn, request["id"])}


@router.post("/lab-sampling-requests/{request_ref}/unseal", status_code=201)
def unseal(request_ref: str, body: UnsealInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        if body.request_ref != request_ref:
            raise DomainError(409, "request_ref in the path and body must match")
        return lab_sampling.unseal(conn, body, actor)


@router.post("/lab-sampling-requests/{request_ref}/readings", status_code=201)
def reading(request_ref: str, body: PlannedReadingInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        if body.request_ref != request_ref:
            raise DomainError(409, "request_ref in the path and body must match")
        return lab_sampling.record_reading(conn, body, actor)


@router.post("/lab-sampling-requests/{request_ref}/cancel", status_code=200)
def cancel(request_ref: str, _actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return lab_sampling.cancel(conn, request_ref)
