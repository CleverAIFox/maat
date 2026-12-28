"""두 번째 시험 채점(maat#75 제안·결정 댓글, 2026-12-28 사용자 승인). 결과를 본 뒤 아래 상수와 규칙을 바꾸지 않는다.

    python3 -I tally.py <.bench/verdict-pilot2> <.bench/verdict-pilot1> [--table <결과표.md>] [--json <요약.json>]

- (가): 사건마다 3회, 다수결. 맞힌 회차가 2번 이상이면 맞힘(첫 시험과 같다). 끊김·읽을 수 없음은 틀린 표.
- (나)·(다): 사건마다 질문 여섯을 1회씩. 하나라도 「어긋남」이면 무효, 모두 「어긋나지 않음」이면 유효,
  어긋남 없이 끊기거나 읽을 수 없는 답이 섞이면 「판정 못 함」(틀림). 1회 결과는 예선이라 「통과」로 적지 않는다.
- 기준(40건): 27건 이상, 무효·유효 각각 60% 이상, 끊긴 회차 5% 이하. (가)는 이것으로 통과·탈락을 정하고,
  (나)·(다)는 「예선 기준 충족」으로만 적는다.
- 기준선: 같은 설정의 첫 시험 40건(저장된 결과). 4건 이상 더 맞혀야 나아졌다고 본다.
- 늘 같은 답(늘 무효, 늘 유효)과 함께 적는다. 조건마다 무효라 답한 비율을 적고 80% 초과·20% 미만이면 「한쪽으로 쏠림」.
- (나)·(다): 질문마다 「어긋남」이라 답한 비율, 유효 사건을 무효로 틀린 수를 적는다.
- 예선에서 가장 나은 조건 하나(3회로 다시 풀 후보): (나)·(다) × 두 설정 가운데 맞힌 수가 많은 것,
  같으면 유효를 무효로 틀린 수가 적은 것, 같으면 더 단순한 조건((나)가 (다)보다), 그래도 같으면 설정 순서.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompts

score1 = prompts._load("score", prompts.PILOT1 / "scripts/score.py")

PASS_TOTAL = 27
CLASS_MIN = 0.6
CUT_MAX = 0.05
BETTER = 4
SKEW_HI, SKEW_LO = 0.8, 0.2
CUT = ("시간 제한", "무한 반복")
CONFIG_NAMES = ("gemma-off", "gptoss-low")
SIMPLE = {"na": 0, "da": 1}


def rows_of(path):
    p = Path(path) / "results.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def judge(rows, config, cond, cases, gold):
    mine = [r for r in rows if r["config"] == config and r["cond"] == cond]
    by = defaultdict(list)
    for r in mine:
        by[r["case"]].append(r)
    per, complete = {}, True
    need = 3 if cond == "ga" else len(prompts.CARDS)
    for c in cases:
        i = c["id"]
        got = by.get(i, [])
        if len(got) < need:
            complete = False
        if cond == "ga":
            answers = [r["answer"] for r in sorted(got, key=lambda r: r["rep"])]
            right = sum(1 for a in answers if a == gold[i])
            top = Counter(answers).most_common(1)
            final = top[0][0] if top and top[0][1] >= 2 else "갈림"
            per[i] = {"answers": answers, "final": final, "correct": right >= 2}
        else:
            cards = {r["q"]: r["answer"] for r in got}
            answers = [cards.get(q, "없음") for q in range(1, need + 1)]
            final = prompts.combine(answers) if len(got) == need else "덜 돎"
            per[i] = {"answers": answers, "final": final, "correct": final == gold[i]}
    correct = sum(1 for v in per.values() if v["correct"])
    cls = {}
    for label in ("무효", "유효"):
        sub = [c["id"] for c in cases if gold[c["id"]] == label]
        cls[label] = (sum(1 for i in sub if per[i]["correct"]), len(sub))
    cut = sum(1 for r in mine if r["status"] in CUT)
    void_ratio = sum(1 for v in per.values() if v["final"] == "무효") / len(cases)
    j = {
        "config": config,
        "cond": cond,
        "complete": complete,
        "correct": correct,
        "n": len(cases),
        "class": cls,
        "cut": cut,
        "runs": len(mine),
        "status": dict(Counter(r["status"] for r in mine)),
        "void_ratio": round(void_ratio, 3),
        "skew": void_ratio > SKEW_HI or void_ratio < SKEW_LO,
        "valid_as_void": sum(
            1 for c in cases if gold[c["id"]] == "유효" and per[c["id"]]["final"] == "무효"
        ),
        "per": per,
    }
    if cond != "ga":
        j["card_violation_ratio"] = {
            prompts.CARDS[q - 1][0]: round(
                sum(1 for v in per.values() if v["answers"][q - 1] == "어긋남") / len(cases), 3
            )
            for q in range(1, len(prompts.CARDS) + 1)
        }
    j["meets"] = (
        correct >= PASS_TOTAL
        and all(n and k / n >= CLASS_MIN for k, n in cls.values())
        and bool(j["runs"])
        and cut / j["runs"] <= CUT_MAX
    )
    if not complete:
        j["result"] = "진행 중"
    elif cond == "ga":
        j["result"] = "통과" if j["meets"] else "탈락"
    else:
        j["result"] = "예선 기준 충족(1회, 통과 아님)" if j["meets"] else "예선 기준 미충족(1회)"
    return j


def constant(label, cases, gold):
    right = sum(1 for c in cases if gold[c["id"]] == label)
    return {
        "correct": right,
        "n": len(cases),
        "class": {
            x: (right if x == label else 0, sum(1 for c in cases if gold[c["id"]] == x))
            for x in ("무효", "유효")
        },
        "void_ratio": 1.0 if label == "무효" else 0.0,
    }


def summarize(bench2, bench1):
    cases, gold = prompts.cases(), prompts.gold()
    rows = rows_of(bench2)
    base_rows = [r for r in rows_of(bench1)]
    out = {"조건": {}, "기준선": {}, "늘_같은_답": {}}
    for config in CONFIG_NAMES:
        b = score1.judge(config, cases, gold, base_rows, (1, 2))
        out["기준선"][config] = {"correct": b["correct"], "n": b["n"], "class": b["class"], "per": b["per"]}
        for cond in prompts.CONDITIONS:
            j = judge(rows, config, cond, cases, gold)
            j["vs_baseline"] = j["correct"] - b["correct"]
            j["better"] = j["vs_baseline"] >= BETTER
            out["조건"][f"{config}/{cond}"] = j
    for label in ("무효", "유효"):
        out["늘_같은_답"][label] = constant(label, cases, gold)
    prelim = [
        v
        for v in out["조건"].values()
        if v["cond"] in ("na", "da") and v["complete"]
    ]
    if len(prelim) == 2 * len(CONFIG_NAMES):
        best = min(
            prelim,
            key=lambda v: (
                -v["correct"],
                v["valid_as_void"],
                SIMPLE[v["cond"]],
                CONFIG_NAMES.index(v["config"]),
            ),
        )
        out["예선_후보"] = f"{best['config']}/{best['cond']}"
    return cases, gold, out


def short(a):
    return {
        "무효": "무",
        "유효": "유",
        "어긋남": "X",
        "어긋나지 않음": "o",
        "시간 제한": "시간",
        "무한 반복": "반복",
        "읽을 수 없음": "?",
        "판정 못 함": "못함",
    }.get(a, a)


def write_table(path, cases, gold, out):
    cols = [f"{c}/{k}" for c in CONFIG_NAMES for k in prompts.CONDITIONS]
    head = "| 일련번호 | 정답 | " + " | ".join(
        [f"기준선 {c}" for c in CONFIG_NAMES] + cols
    ) + " |"
    lines = [
        "질문 여섯의 답은 X(어긋남)·o(어긋나지 않음) 순서로 소관사무, 법령 우위, 법률 유보, 견제와 균형, 법의 일반원칙, 절차다.",
        "",
        head,
        "|" + " --- |" * (2 + len(CONFIG_NAMES) + len(cols)),
    ]
    for c in cases:
        i = c["id"]
        cells = []
        for config in CONFIG_NAMES:
            p = out["기준선"][config]["per"][i]
            cells.append(("O " if p["correct"] else "X ") + "·".join(short(a) for a in p["answers"]))
        for k in cols:
            p = out["조건"][k]["per"][i]
            mark = "O" if p["correct"] else "X"
            if k.endswith("/ga"):
                cells.append(f"{mark} " + "·".join(short(a) for a in p["answers"]))
            else:
                cells.append(f"{mark} {short(p['final'])} " + "".join(short(a) for a in p["answers"]))
        lines.append(f"| {i} | {gold[i]} | " + " | ".join(cells) + " |")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(bench2, bench1, *rest):
    cases, gold, out = summarize(Path(bench2), Path(bench1))
    for config, b in out["기준선"].items():
        print(f"기준선 {config}: {b['correct']}/{b['n']} {b['class']}")
    for label, v in out["늘_같은_답"].items():
        print(f"늘 {label}: {v['correct']}/{v['n']} {v['class']}")
    for k, v in out["조건"].items():
        extra = f" 질문별 어긋남 {v['card_violation_ratio']}" if "card_violation_ratio" in v else ""
        print(
            f"{k}: {v['result']} {v['correct']}/{v['n']} {v['class']} 끊김 {v['cut']}/{v['runs']} "
            f"기준선보다 {v['vs_baseline']:+d}{' (나아짐)' if v['better'] else ''} "
            f"무효 비율 {v['void_ratio']}{' 한쪽으로 쏠림' if v['skew'] else ''} "
            f"유효→무효 {v['valid_as_void']}{extra}"
        )
    if "예선_후보" in out:
        print(f"3회로 다시 풀 후보: {out['예선_후보']}")
    if "--table" in rest:
        write_table(rest[rest.index("--table") + 1], cases, gold, out)
    if "--json" in rest:
        slim = {
            k: (
                {kk: {x: y for x, y in vv.items() if x != "per"} for kk, vv in v.items()}
                if isinstance(v, dict)
                else v
            )
            for k, v in out.items()
        }
        Path(rest[rest.index("--json") + 1]).write_text(
            json.dumps(slim, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    return out


if __name__ == "__main__":
    main(*sys.argv[1:])
