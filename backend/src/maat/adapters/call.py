"""바깥 호출을 감싸는 곳. 재시도는 여기서만 한다(ADR-0006, ADR-0013 결정 3).

일시 오류는 상한 있는 지수 백오프 + Full Jitter로 최대 3회까지 시도한다.
다 실패하면 마지막 오류를 그대로 올린다. 받은 쪽(큐 소비자)은 requeue 없이 거부해
작업을 DLQ로 보낸다.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable

from maat.core.bronze import Unavailable

ATTEMPTS = 3
BASE_SECONDS = 1.0
CAP_SECONDS = 30.0


class TransientError(Unavailable):
    """다시 해 볼 만한 일시 오류(시간 초과, 연결 끊김, 429 등)."""


def backoff(
    attempt: int, *, base: float, cap: float, rand: Callable[[float, float], float]
) -> float:
    """attempt번째 실패 뒤 기다릴 초를 고른다.

    Full Jitter: 0과 min(cap, base·2^attempt) 사이에서 고른다.

    Args:
        attempt: 0부터 센 실패 번호.
        base: 첫 기다림의 상한(초).
        cap: 기다림의 상한(초).
        rand: 구간에서 하나를 고르는 함수(시험에서 바꾼다).

    Returns:
        기다릴 초.
    """
    return rand(0.0, min(cap, base * 2**attempt))


def call[T](
    fn: Callable[[], T],
    *,
    attempts: int = ATTEMPTS,
    base: float = BASE_SECONDS,
    cap: float = CAP_SECONDS,
    sleep: Callable[[float], object] = time.sleep,
    rand: Callable[[float, float], float] = random.uniform,
) -> T:
    """fn을 부르고, 일시 오류면 기다렸다가 다시 부른다.

    Args:
        fn: 부를 함수.
        attempts: 처음 것을 포함한 최대 시도 횟수.
        base: 백오프의 첫 상한(초).
        cap: 백오프의 상한(초).
        sleep: 기다리는 함수. 큐 소비자는 연결을 살려 두는 sleep을 넘긴다.
        rand: Full Jitter에 쓰는 난수 함수.

    Returns:
        fn의 반환값.

    Raises:
        TransientError: attempts번 모두 일시 오류일 때. 마지막 오류를 올린다.
    """
    for attempt in range(attempts):
        try:
            return fn()
        except TransientError:
            if attempt == attempts - 1:
                raise
            sleep(backoff(attempt, base=base, cap=cap, rand=rand))
    raise AssertionError("도달하지 않는다")
