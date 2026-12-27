"""#55 완료 기준과 재전달 규칙 시험."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.request
import uuid

import psycopg
import pytest

from maat.adapters import db
from maat.entry.worker import topology
from maat.entry.worker.connection import connect
from maat.entry.worker.publish import publish, publish_body

from .conftest import Consumer, dlq_get, queue_depth, saved_count


def test_fake_job_passes_through(consumers: list[Consumer]) -> None:
    mid = publish("ok")
    consumers.append(c := Consumer())
    c.wait_for("saved", mid)
    assert saved_count(mid) == 1
    assert queue_depth() == 0


def test_three_failures_go_to_dlq(consumers: list[Consumer]) -> None:
    mid = publish("fail")
    consumers.append(c := Consumer())
    c.wait_for("rejected", mid)
    headers = dlq_get(mid)
    assert headers is not None, "DLQ에 없다"
    assert headers["x-first-death-reason"] == "rejected"
    assert saved_count(mid) == 0


def test_same_message_twice_saved_once(consumers: list[Consumer]) -> None:
    mid = publish("ok")
    publish("ok", mid)
    consumers.append(c := Consumer())
    c.wait_for("saved", mid)
    c.wait_for("duplicate", mid)
    assert saved_count(mid) == 1


def test_killed_mid_job_is_redelivered_and_saved_once(
    consumers: list[Consumer],
) -> None:
    mid = publish("hang_after_save")
    consumers.append(first := Consumer())
    first.wait_for("saved", mid)
    first.kill()  # 저장은 커밋했고 ack는 못 했다
    consumers.append(second := Consumer())
    again = second.wait_for("received", mid, timeout=30)
    assert again["delivery_count"] == 1
    second.wait_for("duplicate", mid)
    assert saved_count(mid) == 1


def test_job_that_kills_every_consumer_goes_to_dlq_after_three_redeliveries(
    consumers: list[Consumer],
) -> None:
    mid = publish("hang")
    counts: list[int] = []
    waits: list[float] = []
    killed_at = None
    for _ in range(5):
        consumers.append(c := Consumer())
        try:
            rec = c.wait_for("received", mid, timeout=45)
        except TimeoutError:
            c.kill()
            break
        counts.append(rec["delivery_count"])
        if killed_at is not None:
            waits.append(rec["at"] - killed_at)
        c.kill()
        killed_at = time.monotonic()
    print(
        "delivery_count:", counts, "다시 들어오기까지 초:", [round(w, 1) for w in waits]
    )
    assert counts == [0, 1, 2, 3]
    assert [round(w / 10) for w in waits] == [1, 2, 3]  # 10초, 20초, 30초
    headers = dlq_get(mid, timeout=15)
    assert headers is not None, "DLQ에 없다"
    assert headers["x-first-death-reason"] == "delivery_limit"
    assert saved_count(mid) == 0


def test_job_longer_than_heartbeat_keeps_connection_and_runs_once(
    consumers: list[Consumer],
) -> None:
    # 하트비트를 2초로 줄이고 작업은 10초 걸리게 한다.
    # 예전 BlockingConnection은 이 작업 중에 연결이 끊겼다(PR 본문의 대조 실험).
    consumers.append(c := Consumer(MAAT_RABBITMQ_HEARTBEAT="2", MAAT_SLOW_SECONDS="10"))
    mid = publish("slow")
    start = c.wait_for("received", mid)
    done = c.wait_for("acked", mid, timeout=30)
    print("걸린 초:", round(done["at"] - start["at"], 1))
    assert done["at"] - start["at"] >= 10
    after = publish("ok")  # 같은 연결로 다음 작업도 받는다
    c.wait_for("acked", after)
    assert not [r for r in c.seen if r["event"] == "connection_closed"]
    assert [
        r["delivery_count"]
        for r in c.seen
        if r.get("message_id") == mid and r["event"] == "received"
    ] == [0]
    assert saved_count(mid) == 1
    assert queue_depth() == 0


def test_judge_queue_has_its_settings_on_the_broker() -> None:
    # 선언한 인자가 RabbitMQ에 실제로 걸려 있는지 관리 API로 본다.
    url = "http://127.0.0.1:15672/api/queues/%2F/" + topology.QUEUE
    req = urllib.request.Request(url)
    cred = f"{os.environ['MAAT_RABBITMQ_USER']}:{os.environ['MAAT_RABBITMQ_PASSWORD']}"
    req.add_header("Authorization", "Basic " + base64.b64encode(cred.encode()).decode())
    with urllib.request.urlopen(req, timeout=10) as resp:
        args = json.load(resp)["arguments"]
    print("maat.judge 인자:", args)
    assert args == topology.QUEUE_ARGS
    assert args["x-consumer-timeout"] == 7_200_000


def test_engine_account_cannot_write_outside_maat_schema() -> None:
    with db.connect() as conn:
        conn.autocommit = True
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE SCHEMA app")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE public.t (x int)")


def test_ports_open_only_on_local_mac() -> None:
    out = subprocess.run(
        ["docker", "compose", "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
        cwd="..",
    ).stdout
    ports = [
        p for s in json.loads(out)["services"].values() for p in s.get("ports", [])
    ]
    assert ports
    assert {p["host_ip"] for p in ports} == {"127.0.0.1"}


# 소비자 오류 처리(#70). 오류는 세 갈래다(ADR-0006).
# 일시 오류는 위 test_three_failures_go_to_dlq가 본다.


def drop_engine_db_sessions() -> int:
    """판정 엔진 계정의 다른 DB 연결을 모두 끊는다. 끊은 수를 돌려준다.

    같은 계정의 연결은 관리 권한 없이 끊을 수 있다.
    """
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE usename = current_user AND pid <> pg_backend_pid()"
        ).fetchall()
    return len(rows)


def test_db_lost_mid_job_stops_consumer_and_next_one_saves_once(
    consumers: list[Consumer],
) -> None:
    consumers.append(first := Consumer(MAAT_SLOW_SECONDS="3"))
    mid = publish("slow")
    first.wait_for("received", mid)
    assert drop_engine_db_sessions() >= 1
    assert first.wait_exit() != 0, "알 수 없는 오류인데 소비자가 끝나지 않았다"
    assert "crashed" in first.events(mid)
    assert "acked" not in first.events(mid)
    consumers.append(second := Consumer())
    again = second.wait_for("received", mid, timeout=30)
    assert again["delivery_count"] == 1
    second.wait_for("acked", mid)
    assert saved_count(mid) == 1
    assert queue_depth() == 0


BROKEN_JOBS = {
    "JSON이 깨짐": b"{not json",
    "객체가 아님": b"[1, 2]",
    "kind가 없음": b'{"what": "ok"}',
    "모르는 kind": b'{"kind": "nope"}',
}


def test_broken_jobs_go_to_dlq_and_consumer_keeps_going(
    consumers: list[Consumer],
) -> None:
    ids = {name: str(uuid.uuid4()) for name in BROKEN_JOBS}
    for name, body in BROKEN_JOBS.items():
        publish_body(body, ids[name])
    publish_body(b'{"kind": "ok"}', None)  # message_id가 없음
    after = publish("ok")
    consumers.append(c := Consumer())
    c.wait_for("acked", after)
    for mid in [*ids.values(), None]:
        assert c.events(mid) == ["rejected"], mid
        headers = dlq_get(mid)
        assert headers is not None, f"DLQ에 없다: {mid}"
        assert headers["x-first-death-reason"] == "rejected"
        # 다시 넣지 않았다. 거부도 delivery-count를 1 올리므로 acquired-count를 본다.
        assert headers["x-acquired-count"] == 1
    assert c.proc.poll() is None
    assert queue_depth() == 0


def test_channel_closed_alone_stops_consumer(consumers: list[Consumer]) -> None:
    # 없는 배달 번호로 ack하면 RabbitMQ가 연결은 두고 채널만 닫는다
    # (PRECONDITION_FAILED).
    consumers.append(c := Consumer())
    mid = publish("bad_ack")
    c.wait_for("received", mid)
    assert c.wait_exit() != 0, "채널이 닫혔는데 소비자가 끝나지 않았다"
    assert [r for r in c.seen if r["event"] == "channel_closed"]
    assert not [r for r in c.seen if r["event"] == "connection_closed"]


def test_consumer_cancelled_by_broker_stops_consumer(
    consumers: list[Consumer],
) -> None:
    # 큐를 지우면 RabbitMQ가 소비자를 취소한다(Basic.Cancel).
    # 2시간 소비자 시간 초과도 소비자 취소다(ADR-0006).
    consumers.append(c := Consumer())
    c.wait_for("ready", None)
    mq = connect()
    try:
        mq.channel().queue_delete(topology.QUEUE)
    finally:
        mq.close()
    assert c.wait_exit() != 0, "소비가 취소됐는데 소비자가 끝나지 않았다"
    assert [r for r in c.seen if r["event"] == "consumer_cancelled"]
