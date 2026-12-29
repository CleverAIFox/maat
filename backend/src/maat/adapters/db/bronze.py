"""브론즈 표: 법제처 원응답(jsonb)을 요청 키 하나에 한 줄로 둔다.

ADR-0013 결정 1-1, #83.

실버(조문·시점 표)와 골드(마트)는 dbt로 만든다(#79).
"""

from __future__ import annotations

import json
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from maat.core.bronze import Request

DDL = """
CREATE TABLE IF NOT EXISTS maat.bronze_response (
    request_key text PRIMARY KEY,
    source      text NOT NULL,
    op          text NOT NULL,
    args        jsonb NOT NULL,
    as_of       date,
    response    jsonb NOT NULL,
    fetched_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bronze_response_op ON maat.bronze_response (source, op);
"""


class PgBronzeStore:
    """PostgreSQL `maat.bronze_response`에 쓰는 브론즈 저장소."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        # 읽기가 연 암묵 트랜잭션 안에서 쓰면 transaction()이 세이브포인트가 되어
        # 커밋되지 않는다. 자동 커밋으로 두고 쓰기만 transaction()으로 묶는다.
        conn.autocommit = True
        self.conn = conn

    def ensure(self) -> None:
        """표를 만든다. 이미 있으면 그대로 둔다."""
        with self.conn.transaction():
            self.conn.execute(DDL)

    def get(self, key: str) -> dict[str, Any] | None:
        """저장한 원응답을 돌려준다. 없으면 None."""
        row = self.conn.execute(
            "SELECT response FROM maat.bronze_response WHERE request_key = %s", (key,)
        ).fetchone()
        return row[0] if row else None

    def put(self, req: Request, key: str, response: dict[str, Any]) -> bool:
        """원응답을 저장한다. 같은 키가 있으면 그대로 두고 거짓을 돌려준다."""
        with self.conn.transaction():
            cur = self.conn.execute(
                "INSERT INTO maat.bronze_response"
                " (request_key, source, op, args, as_of, response)"
                " VALUES (%s, %s, %s, %s, to_date(%s, 'YYYYMMDD'), %s)"
                " ON CONFLICT (request_key) DO NOTHING",
                (
                    key,
                    req.source,
                    req.op,
                    Jsonb(req.args),
                    req.as_of,
                    Jsonb(response),
                ),
            )
        return cur.rowcount == 1

    def count(self, key: str | None = None) -> int:
        """줄 수. key를 주면 그 키의 줄 수."""
        sql = "SELECT count(*) FROM maat.bronze_response"
        row = (
            self.conn.execute(sql + " WHERE request_key = %s", (key,))
            if key
            else self.conn.execute(sql)
        ).fetchone()
        assert row
        return row[0]

    def responses(self, source: str, op: str) -> list[tuple[dict[str, Any], Any]]:
        """한 출처·요청 이름의 (인자, 원응답) 전부. 요청 키 차례로."""
        return [
            (r[0], r[1])
            for r in self.conn.execute(
                "SELECT args, response FROM maat.bronze_response"
                " WHERE source = %s AND op = %s ORDER BY request_key",
                (source, op),
            ).fetchall()
        ]

    def dump(self) -> str:
        """모든 원응답을 글 하나로. OC 키가 남았는지 보는 시험에 쓴다."""
        rows = self.conn.execute(
            "SELECT args, response FROM maat.bronze_response"
        ).fetchall()
        return json.dumps([list(r) for r in rows], ensure_ascii=False)
