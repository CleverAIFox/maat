"""PostgreSQL `maat` 스키마. Python 판정 엔진만 쓴다(ADR-0015 결정 2)."""

from __future__ import annotations

import json
import os
from typing import Any

import psycopg

DDL = """
CREATE TABLE IF NOT EXISTS maat.processed_message (
    message_id   text PRIMARY KEY,
    processed_at timestamptz NOT NULL DEFAULT now()
);
-- 첫 단계의 가짜 판정 결과. message_id에 일부러 유일 제약을 두지 않는다.
-- 중복은 processed_message가 막는지 시험으로 본다.
CREATE TABLE IF NOT EXISTS maat.fake_result (
    id         bigserial PRIMARY KEY,
    message_id text NOT NULL,
    body       jsonb NOT NULL,
    saved_at   timestamptz NOT NULL DEFAULT now()
);
"""


def connect() -> psycopg.Connection[Any]:
    """판정 엔진 계정으로 maat DB에 붙는다.

    계정은 `just secret run`이 넘긴 환경 변수에서 읽는다.

    Returns:
        열린 연결.

    Raises:
        KeyError: MAAT_DB_USER나 MAAT_DB_PASSWORD가 없을 때.
    """
    return psycopg.connect(
        host=os.environ.get("MAAT_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("MAAT_DB_PORT", "5432")),
        dbname="maat",
        user=os.environ["MAAT_DB_USER"],
        password=os.environ["MAAT_DB_PASSWORD"],
    )


def ensure_tables(conn: psycopg.Connection[Any]) -> None:
    """첫 단계의 표를 만든다. 이미 있으면 그대로 둔다."""
    with conn.transaction():
        conn.execute(DDL)


def save_once(
    conn: psycopg.Connection[Any], message_id: str, body: dict[str, Any]
) -> bool:
    """처리한 메시지 표와 결과를 한 트랜잭션으로 쓴다(멱등 소비자, ADR-0015 결정 4).

    Args:
        conn: 연결.
        message_id: 메시지 id.
        body: 저장할 결과.

    Returns:
        새로 저장했으면 참, 이미 처리한 메시지라 버렸으면 거짓.
    """
    with conn.transaction():
        cur = conn.execute(
            "INSERT INTO maat.processed_message (message_id) VALUES (%s)"
            " ON CONFLICT DO NOTHING",
            (message_id,),
        )
        if cur.rowcount == 0:
            return False
        conn.execute(
            "INSERT INTO maat.fake_result (message_id, body) VALUES (%s, %s)",
            (message_id, json.dumps(body)),
        )
    return True
