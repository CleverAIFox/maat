"""판정 작업 큐와 DLQ의 모양. 소비자와 발행자가 같은 선언을 쓴다.

재전달 규칙(사용자 승인, 2026-12-26). 출처는 RabbitMQ 4.4 문서
「Quorum Queues」와 「Dead Letter Exchanges」다.

- 호출 실패: 호출 감싸개가 3회까지 다시 한다(adapters/call.py).
  다 실패하면 requeue 없이 거부하고, 거부한 메시지는 바로 DLQ로 간다.
- ack 전에 소비자가 끊긴 작업: RabbitMQ가 다시 넣는다.
  끊길 때마다 delivery-count가 1 는다. 다시 넣기는 3번까지다(`x-delivery-limit`).
  넘으면 DLQ로 간다.
- 다시 넣기 전 기다림: 쿼럼 대기열의 지연 재시도(RabbitMQ 4.3+).
  기다림 = min(min·delivery-count, max)라 10초, 20초, 30초가 된다.
- DLQ로 옮기다 잃지 않게 최소 한 번 데드레터링(at-least-once)을 쓴다.
  이 방식은 overflow가 reject-publish여야 한다.
- 소비자 시간 초과: 2시간 안에 ack하지 않으면 RabbitMQ가 소비자를 취소하고 메시지를
  큐로 돌린다(`x-consumer-timeout`, 밀리초, RabbitMQ 4.3+ 쿼럼 대기열). 이때는
  acquired-count만 늘고 delivery-count는 늘지 않는다(ADR-0006).
"""

from __future__ import annotations

from typing import Any

EXCHANGE = "maat.jobs"
QUEUE = "maat.judge"
ROUTING_KEY = "judge"
DLX = "maat.jobs.dlx"
DLQ = "maat.judge.dlq"

DELIVERY_LIMIT = 3
RETRY_MIN_MS = 10_000
RETRY_MAX_MS = 30_000
CONSUMER_TIMEOUT_MS = 2 * 60 * 60 * 1000  # 2시간(사용자 승인, 2026-12-27)

QUEUE_ARGS: dict[str, Any] = {
    "x-queue-type": "quorum",
    "x-delivery-limit": DELIVERY_LIMIT,
    "x-dead-letter-exchange": DLX,
    "x-dead-letter-strategy": "at-least-once",
    "x-overflow": "reject-publish",
    "x-delayed-retry-type": "failed",
    "x-delayed-retry-min": RETRY_MIN_MS,
    "x-delayed-retry-max": RETRY_MAX_MS,
    "x-consumer-timeout": CONSUMER_TIMEOUT_MS,
}
DLQ_ARGS: dict[str, Any] = {"x-queue-type": "quorum"}


def declare(channel: Any) -> None:
    """교환기 둘과 큐 둘을 선언한다. 이미 같은 모양으로 있으면 그대로 둔다.

    Args:
        channel: pika 채널.
    """
    channel.exchange_declare(EXCHANGE, exchange_type="direct", durable=True)
    channel.exchange_declare(DLX, exchange_type="fanout", durable=True)
    channel.queue_declare(DLQ, durable=True, arguments=DLQ_ARGS)
    channel.queue_bind(DLQ, DLX)
    channel.queue_declare(QUEUE, durable=True, arguments=QUEUE_ARGS)
    channel.queue_bind(QUEUE, EXCHANGE, routing_key=ROUTING_KEY)
