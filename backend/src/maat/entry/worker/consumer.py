"""첫 단계의 가짜 소비자(#55). 판정 대신 받은 작업을 그대로 저장한다.

가짜 작업의 kind:
- ok: 저장하고 ack한다.
- fail: 늘 일시 오류를 내는 호출을 감싸개로 부른다.
  3회 실패하면 requeue 없이 거부해 DLQ로 보낸다.
- hang: 아무것도 저장하지 않고 멈춘다. 시험이 소비자를 죽여 "ack 전에 끊김"을 만든다.
- hang_after_save: 저장을 커밋한 뒤 ack 전에 멈춘다.
  다시 들어와도 한 번만 저장되는지 본다.

    just secret run uv run --directory backend python -m maat.entry.worker.consumer
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from maat.adapters import db
from maat.adapters.call import TransientError, call
from maat.entry.worker import topology
from maat.entry.worker.connection import connect


def log(event: str, **fields: object) -> None:
    """한 줄 기록을 표준 출력에 쓴다. 시험이 이 줄을 읽는다."""
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def always_fails() -> None:
    """가짜 바깥 호출. 늘 일시 오류다."""
    raise TransientError("가짜 일시 오류")


def main() -> None:
    """큐에서 작업을 하나씩 받아 처리한다."""
    conn = db.connect()
    db.ensure_tables(conn)
    mq = connect()
    channel = mq.channel()
    topology.declare(channel)
    channel.basic_qos(prefetch_count=1)
    base = float(os.environ.get("MAAT_RETRY_BASE_SECONDS", "1.0"))

    def on_message(ch: Any, method: Any, props: Any, body: bytes) -> None:
        job = json.loads(body)
        message_id = props.message_id
        count = (props.headers or {}).get("x-delivery-count", 0)
        log("received", message_id=message_id, kind=job["kind"], delivery_count=count)

        if job["kind"] == "fail":
            try:
                call(always_fails, base=base, sleep=mq.sleep)
            except TransientError:
                log("rejected", message_id=message_id, reason="3회 실패")
                ch.basic_reject(method.delivery_tag, requeue=False)
                return
        if job["kind"] == "hang":
            while True:
                time.sleep(3600)

        saved = db.save_once(conn, message_id, job)
        log("saved" if saved else "duplicate", message_id=message_id)
        if job["kind"] == "hang_after_save":
            while True:
                time.sleep(3600)
        ch.basic_ack(method.delivery_tag)

    channel.basic_consume(topology.QUEUE, on_message, auto_ack=False)
    log("ready", queue=topology.QUEUE)
    channel.start_consuming()


if __name__ == "__main__":
    main()
