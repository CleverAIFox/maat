"""가짜 작업을 하나 넣는 시험용 발행자(#55). 발행 확인(publisher confirm)을 받는다.

just secret run uv run --directory backend python -m maat.entry.worker.publish ok
"""

from __future__ import annotations

import json
import sys
import uuid

import pika

from maat.entry.worker import topology
from maat.entry.worker.connection import connect

KINDS = ("ok", "fail", "hang", "hang_after_save")


def publish(kind: str, message_id: str | None = None) -> str:
    """가짜 작업을 넣고, RabbitMQ가 받았다고 확인하면 메시지 id를 돌려준다.

    Args:
        kind: 가짜 작업 종류(KINDS).
        message_id: 정하지 않으면 새로 만든다. 같은 id로 두 번 넣어 중복을 시험한다.

    Returns:
        메시지 id.

    Raises:
        pika.exceptions.UnroutableError: 큐로 가지 못했을 때.
        pika.exceptions.NackError: RabbitMQ가 받지 않았을 때.
    """
    if kind not in KINDS:
        raise ValueError(f"kind는 {KINDS} 중 하나")
    message_id = message_id or str(uuid.uuid4())
    mq = connect()
    try:
        channel = mq.channel()
        topology.declare(channel)
        channel.confirm_delivery()
        channel.basic_publish(
            topology.EXCHANGE,
            topology.ROUTING_KEY,
            json.dumps({"kind": kind}).encode(),
            pika.BasicProperties(
                message_id=message_id,
                content_type="application/json",
                delivery_mode=pika.DeliveryMode.Persistent,
            ),
            mandatory=True,
        )
    finally:
        mq.close()
    return message_id


if __name__ == "__main__":
    print(publish(*sys.argv[1:3]))
