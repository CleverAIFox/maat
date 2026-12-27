"""작업 본문 검사(#70). 다시 해도 안 되는 작업을 골라내는지 본다."""

from __future__ import annotations

import pytest

from maat.entry.worker.consumer import BadJob, parse


def test_valid_job_is_returned() -> None:
    assert parse(b'{"kind": "ok"}', "m1") == {"kind": "ok"}


@pytest.mark.parametrize(
    ("body", "message_id"),
    [
        (b'{"kind": "ok"}', None),
        (b'{"kind": "ok"}', ""),
        (b"{not json", "m1"),
        (b"\xff\xfe", "m1"),
        (b"[1, 2]", "m1"),
        (b'{"what": "ok"}', "m1"),
        (b'{"kind": "nope"}', "m1"),
    ],
)
def test_broken_job_is_bad(body: bytes, message_id: str | None) -> None:
    with pytest.raises(BadJob):
        parse(body, message_id)
