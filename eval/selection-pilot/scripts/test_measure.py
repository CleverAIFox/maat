"""measure.py의 조례 이름 찾기(ORD_NAME) 시험.

    uv run --directory backend pytest "$PWD/eval/selection-pilot/scripts/test_measure.py"
"""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

_spec = importlib.util.spec_from_file_location("measure", Path(__file__).with_name("measure.py"))
assert _spec and _spec.loader
measure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(measure)


def test_long_input_finishes_quickly():
    """지자체 끝말(시)이 40자 이어지고 닫는 따옴표가 없어도 1초 안에 끝난다(앞 정규식은 10초 넘게 걸렸다)."""
    text = "「" + "시" * 40
    t = time.perf_counter()
    assert measure.ORD_NAME.search(text) is None
    assert time.perf_counter() - t < 1.0


def test_finds_ordinance_names():
    """지자체 이름이 하나나 여럿이고, 띄어 쓰거나 붙여 쓴 조례 이름을 찾는다."""
    text = "「서울특별시 중구 주차장 설치 조례 일부개정조례안」과 '수원시도시계획 조례안', 「제주특별자치도 조례」"
    names = [m.group("n") for m in measure.ORD_NAME.finditer(text)]
    assert names == ["서울특별시 중구 주차장 설치 조례 일부개정조례안", "수원시도시계획 조례안", "제주특별자치도 조례"]


def test_needs_region_and_closing_quote():
    """지자체 이름으로 시작하지 않거나 닫는 따옴표가 없으면 찾지 않는다."""
    assert measure.ORD_NAME.search("「주차장 설치 조례」") is None
    assert measure.ORD_NAME.search("「서울특별시 주차장 설치 조례") is None
