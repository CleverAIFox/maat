"""첫 단계의 가짜 소비자(#55). 판정 대신 받은 작업을 그대로 저장한다.

가짜 작업의 kind:
- ok: 저장하고 ack한다.
- fail: 늘 일시 오류를 내는 호출을 감싸개로 부른다.
  3회 실패하면 requeue 없이 거부해 DLQ로 보낸다.
- hang: 아무것도 저장하지 않고 멈춘다. 시험이 소비자를 죽여 "ack 전에 끊김"을 만든다.
- hang_after_save: 저장을 커밋한 뒤 ack 전에 멈춘다.
  다시 들어와도 한 번만 저장되는지 본다.
- slow: MAAT_SLOW_SECONDS초(기본 10) 걸린 뒤 저장하고 ack한다.
  하트비트 시간보다 오래 걸려도 연결이 끊기지 않는지 본다.
- bad_ack: 없는 배달 번호로 ack한다. RabbitMQ가 채널만 닫는 경우를 만든다.

오류는 세 갈래로 나눈다(ADR-0006, #70).
- 일시 오류: 호출 감싸개가 총 3번 시도하고, 다 실패하면 requeue 없이 거부해
  DLQ로 보낸다.
- 다시 해도 안 되는 오류(BadJob): JSON이 깨짐, 필요한 칸이나 message_id가 없음, 모르는
  kind. 바로 requeue 없이 거부해 DLQ로 보내고 다음 작업을 받는다.
- 알 수 없는 오류: DB 끊김, 예상 못 한 예외, 채널 닫힘, 소비 취소. 기록하고 프로세스를
  실패로 끝낸다. ack하지 않은 작업은 RabbitMQ가 다시 넣고, 3번을 넘으면 DLQ로 간다.
  pika는 메시지 처리 함수의 예외를 기록만 하고 넘어가므로, 처리 함수가 예외를 직접 잡아
  끝낸다. 그대로 두면 ack하지 않은 작업 하나 때문에(prefetch 1) 켜진 채로 멈춘다.

    just secret run uv run --directory backend python -m maat.entry.worker.consumer
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, cast

from maat.adapters import db
from maat.adapters.call import TransientError, call
from maat.entry.worker import topology
from maat.entry.worker.connection import connect
from maat.entry.worker.publish import KINDS


def log(event: str, **fields: object) -> None:
    """한 줄 기록을 표준 출력에 쓴다. 시험이 이 줄을 읽는다."""
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def always_fails() -> None:
    """가짜 바깥 호출. 늘 일시 오류다."""
    raise TransientError("가짜 일시 오류")


class BadJob(Exception):
    """다시 해도 처리할 수 없는 작업. 거부해 DLQ로 보낸다."""


def parse(body: bytes, message_id: str | None) -> dict[str, Any]:
    """작업 본문을 읽고 모양을 검사한다.

    Args:
        body: 메시지 본문.
        message_id: 메시지 속성의 message_id.

    Returns:
        작업. kind가 KINDS 중 하나인 객체다.

    Raises:
        BadJob: JSON이 깨졌거나, 객체가 아니거나, message_id나 kind가 없거나
            모르는 kind일 때.
    """
    if not message_id:
        raise BadJob("message_id가 없다")
    try:
        job = json.loads(body)
    except ValueError as e:  # UnicodeDecodeError도 ValueError다
        raise BadJob(f"JSON이 깨졌다: {e}") from e
    if not isinstance(job, dict):
        raise BadJob("작업이 JSON 객체가 아니다")
    kind = cast(dict[str, Any], job).get("kind")
    if kind not in KINDS:
        raise BadJob(f"모르는 kind: {kind!r}")
    return cast(dict[str, Any], job)


def main() -> None:
    """큐에서 작업을 하나씩 받아 처리한다. 알 수 없는 오류가 나면 실패로 끝난다."""
    conn = db.connect()
    db.ensure_tables(conn)
    stop = threading.Event()

    def on_close(_connection: Any, reason: object) -> None:
        log("connection_closed", reason=str(reason))
        stop.set()

    def on_cancel(frame: Any) -> None:
        log("consumer_cancelled", consumer_tag=frame.method.consumer_tag)
        stop.set()

    mq = connect(on_close)
    channel = mq.channel()
    topology.declare(channel)
    channel.basic_qos(prefetch_count=1)
    base = float(os.environ.get("MAAT_RETRY_BASE_SECONDS", "1.0"))
    slow = float(os.environ.get("MAAT_SLOW_SECONDS", "10"))

    def handle(ch: Any, method: Any, props: Any, body: bytes) -> None:
        message_id = props.message_id
        try:
            job = parse(body, message_id)
        except BadJob as e:
            log("rejected", message_id=message_id, reason=str(e))
            ch.basic_reject(method.delivery_tag, requeue=False)
            return
        count = (props.headers or {}).get("x-delivery-count", 0)
        log("received", message_id=message_id, kind=job["kind"], delivery_count=count)

        if job["kind"] == "fail":
            try:
                call(always_fails, base=base)
            except TransientError:
                log("rejected", message_id=message_id, reason="3회 실패")
                ch.basic_reject(method.delivery_tag, requeue=False)
                return
        if job["kind"] == "bad_ack":
            ch.basic_ack(method.delivery_tag + 1000)
            return
        if job["kind"] == "hang":
            threading.Event().wait()
        if job["kind"] == "slow":
            time.sleep(slow)

        saved = db.save_once(conn, message_id, job)
        log("saved" if saved else "duplicate", message_id=message_id)
        if job["kind"] == "hang_after_save":
            threading.Event().wait()
        ch.basic_ack(method.delivery_tag)
        log("acked", message_id=message_id)

    def on_message(ch: Any, method: Any, props: Any, body: bytes) -> None:
        try:
            handle(ch, method, props, body)
        except Exception as e:
            log("crashed", message_id=props.message_id, error=repr(e))
            stop.set()

    channel.add_on_cancel_callback(on_cancel)
    channel.basic_consume(topology.QUEUE, on_message, auto_ack=False)
    log("ready", queue=topology.QUEUE)
    # 받은 메시지는 채널의 작업 스레드가 처리한다. 이 스레드는 끝낼 신호를 기다린다.
    # pika.Connection의 채널은 닫힘 알림을 받는 공개 함수가 없어 1초마다 상태를 본다.
    while not stop.wait(1):
        if channel.is_closed and not mq.is_closed:
            log("channel_closed")
            break
    # 정리하지 않고 바로 끝낸다. 작업 스레드가 멈춰 있어도 기다리지 않고, 연결이 끊기면
    # RabbitMQ가 ack하지 않은 작업을 다시 넣는다.
    os._exit(1)


if __name__ == "__main__":
    main()
