"""로컬 맥의 PostgreSQL·RabbitMQ로 도는 시험. 계정이 환경에 없으면 건너뛴다.

just secret run docker compose up -d --wait
just secret run uv run --directory backend pytest tests/integration -v
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any, cast

import pytest

NEEDED = (
    "MAAT_DB_USER",
    "MAAT_DB_PASSWORD",
    "MAAT_RABBITMQ_USER",
    "MAAT_RABBITMQ_PASSWORD",
)
if not all(os.environ.get(n) for n in NEEDED):
    pytest.skip("계정이 없다: just secret run으로 실행한다", allow_module_level=True)

from maat.adapters import db  # noqa: E402
from maat.entry.worker import topology  # noqa: E402
from maat.entry.worker.connection import connect  # noqa: E402


class Consumer:
    """소비자 프로세스 하나. 표준 출력의 기록 줄을 모은다."""

    def __init__(self, **extra_env: str) -> None:
        env = {**os.environ, "MAAT_RETRY_BASE_SECONDS": "0.05", **extra_env}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "maat.entry.worker.consumer"],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        self.lines: queue.Queue[dict[str, Any]] = queue.Queue()
        self.seen: list[dict[str, Any]] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            print("소비자:", line.rstrip())
            rec = json.loads(line)
            self.seen.append(rec)
            self.lines.put(rec)

    def wait_for(
        self, event: str, message_id: str | None, timeout: float = 60
    ) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            try:
                rec = self.lines.get(timeout=left)
            except queue.Empty:
                break
            if rec["event"] == event and rec.get("message_id") == message_id:
                rec["at"] = time.monotonic()
                return rec
        raise TimeoutError(f"{event} {message_id}를 {timeout}초 안에 못 봤다")

    def wait_exit(self, timeout: float = 30) -> int:
        """소비자가 스스로 끝나기를 기다려 종료 코드를 돌려준다."""
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"소비자가 {timeout}초 안에 끝나지 않았다") from None

    def events(self, message_id: str | None) -> list[str]:
        """이 메시지에 대해 본 기록 줄의 event를 차례로 돌려준다."""
        return [
            r["event"]
            for r in self.seen
            if "message_id" in r and r["message_id"] == message_id
        ]

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait()


@pytest.fixture
def consumers() -> Iterator[list[Consumer]]:
    started: list[Consumer] = []
    yield started
    for c in started:
        if c.proc.poll() is None:
            c.kill()


@pytest.fixture(autouse=True)
def clean_queues() -> None:
    mq = connect()
    ch = mq.channel()
    topology.declare(ch)
    ch.queue_purge(topology.QUEUE)
    ch.queue_purge(topology.DLQ)
    mq.close()


def saved_count(message_id: str) -> int:
    with db.connect() as conn:
        db.ensure_tables(conn)
        row = conn.execute(
            "SELECT count(*) FROM maat.fake_result WHERE message_id = %s", (message_id,)
        ).fetchone()
    assert row
    return row[0]


def dlq_get(message_id: str, timeout: float = 10) -> dict[str, Any] | None:
    """DLQ에서 해당 메시지를 꺼낸다. 없으면 None."""
    end = time.monotonic() + timeout
    mq = connect()
    try:
        ch = mq.channel()
        while time.monotonic() < end:
            got = cast(tuple[Any, Any, Any], ch.basic_get(topology.DLQ, auto_ack=True))
            method, props, _ = got
            if method and props is not None and props.message_id == message_id:
                return {str(k): v for k, v in (props.headers or {}).items()}
            if not method:
                time.sleep(0.5)
        return None
    finally:
        mq.close()


def queue_depth() -> int:
    mq = connect()
    try:
        ok = mq.channel().queue_declare(topology.QUEUE, passive=True)
        count = ok.method.message_count
        assert count is not None
        return count
    finally:
        mq.close()
