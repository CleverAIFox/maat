"""설정을 읽어 어댑터를 고른다(ADR-0015 결정 8). 입구는 어댑터 대신 이것을 부른다."""

from __future__ import annotations

from typing import Any

from maat.core.bronze import LAW_API, LAW_MCP, Request, SourceError


class Sources:
    """요청의 출처(law-mcp, law-api)에 따라 어댑터를 고르는 근거 출처."""

    def __init__(self, by_source: dict[str, Any]) -> None:
        self.by_source = by_source

    def fetch(self, req: Request) -> dict[str, Any]:
        """출처에 맞는 어댑터로 요청을 보낸다.

        Raises:
            SourceError: 모르는 출처일 때.
        """
        adapter = self.by_source.get(req.source)
        if adapter is None:
            raise SourceError(f"모르는 출처: {req.source}")
        return adapter.fetch(req)


def sources() -> Sources:
    """law-mcp와 법제처 Open API 근거 출처. Open API 키는 LAW_OC에서 읽는다."""
    from maat.adapters.lawapi import LawApi
    from maat.adapters.lawmcp import LawMcp

    return Sources({LAW_MCP: LawMcp(), LAW_API: LawApi()})


def bronze_store():
    """PostgreSQL 브론즈 저장소. 표가 없으면 만든다. 계정은 MAAT_DB_* 환경 변수."""
    from maat.adapters import db
    from maat.adapters.db.bronze import PgBronzeStore

    store = PgBronzeStore(db.connect())
    store.ensure()
    return store
