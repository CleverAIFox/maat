"""채점과 통과 판정(maat#75 확정 댓글, 2026-12-27 사용자 승인). 결과를 본 뒤 아래 상수를 바꾸지 않는다.

    python3 -I score.py <eval/verdict-pilot1> <.bench/verdict-pilot1> [--table <결과표.md>]

- 사건마다 설정마다 3번 돌려 다수결로 답을 정한다. 시간 제한·무한 반복·읽을 수 없음은 틀린 표로 센다.
  그래서 맞힌 회차가 2번 이상일 때만 그 사건을 맞힌 것으로 센다.
- 1차 20건에서 16건 이상이면 통과, 13~15건이면 2차 20건을 더 풀어 40건 가운데 27건 이상이면 통과, 12건 이하는 탈락.
- 통과하려면 무효와 유효에서 저마다 60% 이상 맞혀야 한다(푼 사건 기준).
- 무한 반복이나 시간 제한으로 끊긴 회차가 전체 회차의 5%를 넘으면 통과가 아니다.
- 생각 켬은 끔보다 4건 이상 더 맞히거나, 끔이 탈락하고 켬만 통과했을 때 쓴다. 아니면 끔을 쓴다.
- 외웠는지 확인(사건번호·선고일만 주고 결론을 물음)에서 맞힌 사건은 표시하고, 그 사건을 뺀 점수를 따로 적는다.
  이 점수는 통과 여부를 바꾸지 않는다.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

PASS_R1 = 16
SECOND_LO, SECOND_HI = 13, 15
PASS_TOTAL = 27
CLASS_MIN = 0.6
CUT_MAX = 0.05
THINK_MARGIN = 4
REPS = 3
CUT = ("시간 제한", "무한 반복")

# 설정: (이름, 모델, think 값, 시간 제한 초, 샘플링). 생각 끔·켬 짝은 PAIRS.
CONFIGS = [
    (
        "gemma-off",
        "gemma4:12b",
        False,
        600,
        {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
    ),
    (
        "gemma-on",
        "gemma4:12b",
        True,
        1200,
        {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
    ),
    ("gptoss-low", "gpt-oss:20b", "low", 1200, {"temperature": 1.0, "top_p": 1.0}),
    (
        "gptoss-medium",
        "gpt-oss:20b",
        "medium",
        1200,
        {"temperature": 1.0, "top_p": 1.0},
    ),
]
PAIRS = {
    "gemma4:12b": ("gemma-off", "gemma-on"),
    "gpt-oss:20b": ("gptoss-low", "gptoss-medium"),
}


def load(data: Path, bench: Path):
    cases = json.loads(Path(data / "cases.json").read_text(encoding="utf-8"))
    gold = json.loads(Path(data / "gold.json").read_text(encoding="utf-8"))
    rows = []
    p = bench / "results.jsonl"
    if p.exists():
        rows = [
            json.loads(x)
            for x in Path(p).read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
    return cases, gold, rows


def by_case(rows, config, kind):
    out = defaultdict(list)
    for r in rows:
        if r["config"] == config and r["kind"] == kind:
            out[r["case"]].append(r)
    return out


def judge(config, cases, gold, rows, rounds):
    """rounds 안의 사건으로 설정 하나를 채점한다. 아직 덜 돈 사건이 있으면 complete=False."""
    ids = [c["id"] for c in cases if c["회차"] in rounds]
    main = by_case(rows, config, "main")
    mem = by_case(rows, config, "memory")
    per, complete = {}, True
    for i in ids:
        runs = sorted(main.get(i, []), key=lambda r: r["rep"])[:REPS]
        if len(runs) < REPS:
            complete = False
        answers = [r["answer"] for r in runs]
        right = sum(1 for a in answers if a == gold[i])
        m = mem.get(i, [])
        per[i] = {
            "answers": answers,
            "right_runs": right,
            "correct": right >= 2,
            "split": len(set(answers)) > 1,
            "memory": m[0]["answer"] if m else None,
            "memorized": bool(m) and m[0]["answer"] == gold[i],
        }
    n = len(ids)
    correct = sum(1 for v in per.values() if v["correct"])
    cls = {}
    for label in ("무효", "유효"):
        sub = [i for i in ids if gold[i] == label]
        cls[label] = (sum(1 for i in sub if per[i]["correct"]), len(sub))
    allruns = [r for i in ids for r in main.get(i, [])[:REPS]]
    cut = sum(1 for r in allruns if r["status"] in CUT)
    stat = Counter(r["status"] for r in allruns)
    clean = [i for i in ids if not per[i]["memorized"]]
    return {
        "config": config,
        "rounds": list(rounds),
        "n": n,
        "complete": complete,
        "correct": correct,
        "class": cls,
        "cut": cut,
        "runs": len(allruns),
        "status": dict(stat),
        "split": sum(1 for v in per.values() if v["split"]),
        "memorized": sum(1 for v in per.values() if v["memorized"]),
        "correct_without_memorized": (
            sum(1 for i in clean if per[i]["correct"]),
            len(clean),
        ),
        "per": per,
    }


def class_ok(j):
    return all(n and c / n >= CLASS_MIN for c, n in j["class"].values())


def cut_ok(j):
    return j["runs"] and j["cut"] / j["runs"] <= CUT_MAX


def needs_second(j1):
    """1차 결과로 2차를 열지 정한다. 1차 맞힌 수가 13~15건일 때만."""
    return j1["complete"] and SECOND_LO <= j1["correct"] <= SECOND_HI


def verdict(cases, gold, rows, config):
    j1 = judge(config, cases, gold, rows, (1,))
    if not j1["complete"]:
        return {"result": "진행 중", "r1": j1}
    if j1["correct"] >= PASS_R1:
        ok = class_ok(j1) and cut_ok(j1)
        return {
            "result": "통과" if ok else "탈락",
            "why": "1차 16건 이상" + ("" if ok else why_not(j1)),
            "r1": j1,
        }
    if j1["correct"] <= SECOND_LO - 1:
        return {"result": "탈락", "why": "1차 12건 이하", "r1": j1}
    j12 = judge(config, cases, gold, rows, (1, 2))
    if not j12["complete"]:
        return {"result": "진행 중(2차)", "r1": j1, "r12": j12}
    ok = j12["correct"] >= PASS_TOTAL and class_ok(j12) and cut_ok(j12)
    why = (
        "40건 가운데 27건 이상"
        if j12["correct"] >= PASS_TOTAL
        else "40건 가운데 26건 이하"
    )
    return {
        "result": "통과" if ok else "탈락",
        "why": why + ("" if ok or j12["correct"] < PASS_TOTAL else why_not(j12)),
        "r1": j1,
        "r12": j12,
    }


def why_not(j):
    out = []
    if not class_ok(j):
        out.append("무효·유효 가운데 60% 미만인 쪽이 있음")
    if not cut_ok(j):
        out.append(f"끊긴 회차 {j['cut']}/{j['runs']}가 5% 초과")
    return ", 그러나 " + ", ".join(out)


def pick_think(v_off, v_on, off_name, on_name):
    """생각 켬은 끔보다 4건 이상 더 맞히거나, 끔이 탈락하고 켬만 통과했을 때 쓴다."""

    def score(v):
        j = v.get("r12") or v["r1"]
        return j["correct"], j["n"]

    (c_off, n_off), (c_on, n_on) = score(v_off), score(v_on)
    if v_off["result"] == "탈락" and v_on["result"] == "통과":
        return on_name, "끔이 탈락하고 켬만 통과"
    if n_off == n_on and c_on - c_off >= THINK_MARGIN:
        return on_name, f"켬이 {c_on - c_off}건 더 맞힘"
    if n_off != n_on:
        # 한쪽만 2차를 풀었으면 1차 20건끼리 견준다.
        c_off, c_on = v_off["r1"]["correct"], v_on["r1"]["correct"]
        if c_on - c_off >= THINK_MARGIN:
            return on_name, f"1차끼리 켬이 {c_on - c_off}건 더 맞힘"
    return off_name, "켬이 4건 이상 더 맞히지 않음"


def main(data, bench, *rest):
    data, bench = Path(data), Path(bench)
    cases, gold, rows = load(data, bench)
    out = {}
    for name, *_ in CONFIGS:
        out[name] = verdict(cases, gold, rows, name)
    for model, (off, on) in PAIRS.items():
        if all(out[x]["result"] in ("통과", "탈락") for x in (off, on)):
            out[model] = dict(
                zip(("고른 설정", "까닭"), pick_think(out[off], out[on], off, on))
            )
    for k, v in out.items():
        if "result" in v:
            j = v.get("r12") or v["r1"]
            print(
                k,
                v["result"],
                v.get("why", ""),
                f"{j['correct']}/{j['n']}",
                j["class"],
                f"끊김 {j['cut']}/{j['runs']}",
                f"갈림 {j['split']}",
                f"외움 {j['memorized']}",
                f"외운 것 뺀 점수 {j['correct_without_memorized']}",
            )
        else:
            print(k, v)
    if "--table" in rest:
        write_table(Path(rest[rest.index("--table") + 1]), cases, gold, out)
    return out


def write_table(path, cases, gold, out):
    names = [c[0] for c in CONFIGS]
    head = (
        "| 회차 | 짝 | 일련번호 | 사건번호 | 선고일 | 정답 | "
        + " | ".join(names)
        + " |"
    )
    lines = [head, "|" + " --- |" * (6 + len(names))]
    for c in cases:
        cells = []
        for n in names:
            v = out[n]
            j = v.get("r12") or v["r1"]
            p = j["per"].get(c["id"])
            if p is None or not p["answers"]:
                cells.append("열지 않음" if c["회차"] == 2 else "-")
                continue
            mark = "O" if p["correct"] else "X"
            ans = "·".join(short(a) for a in p["answers"])
            mem = " (외움)" if p["memorized"] else ""
            cells.append(f"{mark} {ans}{mem}")
        lines.append(
            f"| {c['회차']} | {c['짝']} | {c['id']} | {c['사건번호']} | {c['선고일']} | {gold[c['id']]} | "
            + " | ".join(cells)
            + " |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def short(a):
    return {
        "무효": "무",
        "유효": "유",
        "시간 제한": "시간",
        "무한 반복": "반복",
        "읽을 수 없음": "?",
    }.get(a, a)


if __name__ == "__main__":
    main(*sys.argv[1:])
