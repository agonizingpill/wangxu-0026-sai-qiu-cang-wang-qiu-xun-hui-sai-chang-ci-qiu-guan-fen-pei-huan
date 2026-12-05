"""In-memory stand-in for psycopg connections, enough to drive the sampling domain offline."""
from copy import deepcopy


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    """Recognizes the SQL shapes used by domain.lab_sampling and its helpers."""

    def __init__(self):
        self.lots = {"BL-ROUND": {"code": "BL-ROUND", "surface": "hard"}}
        self.matches = {}
        self.users = {"operator": {"username": "operator"}}
        self.cans = {}
        self.certificates = {}
        self.allocations = set()
        self.requests = {}
        self.points = {}
        self.conversions = {}
        self.observations = {}
        self._request_id = 0
        self._point_id = 0

    def add_match_stock(self, code, lot="BL-ROUND", seal=None, *, intact=True,
                        allocated=False, category="match_stock"):
        self.cans[code] = {"code": code, "lot": lot, "factory_seal": seal or f"F-{code}",
                           "category": category, "lab_reservation_id": None}
        if intact is not None:
            self.certificates[code] = {"can_code": code, "intact": intact, "intent": "match_issue"}
        if allocated:
            self.allocations.add(code)

    # -- tiny SQL router keyed on stable fragments ------------------------------------
    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        if "FROM ball_cans WHERE code" in text:
            code = params[0]
            row = self.cans.get(code)
            return FakeResult([dict(row)] if row else [])
        if "FROM ball_lots" in text and "WHERE code" in text:
            row = self.lots.get(params[0])
            return FakeResult([dict(row)] if row else [])
        if "FROM tournament_matches" in text and "WHERE m.code" in text:
            row = self.matches.get(params[0])
            return FakeResult([dict(row)] if row else [])
        if "FROM lab_sampling_requests WHERE request_ref" in text:
            row = self._request_by_ref(params[0])
            return FakeResult([dict(row)] if row else [])
        if "count(*) AS n FROM lab_sampling_requests" in text:
            shift = params[0]
            n = sum(1 for r in self.requests.values()
                    if r["shift_date"] == shift and r["status"] in params[1])
            return FakeResult([{"n": n}])
        if text.startswith("SELECT b.code"):
            return FakeResult(self._eligible_rows(params))
        if "count(*) AS n FROM ball_cans b" in text:
            lot, _category, chosen = params
            n = sum(1 for code, can in self.cans.items()
                    if can["lot"] == lot and can["category"] == "match_stock"
                    and self.certificates.get(code, {}).get("intact")
                    and self.certificates.get(code, {}).get("intent") == "match_issue"
                    and code not in self.allocations and code not in self.conversions
                    and code not in chosen)
            return FakeResult([{"n": n}])
        if text.startswith("INSERT INTO lab_sampling_requests"):
            return FakeResult([self._insert_request(params)])
        if text.startswith("INSERT INTO lab_sampling_points"):
            return FakeResult([self._insert_point(params)])
        if text.startswith("UPDATE ball_cans SET lab_reservation_id=NULL"):
            self.cans[params[0]]["lab_reservation_id"] = None
            return FakeResult([])
        if text.startswith("UPDATE ball_cans SET lab_reservation_id"):
            point_id, code = params
            self.cans[code]["lab_reservation_id"] = point_id
            return FakeResult([])
        if text.startswith("SELECT 1 FROM lab_sampling_points WHERE request_id"):
            has_open = any(p["request_id"] == params[0] and p["observed_test_ref"] is None
                           for p in self.points.values())
            return FakeResult([{"1": 1}] if has_open else [])
        if "FROM lab_sampling_points WHERE request_id" in text and "AND point_number" in text:
            request_id, point_number = params
            row = next((p for p in self.points.values()
                        if p["request_id"] == request_id and p["point_number"] == point_number), None)
            return FakeResult([dict(row)] if row else [])
        if "FROM lab_sampling_points WHERE request_id" in text:
            rows = [dict(p) for p in self.points.values() if p["request_id"] == params[0]]
            rows.sort(key=lambda p: p["point_number"])
            return FakeResult(rows)
        if text.startswith("SELECT * FROM lab_can_conversions WHERE request_id"):
            rows = [dict(v) for v in self.conversions.values() if v["request_id"] == params[0]]
            return FakeResult(rows)
        if text.startswith("SELECT 1 FROM can_allocations"):
            return FakeResult([{"1": 1}] if params[0] in self.allocations else [])
        if text.startswith("INSERT INTO lab_can_conversions"):
            can_code, request_id, point_id, seal, actor = params
            if can_code in self.conversions:
                raise AssertionError(f"duplicate conversion for {can_code}")
            self.conversions[can_code] = {"can_code": can_code, "request_id": request_id,
                                          "point_id": point_id, "factory_seal": seal,
                                          "converted_by": actor}
            return FakeResult([])
        if text.startswith("UPDATE ball_cans SET category"):
            category, code = params
            self.cans[code]["category"] = category
            self.cans[code]["lab_reservation_id"] = None
            return FakeResult([])
        if text.startswith("UPDATE unopened_certificates SET intent"):
            self.certificates[params[0]]["intent"] = "lab_sampling"
            return FakeResult([])
        if text.startswith("UPDATE lab_sampling_requests SET status='unsealed'"):
            self.requests[params[0]]["status"] = "unsealed"
            return FakeResult([dict(self.requests[params[0]])])
        if text.startswith("UPDATE lab_sampling_requests SET status='recorded'"):
            self.requests[params[0]]["status"] = "recorded"
            return FakeResult([dict(self.requests[params[0]])])
        if text.startswith("UPDATE lab_sampling_requests SET status='cancelled'"):
            self.requests[params[0]]["status"] = "cancelled"
            return FakeResult([dict(self.requests[params[0]])])
        if text.startswith("UPDATE lab_sampling_points SET observed_test_ref"):
            test_ref, point_id = params
            for point in self.points.values():
                if point["id"] == point_id:
                    point["observed_test_ref"] = test_ref
            return FakeResult([])
        if text.startswith("INSERT INTO bounce_observations"):
            return FakeResult([self._insert_observation(params)])
        if "FROM bounce_observations t JOIN ball_cans" in text:
            rows = [dict(o) for o in self.observations.values()]
            return FakeResult(rows)
        if "FROM lab_sampling_requests ORDER BY" in text:
            rows = [dict(r) for r in self.requests.values()]
            return FakeResult(rows)
        raise AssertionError(f"unhandled SQL: {text}")

    # -- helpers -----------------------------------------------------------------------
    def _request_by_ref(self, ref):
        return next((r for r in self.requests.values() if r["request_ref"] == ref), None)

    def _eligible_rows(self, params):
        lot, category = params
        rows = []
        for code, can in self.cans.items():
            cert = self.certificates.get(code)
            if can["lot"] != lot or can["category"] != category or not cert or not cert["intact"]:
                continue
            if cert["intent"] != "match_issue":
                continue
            rows.append({"code": code, "lot": lot, "factory_seal": can["factory_seal"],
                         "category": can["category"], "lab_reservation_id": can["lab_reservation_id"],
                         "intact": True, "intent": cert["intent"],
                         "unallocated": code not in self.allocations,
                         "unconverted": code not in self.conversions})
        rows.sort(key=lambda r: r["code"])
        return rows

    def _insert_request(self, params):
        (ref, lot, shift_date, design, humidity, target_minutes, match_code, note, actor) = params
        self._request_id += 1
        row = {"id": self._request_id, "request_ref": ref, "lot": lot, "shift_date": shift_date,
               "design": design, "humidity_pct": humidity, "target_open_minutes": target_minutes,
               "match_code": match_code, "uncertainty_note": note, "status": "submitted",
               "created_by": actor}
        self.requests[self._request_id] = row
        return dict(row)

    def _insert_point(self, params):
        request_id, point_number, code, minutes, humidity, note = params
        self._point_id += 1
        row = {"id": self._point_id, "request_id": request_id, "point_number": point_number,
               "can_code": code, "open_minutes": minutes, "humidity_pct": humidity,
               "selection_note": note, "observed_test_ref": None}
        self.points[self._point_id] = row
        return dict(row)

    def _insert_observation(self, params):
        sample_can, minutes, humidity, rebound, test_ref, drop_height = params
        row = {"sample_can": sample_can, "open_minutes": minutes, "humidity_pct": humidity,
               "rebound_cm": rebound, "test_ref": test_ref, "drop_height_cm": drop_height}
        self.observations[test_ref] = row
        return dict(row)

    def transaction(self):
        class _Ctx:
            def __enter__(self_inner):
                return self

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()

    def snapshot(self):
        return deepcopy({"cans": self.cans, "conversions": self.conversions,
                         "requests": self.requests, "points": self.points,
                         "observations": self.observations})
