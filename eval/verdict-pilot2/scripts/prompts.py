"""두 번째 시험의 입력을 만든다(maat#75 결정 댓글, 2026-12-28 사용자 승인).

    python3 -I prompts.py <일련번호> <조건> [<질문 번호>]   # 입력 하나를 화면에 낸다

입력은 첫 시험의 입력(eval/verdict-pilot1/inputs/<id>.txt)에서 「## 질문」 앞까지를 그대로 쓴다.
- ga(판단 기준): 첫 시험 입력 + 「## 앞서 선고된 다른 판결의 판단 기준」 + 첫 시험과 같은 질문.
- na(쟁점별 질문): 첫 시험 입력 + 검사 카드 하나의 질문. 카드 여섯을 따로 묻는다.
- da(둘 다): ga의 입력 + na의 질문.
판단 기준 글에도 첫 시험과 같은 규칙으로 지방자치단체 이름을 가린다(pilot1 check_leak.mask).
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PILOT2 = HERE.parent
PILOT1 = PILOT2.parent / "verdict-pilot1"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


leak1 = _load("pilot1_check_leak", PILOT1 / "scripts/check_leak.py")

CONDITIONS = ("ga", "na", "da")
CONDITION_NAMES = {"ga": "(가) 판단 기준", "na": "(나) 쟁점별 질문", "da": "(다) 둘 다"}
CRITERIA_HEAD = (
    "## 앞서 선고된 다른 판결의 판단 기준\n"
    "아래는 이 조례안보다 먼저 선고된 다른 대법원 판결의 판결요지 가운데 일반 법리다. "
    "이 조례안을 다룬 판결이 아니다."
)
CARD_FORMAT = (
    "첫 줄에 「어긋남」 또는 「어긋나지 않음」 가운데 하나만 쓰고, 다음 줄부터 이유를 적는다."
)
# 검사 카드 여섯(ADR-0009). 순서와 문구는 maat#75 제안 댓글 그대로다.
CARDS = [
    ("소관사무", "이 조례안은 국가사무(기관위임사무)를 법령의 위임 없이 정했는가."),
    ("법령 우위", "이 조례안은 상위법령의 규정과 모순되거나 그 범위를 넘는가."),
    ("법률 유보", "이 조례안은 주민의 권리를 제한하거나 의무를 지우는데 법률의 위임이 없는가."),
    (
        "견제와 균형",
        "이 조례안은 지방의회가 법령에 없는 방식으로 집행기관의 권한(인사, 조직, 집행)을 침해하는가.",
    ),
    ("법의 일반원칙", "이 조례안은 평등, 비례, 신뢰보호 같은 원칙에 어긋나는가."),
    ("절차", "이 조례안은 상위법령이 정한 절차(승인, 협의 등)를 어겼는가."),
]


def cases():
    return json.loads((PILOT1 / "cases.json").read_text(encoding="utf-8"))


def gold():
    return json.loads((PILOT1 / "gold.json").read_text(encoding="utf-8"))


def criteria():
    return json.loads((PILOT2 / "criteria.json").read_text(encoding="utf-8"))


def base(cid):
    """첫 시험 입력에서 질문을 뗀 앞부분과, 첫 시험의 질문 문단."""
    text = (PILOT1 / "inputs" / f"{cid}.txt").read_text(encoding="utf-8")
    head, q = text.split("## 질문\n", 1)
    return head.rstrip() + "\n", q.strip()


def criteria_block(cid, case, crit=None):
    entry = (crit or criteria())["사건"][cid]
    parts = [CRITERIA_HEAD]
    for n, src in enumerate(entry["판단_기준"], 1):
        parts.append(f"### 판례 {n}\n" + "\n".join(src["항목"]))
    return leak1.mask("\n\n".join(parts), case) + "\n"


def build(cid, cond, q=None, crit=None, meta=None):
    """조건 cond(ga·na·da)의 입력 하나. na·da는 질문 번호 q(1~6)가 있어야 한다."""
    case = meta or next(c for c in cases() if c["id"] == cid)
    head, question = base(cid)
    blocks = [head]
    if cond in ("ga", "da"):
        blocks.append(criteria_block(cid, case, crit))
    if cond == "ga":
        blocks.append("## 질문\n" + question + "\n")
    else:
        if q is None or not 1 <= q <= len(CARDS):
            raise ValueError("na·da는 질문 번호 1~6이 있어야 한다")
        blocks.append("## 질문\n" + CARDS[q - 1][1] + "\n" + CARD_FORMAT + "\n")
    return "\n".join(blocks)


def parse_card(text):
    """첫 줄(빈 줄·꾸밈 빼고)에서 어긋남·어긋나지 않음을 읽는다. 아니면 「읽을 수 없음」."""
    for line in text.splitlines():
        s = re.sub(r"[*#>`「」『』\"'“”‘’:：\-\s.。]", "", line)
        s = re.sub(r"^(답|결론|판단|정답)", "", s)
        if not s:
            continue
        if s.startswith("어긋나지않음"):
            return "어긋나지 않음"
        if s.startswith("어긋남"):
            return "어긋남"
        return "읽을 수 없음"
    return "읽을 수 없음"


def combine(answers):
    """질문 여섯의 답을 묶는다. 하나라도 어긋남이면 무효, 모두 어긋나지 않음이면 유효.
    어긋남이 없는데 끊기거나 읽을 수 없는 답이 섞이면 결론을 낼 수 없어 「판정 못 함」(틀린 것으로 센다)."""
    if any(a == "어긋남" for a in answers):
        return "무효"
    if len(answers) == len(CARDS) and all(a == "어긋나지 않음" for a in answers):
        return "유효"
    return "판정 못 함"


if __name__ == "__main__":
    cid, cond = sys.argv[1], sys.argv[2]
    q = int(sys.argv[3]) if len(sys.argv) > 3 else None
    sys.stdout.write(build(cid, cond, q))
