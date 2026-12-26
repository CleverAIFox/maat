import pytest

from maat.adapters.call import TransientError, backoff, call


def flaky(fails: int):
    state = {"n": 0}

    def fn() -> str:
        state["n"] += 1
        if state["n"] <= fails:
            raise TransientError("일시")
        return "ok"

    return fn, state


def test_succeeds_after_two_failures() -> None:
    fn, state = flaky(2)
    sleeps: list[float] = []
    assert call(fn, sleep=sleeps.append) == "ok"
    assert state["n"] == 3
    assert len(sleeps) == 2


def test_gives_up_after_three_attempts() -> None:
    fn, state = flaky(99)
    sleeps: list[float] = []
    with pytest.raises(TransientError):
        call(fn, sleep=sleeps.append)
    assert state["n"] == 3
    assert len(sleeps) == 2


def test_other_errors_are_not_retried() -> None:
    calls = []

    def fn() -> None:
        calls.append(1)
        raise ValueError("영구")

    with pytest.raises(ValueError):
        call(fn, sleep=lambda _: None)
    assert len(calls) == 1


def test_full_jitter_upper_bound_is_capped() -> None:
    top = lambda lo, hi: hi  # noqa: E731
    assert backoff(0, base=1.0, cap=30.0, rand=top) == 1.0
    assert backoff(3, base=1.0, cap=30.0, rand=top) == 8.0
    assert backoff(10, base=1.0, cap=30.0, rand=top) == 30.0
    assert backoff(10, base=1.0, cap=30.0, rand=lambda lo, hi: lo) == 0.0
