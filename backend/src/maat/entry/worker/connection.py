"""RabbitMQ 연결. 계정은 `just secret run`이 넘긴 환경 변수에서 읽는다."""

from __future__ import annotations

import os

import pika


def connect() -> pika.BlockingConnection:
    """로컬 맥의 RabbitMQ에 붙는다.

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
    )
    return pika.BlockingConnection(params)
