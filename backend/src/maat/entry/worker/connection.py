"""RabbitMQ 연결. 계정은 `just secret run`이 넘긴 환경 변수에서 읽는다.

pika.Connection을 쓴다. 네트워크 입출력은 배경 스레드가 맡고, 받은 메시지의 처리는
채널마다 따로 있는 작업 스레드가 맡는다. 그래서 처리가 길어도 하트비트가 끊기지 않는다.
"""

from __future__ import annotations

import os
from collections.abc import Callable

import pika


def connect(on_close: Callable[..., None] | None = None) -> pika.Connection:
    """로컬 맥의 RabbitMQ에 붙는다.

    Args:
        on_close: 연결이 닫히면 배경 스레드에서 부를 함수. 인자는 (연결, 이유).

    Returns:
        열린 연결.

    Raises:
        KeyError: MAAT_RABBITMQ_USER나 MAAT_RABBITMQ_PASSWORD가 없을 때.
    """
    params = pika.ConnectionParameters(
        host=os.environ.get("MAAT_RABBITMQ_HOST", "127.0.0.1"),
        port=int(os.environ.get("MAAT_RABBITMQ_PORT", "5672")),
        credentials=pika.PlainCredentials(
            os.environ["MAAT_RABBITMQ_USER"], os.environ["MAAT_RABBITMQ_PASSWORD"]
        ),
        heartbeat=int(os.environ.get("MAAT_RABBITMQ_HEARTBEAT", "60")),
    )
    return pika.Connection(params, on_close_callback=on_close)
