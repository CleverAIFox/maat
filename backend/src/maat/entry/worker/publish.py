"""가짜 작업을 하나 넣는 시험용 발행자(#55). 발행 확인(publisher confirm)을 받는다.

just secret run uv run --directory backend python -m maat.entry.worker.publish ok
"""

from __future__ import annotations

import json
import sys
import threading
import uuid
from typing import Any

import pika

from maat.entry.worker import topology
from maat.entry.worker.connection import connect

KINDS = ("ok", "fail", "hang", "hang_after_save", "slow", "bad_ack")


def publish(kind: str, message_id: str | None = None) -> str:
    """가짜 작업을 넣고, RabbitMQ가 받았다고 확인하면 메시지 id를 돌려준다.

    Args:
        kind: 가짜 작업 종류(KINDS).
        message_id: 정하지 않으면 새로 만든다. 같은 id로 두 번 넣어 중복을 시험한다.

    Returns:
        메시지 id.

    Raises:
        RuntimeError: 큐로 가지 못했거나 RabbitMQ가 받지 않았을 때.
        TimeoutError: 10초 안에 발행 확인이 오지 않았을 때.
    """
    if kind not in KINDS:
        raise ValueError(f"kind는 {KINDS} 중 하나")
    message_id = message_id or str(uuid.uuid4())
    publish_body(json.dumps({"kind": kind}).encode(), message_id)
    return message_id


def publish_body(body: bytes, message_id: str | None) -> None:
    """본문을 검사하지 않고 그대로 넣는다. 깨진 작업을 시험할 때 쓴다.

    Args:
        body: 메시지 본문.
        message_id: 메시지 id. None이면 message_id 없이 넣는다.

    Raises:
        RuntimeError: 큐로 가지 못했거나 RabbitMQ가 받지 않았을 때.
        TimeoutError: 10초 안에 발행 확인이 오지 않았을 때.
    """
    mq = connect()
    try:
        channel = mq.channel()
        topology.declare(channel)
        confirmed = threading.Event()
        result: dict[str, Any] = {}

        def on_return(*_: Any) -> None:
            result["returned"] = True

        def on_confirm(frame: Any) -> None:
            result["ack"] = isinstance(frame.method, pika.spec.Basic.Ack)
            confirmed.set()

        channel.add_on_return_callback(on_return)
        channel.confirm_delivery(on_confirm)
        channel.basic_publish(
            topology.EXCHANGE,
            topology.ROUTING_KEY,
            body,
            pika.BasicProperties(
                message_id=message_id,
                content_type="application/json",
                delivery_mode=pika.DeliveryMode.Persistent,
            ),
            mandatory=True,
        )
        # 큐로 못 간 메시지는 return이 ack보다 먼저 온다(같은 작업 스레드에서 차례로).
        if not confirmed.wait(10):
            raise TimeoutError("발행 확인이 10초 안에 오지 않았다")
        if result.get("returned") or not result["ack"]:
            raise RuntimeError(f"발행 실패: {result}")
    finally:
        mq.close()


if __name__ == "__main__":
    print(publish(*sys.argv[1:3]))
