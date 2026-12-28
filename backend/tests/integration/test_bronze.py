"""브론즈 표를 실제 PostgreSQL에 쓴다(#83). 근거 출처는 가짜라 바깥 호출이 없다."""

from __future__ import annotations

import uuid
from typing import Any

from maat.adapters import db
from maat.adapters.db.bronze import PgBronzeStore
from maat.core.bronze import (
    LAW_API,
    LAW_MCP,
    Request,
    collect_precedent,
    fetch_once,
    request_key,
)

OC = "fakeoc-integration"


class Source:
    def __init__(self) -> None:
        self.calls = 0

    def fetch(self, req: Request) -> dict[str, Any]:
        self.calls += 1
        return {"PrecService": {"판례정보일련번호": req.args["ID"], "판례내용": "본문"}}


def store() -> PgBronzeStore:
    s = PgBronzeStore(db.connect())
    s.ensure()
    return s


def test_same_request_is_saved_once() -> None:
    s, src = store(), Source()
    prec = f"t-{uuid.uuid4()}"
    assert collect_precedent(src, s, prec) is True
    assert collect_precedent(src, s, prec) is False
    assert src.calls == 1
    key = request_key(Request(LAW_API, "prec", {"ID": prec}))
    assert s.count(key) == 1
    # 다른 연결에서도 보인다(커밋됐다).
    assert store().get(key) == {
        "PrecService": {"판례정보일련번호": prec, "판례내용": "본문"}
    }


def test_as_of_is_stored_as_date() -> None:
    s = store()
    req = Request(
        LAW_MCP,
        "get_law_as_of_date",
        {"law_name": f"시험법-{uuid.uuid4()}", "no": "제1조", "date": "20200101"},
    )

    class Empty:
        def fetch(self, req: Request) -> dict[str, Any]:
            return {"content": []}

    fetch_once(Empty(), s, req)
    row = s.conn.execute(
        "SELECT as_of::text FROM maat.bronze_response WHERE request_key = %s",
        (request_key(req),),
    ).fetchone()
    assert row == ("2020-01-01",)


def test_no_oc_left_in_bronze(monkeypatch) -> None:
    """Open API가 OC 든 링크를 돌려줘도 표에는 OC가 남지 않는다. 진짜 키도 찾는다."""
    import io
    import json
    import os

    from maat.adapters import lawapi

    class Http(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> None:
            self.close()

    def urlopen(url: str, timeout: float) -> Http:
        body = {
            "PrecService": {"판례상세링크": f"?OC={OC}&ID=1", "판례내용": f"끝 {OC}"}
        }
        return Http(json.dumps(body, ensure_ascii=False).encode())

    monkeypatch.setattr(lawapi.urllib.request, "urlopen", urlopen)
    s = store()
    collect_precedent(lawapi.LawApi(OC), s, f"t-{uuid.uuid4()}")
    dump = s.dump()
    assert "OC=" not in dump
    assert OC not in dump
    real = os.environ.get("LAW_OC")
    if real:
        assert real not in dump
