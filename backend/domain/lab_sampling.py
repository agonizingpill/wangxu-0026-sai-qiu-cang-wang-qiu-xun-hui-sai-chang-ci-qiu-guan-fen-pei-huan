"""每班两次落球的补测单：同批预领封证完好罐，拆封后再测，并保留可复核的选点理由。

流程约束：
* 抽样与领罐同时提交，只挑封证完好的未领罐，同批至少留一只这样的罐给赛场；
* 已经领走、已预领或已转实验的罐不可再抽；
* 确认拆封才把比赛罐转成实验罐，重试同一张单不重复扣罐；
* 预计读数只用于规划，实测前不会写入 bounce_observations，因此不影响资格。
"""
from types import SimpleNamespace

from core.errors import DomainError
from domain import bounce_lab
from domain.contracts import Category, SamplingDesign

ACTIVE_STATUSES = ("submitted", "unsealed")


def _eligible_cans_sql(lot_code):
    return (
        """
        SELECT b.code,b.lot,b.factory_seal,b.category,b.lab_reservation_id,c.intact,c.intent,
               NOT EXISTS (SELECT 1 FROM can_allocations a WHERE a.can_code=b.code) AS unallocated,
               NOT EXISTS (SELECT 1 FROM lab_can_conversions v WHERE v.can_code=b.code) AS unconverted
        FROM ball_cans b
        JOIN unopened_certificates c ON c.can_code=b.code
        WHERE b.lot=%s AND b.category=%s AND c.intent='match_issue' AND c.intact
        ORDER BY b.code
        """,
        (lot_code, Category.STOCK.value),
    )


def reservable_cans(conn, lot_code):
    """封证完好、未领用、未转实验且当前未被预领的同批比赛罐。"""
    from domain.warehouse import lot as get_lot

    get_lot(conn, lot_code)
    query, params = _eligible_cans_sql(lot_code)
    return [row for row in conn.execute(query, params).fetchall()
            if row["unallocated"] and row["unconverted"] and row["lab_reservation_id"] is None]


def _get_request(conn, request_ref, *, lock=False):
    query = "SELECT * FROM lab_sampling_requests WHERE request_ref=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (request_ref,)).fetchone()
    if row is None:
        raise DomainError(404, "Lab sampling request not found")
    return row


def _points(conn, request_id, *, lock=False):
    query = "SELECT * FROM lab_sampling_points WHERE request_id=%s ORDER BY point_number"
    if lock:
        query += " FOR UPDATE"
    return conn.execute(query, (request_id,)).fetchall()


def _active_shift_count(conn, shift_date):
    return conn.execute(
        "SELECT count(*) AS n FROM lab_sampling_requests "
        "WHERE shift_date=%s AND status = ANY(%s)",
        (shift_date, list(ACTIVE_STATUSES)),
    ).fetchone()["n"]


def submit(conn, body, actor):
    existing = conn.execute(
        "SELECT * FROM lab_sampling_requests WHERE request_ref=%s", (body.request_ref,),
    ).fetchone()
    if existing is not None:
        # 重试同一张单：原样返回，不重复预领、不重复扣罐。
        return {"request": existing, "points": _points(conn, existing["id"]), "idempotent": True}

    if _active_shift_count(conn, body.shift_date) >= 1:
        raise DomainError(409, "This shift already holds an active two-drop sampling request")
    from domain.warehouse import lot as get_lot

    get_lot(conn, body.lot)
    if body.match_code is not None:
        from domain.match_calendar import get as get_match

        match = get_match(conn, body.match_code)
        if match["surface"] != get_lot(conn, body.lot)["surface"]:
            raise DomainError(409, "Referenced match is played on a different surface")

    chosen = [point.can_code for point in body.points]
    query, params = _eligible_cans_sql(body.lot)
    available = {row["code"]: row for row in conn.execute(query, params).fetchall()}
    if len(set(chosen)) != len(chosen):
        # 罐间差方案要求两罐不同；衰减方案同罐出现两次是合法的，按设计区分。
        if body.design == SamplingDesign.CAN_VARIANCE:
            raise DomainError(409, "can_variance requires two distinct cans")

    for code in chosen:
        item = available.get(code)
        if item is None:
            raise DomainError(409, f"{code} is not an intact certified unopened match can of this lot")
        if not item["unallocated"]:
            raise DomainError(409, f"{code} was already issued to a match and must not be opened for sampling")
        if not item["unconverted"]:
            raise DomainError(409, f"{code} is already a lab can")
        if item["lab_reservation_id"] is not None:
            raise DomainError(409, f"{code} is already reserved by another sampling request")

    # 抽样后同批仍须至少留一只封证完好的未领罐给赛场。
    remaining_certified = conn.execute(
        """
        SELECT count(*) AS n FROM ball_cans b
        JOIN unopened_certificates c ON c.can_code=b.code
        WHERE b.lot=%s AND b.category=%s AND c.intent='match_issue' AND c.intact
          AND NOT EXISTS (SELECT 1 FROM can_allocations a WHERE a.can_code=b.code)
          AND NOT EXISTS (SELECT 1 FROM lab_can_conversions v WHERE v.can_code=b.code)
          AND b.code <> ALL(%s)
        """, (body.lot, Category.STOCK.value, list(set(chosen))),
    ).fetchone()["n"]
    if remaining_certified < 1:
        raise DomainError(409, "Sampling would leave no intact certified can of this lot for the court")

    request = conn.execute(
        """
        INSERT INTO lab_sampling_requests(request_ref,lot,shift_date,design,humidity_pct,
               target_open_minutes,match_code,uncertainty_note,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """, (body.request_ref, body.lot, body.shift_date, body.design.value, body.humidity_pct,
              body.target_open_minutes, body.match_code, body.uncertainty_note, actor["username"]),
    ).fetchone()

    points = []
    for point in body.points:
        row = conn.execute(
            """
            INSERT INTO lab_sampling_points(request_id,point_number,can_code,open_minutes,humidity_pct,selection_note)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING *
            """, (request["id"], point.point_number, point.can_code, point.open_minutes,
                  point.humidity_pct, point.selection_note),
        ).fetchone()
        conn.execute("UPDATE ball_cans SET lab_reservation_id=%s WHERE code=%s", (row["id"], row["can_code"]))
        points.append(row)
    return {"request": request, "points": points, "idempotent": False}


def unseal(conn, body, actor):
    """确认拆封：把预领的比赛罐转成实验罐。同一单重试只做一次转换。"""
    request = _get_request(conn, body.request_ref, lock=True)
    if request["status"] == "cancelled":
        raise DomainError(409, "This sampling request was cancelled")
    points = _points(conn, request["id"], lock=True)

    converted = conn.execute(
        "SELECT * FROM lab_can_conversions WHERE request_id=%s ORDER BY can_code", (request["id"],),
    ).fetchall()
    converted_codes = {row["can_code"] for row in converted}

    for point in points:
        from domain.warehouse import can as get_can

        item = get_can(conn, point["can_code"], lock=True)
        if item["code"] in converted_codes:
            continue  # 衰减方案同罐两点只转换一次；重试同一张单也不重复扣罐。
        if conn.execute("SELECT 1 FROM can_allocations WHERE can_code=%s", (item["code"],)).fetchone():
            raise DomainError(409, f"{item['code']} was issued to a match before unsealing; the sheet is invalid")
        conn.execute(
            "INSERT INTO lab_can_conversions(can_code,request_id,point_id,factory_seal,converted_by) "
            "VALUES (%s,%s,%s,%s,%s)",
            (item["code"], request["id"], point["id"], item["factory_seal"], actor["username"]),
        )
        # 释放预领标记并把类别翻成实验罐；封证记录保留为历史，但该罐已不再是比赛库存。
        conn.execute(
            "UPDATE ball_cans SET category=%s, lab_reservation_id=NULL WHERE code=%s",
            (Category.LAB.value, item["code"]),
        )
        conn.execute(
            "UPDATE unopened_certificates SET intent='lab_sampling' WHERE can_code=%s", (item["code"],),
        )
        converted_codes.add(item["code"])

    if request["status"] == "submitted":
        request = conn.execute(
            "UPDATE lab_sampling_requests SET status='unsealed' WHERE id=%s RETURNING *", (request["id"],),
        ).fetchone()
    return {"request": request, "points": _points(conn, request["id"]),
            "converted_cans": sorted(converted_codes | {p["can_code"] for p in points})}


def record_reading(conn, body, actor):
    """实测读数经唯一的 bounce_observations 写入路径落库；预计读数永不参与资格。"""
    request = _get_request(conn, body.request_ref, lock=True)
    if request["status"] in ("submitted", "cancelled"):
        raise DomainError(409, "Confirm the can unsealing before recording a measured rebound")
    point = conn.execute(
        "SELECT * FROM lab_sampling_points WHERE request_id=%s AND point_number=%s FOR UPDATE",
        (request["id"], body.point_number),
    ).fetchone()
    if point is None:
        raise DomainError(404, "Sampling point not found")
    if point["observed_test_ref"] is not None:
        raise DomainError(409, "This sampling point already carries a measured reading")

    sample = SimpleNamespace(
        sample_can=point["can_code"], open_minutes=point["open_minutes"],
        humidity_pct=point["humidity_pct"], rebound_cm=body.rebound_cm,
        test_ref=body.test_ref, drop_height_cm=body.drop_height_cm,
    )
    # register 会校验该罐确为 lab_sample，读数条件以补测单规划时点为准。
    observation = bounce_lab.register(conn, sample)
    conn.execute(
        "UPDATE lab_sampling_points SET observed_test_ref=%s WHERE id=%s", (body.test_ref, point["id"]),
    )
    if conn.execute(
        "SELECT 1 FROM lab_sampling_points WHERE request_id=%s AND observed_test_ref IS NULL LIMIT 1",
        (request["id"],),
    ).fetchone() is None:
        request = conn.execute(
            "UPDATE lab_sampling_requests SET status='recorded' WHERE id=%s RETURNING *", (request["id"],),
        ).fetchone()
    return {"request": request, "point": point, "observation": observation, "recorded_by": actor["username"]}


def cancel(conn, request_ref):
    request = _get_request(conn, request_ref, lock=True)
    if request["status"] not in ACTIVE_STATUSES:
        raise DomainError(409, f"A {request['status']} request cannot be cancelled")
    points = _points(conn, request["id"])
    for point in points:
        conn.execute("UPDATE ball_cans SET lab_reservation_id=NULL WHERE code=%s", (point["can_code"],))
    request = conn.execute(
        "UPDATE lab_sampling_requests SET status='cancelled' WHERE id=%s RETURNING *", (request["id"],),
    ).fetchone()
    return {"request": request, "points": points}


def list_requests(conn, shift_date=None):
    if shift_date is None:
        requests_ = conn.execute(
            "SELECT * FROM lab_sampling_requests ORDER BY shift_date DESC, id DESC LIMIT 100",
        ).fetchall()
    else:
        requests_ = conn.execute(
            "SELECT * FROM lab_sampling_requests WHERE shift_date=%s ORDER BY id", (shift_date,),
        ).fetchall()
    return [{"request": row, "points": _points(conn, row["id"])} for row in requests_]
