"""세 번째 시험 채점(maat#75 사전 등록 2026-12-29). 본 시험 240회가 다 차기 전에는 점수를 내지 않는다.

    python3 -I tally.py <eval/verdict-pilot3> <bench> [--pilot1 <.bench/verdict-pilot1>] [--table <결과표.md>] [--json <요약.json>]

- 사건마다 3회 다수결(맞힌 회차가 2번 이상이면 맞힘). 읽을 수 없는 답과 출력 상한은 틀림.
- 주된 검정: 짝지은 맥니마 정확 검정, 한쪽(120b가 더 맞힘), 유의수준 0.05.
- 함께 적기만 하는 것: 정답률 차와 95% 구간(사건 단위 부트스트랩), 무효·유효별 점수, 쏠림, 회차가 갈린 사건 수,
  다시 부른 횟수(429·연결), system_fingerprint 바뀜, 외움 확인(조례를 맞힌 사건을 뺀 점수).
- 합격: 27건 이상, 무효·유효 각각 60% 이상, 끊긴 회차(출력 상한) 5% 이하.
"""

from __future__ import annotations

import json
import math
import random
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run  # noqa: E402

PASS_TOTAL = 27
CLASS_MIN = 0.6
CUT_MAX = 0.05
ALPHA = 0.05
SKEW_HI, SKEW_LO = 0.8, 0.2
BOOT = 10000
BOOT_SEED = 20261229
KEYS = [m for m, _ in run.MODELS]


class NotReady(Exception):
    pass


def rows_of(bench):
    p = Path(bench) / "results.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def mcnemar_one_sided(b, c):
    """b: 120b만 맞힘, c: 20b만 맞힘. H1: 120b가 더 맞힘. P(X >= b | n=b+c, 1/2)."""
    n = b + c
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(b, n + 1)) / 2**n


def bootstrap_diff(right_a, right_b, ids):
    """정답률 차(b - a)의 95% 구간. 사건을 다시 뽑는다."""
    rnd = random.Random(BOOT_SEED)
    diffs = []
    for _ in range(BOOT):
        s = [rnd.choice(ids) for _ in ids]
        diffs.append((sum(right_b[i] for i in s) - sum(right_a[i] for i in s)) / len(s))
    diffs.sort()
    return diffs[int(0.025 * BOOT)], diffs[int(0.975 * BOOT) - 1]


def core_title(text):
    """입력의 조례안 이름에서 가린 지역·꾸밈말을 뺀 핵심. 이름이 없으면 빈 문자열."""
    lines = text.splitlines()
    t = lines[lines.index("## 조례안") + 1] if "## 조례안" in lines else ""
    q = re.findall(r"[「‘'](.+?)[」’']", t)
    t = q[0] if q else t.split("조례")[0]
    t = re.sub(r"○+\s*(특별자치시|특별자치도|특별시|광역시|도의회|도|시의회|시|군의회|군|구의회|구)?", "", t)
    t = t.split("조례")[0] if "조례" in t else t
    for w in ("에관한", "에 관한", "의회가", "중"):
        t = t.removesuffix(w)
    t = re.sub(r"[\s「」()·ㆍ,'‘’]", "", t)
    return t.removesuffix("에관한")


def common_len(a, b):
    best = 0
    for i in range(len(a)):
        for j in range(i + best + 1, len(a) + 1):
            if a[i:j] in b:
                best = j - i
            else:
                break
    return best


def summarize(data, bench, pilot1=None):
    cases = json.loads((Path(data).parent / "verdict-pilot1" / "cases.json").read_text(encoding="utf-8"))
    gold = json.loads((Path(data).parent / "verdict-pilot1" / "gold.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in cases]
    rows = rows_of(bench)
    main = [r for r in rows if r["kind"] == "main"]
    keys = {(r["model_key"], r["case"], r["rep"]) for r in main}
    need = {(m, i, rep) for m in KEYS for i in ids for rep in range(1, run.REPS + 1)}
    if len(main) != len(keys):
        raise NotReady(f"겹친 회차가 있다: 줄 {len(main)}, 회차 {len(keys)}")
    if keys != need:
        raise NotReady(f"본 시험 {len(keys & need)}/{len(need)}회. 240회가 다 차기 전에는 점수를 내지 않는다.")
    out = {"모델": {}, "회차": len(main)}
    per = {}
    for m in KEYS:
        mine = [r for r in main if r["model_key"] == m]
        by = {i: [r for r in sorted(mine, key=lambda r: r["rep"]) if r["case"] == i] for i in ids}
        p = {}
        for i in ids:
            answers = [r["answer"] for r in by[i]]
            right = sum(1 for a in answers if a == gold[i])
            top = Counter(answers).most_common(1)[0]
            final = top[0] if top[1] >= 2 else "갈림"
            p[i] = {"answers": answers, "final": final, "correct": right >= 2, "split": len(set(answers)) > 1}
        per[m] = p
        cls = {lab: (sum(1 for i in ids if gold[i] == lab and p[i]["correct"]), sum(1 for i in ids if gold[i] == lab)) for lab in ("무효", "유효")}
        correct = sum(1 for i in ids if p[i]["correct"])
        cut = sum(1 for r in mine if r["status"] == "출력 상한")
        void = sum(1 for i in ids if p[i]["final"] == "무효") / len(ids)
        out["모델"][m] = {
            "model": sorted({r["model"] for r in mine}),
            "correct": correct,
            "n": len(ids),
            "class": cls,
            "pass": correct >= PASS_TOTAL and all(k / n >= CLASS_MIN for k, n in cls.values()) and cut / len(mine) <= CUT_MAX,
            "cut": cut,
            "unreadable": sum(1 for r in mine if r["status"] == "읽을 수 없음"),
            "runs": len(mine),
            "void_ratio": round(void, 3),
            "skew": void > SKEW_HI or void < SKEW_LO,
            "split_cases": sum(1 for i in ids if p[i]["split"]),
            "retries_429": sum(r["retries"]["429"] for r in mine),
            "retries_conn": sum(r["retries"]["연결"] for r in mine),
            "fingerprints": fingerprints(mine),
            "prompt_tokens_max": max(r["prompt_tokens"] or 0 for r in mine),
            "completion_tokens_max": max(r["completion_tokens"] or 0 for r in mine),
        }
    a, b = (per[k] for k in KEYS)
    only_b = sum(1 for i in ids if b[i]["correct"] and not a[i]["correct"])
    only_a = sum(1 for i in ids if a[i]["correct"] and not b[i]["correct"])
    pval = mcnemar_one_sided(only_b, only_a)
    ra = {i: a[i]["correct"] for i in ids}
    rb = {i: b[i]["correct"] for i in ids}
    lo, hi = bootstrap_diff(ra, rb, ids)
    out["검정"] = {
        "120b만_맞힘": only_b,
        "20b만_맞힘": only_a,
        "둘_다_맞힘": sum(1 for i in ids if ra[i] and rb[i]),
        "둘_다_틀림": sum(1 for i in ids if not ra[i] and not rb[i]),
        "p_한쪽": round(pval, 4),
        "유의": pval < ALPHA,
        "정답률_차": round((sum(rb.values()) - sum(ra.values())) / len(ids), 3),
        "차_95%_구간": [round(lo, 3), round(hi, 3)],
    }
    big = out["모델"]["120b"]["pass"]
    sig = out["검정"]["유의"]
    out["할_일"] = (
        "큰 모델을 판정자로 쓰는 안을 쓴다(ADR-0004의 예외, 비용과 함께 사용자 결정)" if big and sig
        else "큰 모델에 돈을 쓰지 않는다. AI는 근거를 찾아 보이고 결론은 사람이 내는 안을 쓴다" if not big and not sig
        else "판단을 미루고 사용자에게 알린다"
    )
    out["외움"] = memory(data, rows, cases, per, gold)
    if pilot1:
        out["로컬_참고"] = local_ref(pilot1, ids, gold)
    return cases, gold, per, out


def fingerprints(mine):
    seen = []
    for r in sorted(mine, key=lambda r: r["order"]):
        fp = r.get("system_fingerprint")
        if not seen or seen[-1][0] != fp:
            seen.append([fp, r["finished"]])
    return seen


def memory(data, rows, cases, per, gold):
    mem = [r for r in rows if r["kind"] == "memory"]
    if len({(r["model_key"], r["case"]) for r in mem}) < len(KEYS) * len(cases):
        return {"상태": f"덜 됨 {len(mem)}/{len(KEYS) * len(cases)}"}
    res = {}
    for m in KEYS:
        hit, unnamed = [], []
        for c in cases:
            r = next(x for x in mem if x["model_key"] == m and x["case"] == c["id"])
            ans = re.sub(r"[\s「」()·ㆍ,]", "", r["answer"])
            core = core_title(run.prompt_of(Path(data), c, "main"))
            if r["answer"] in ("모름", "읽을 수 없음", "출력 상한"):
                continue
            if not core:
                unnamed.append({"case": c["id"], "answer": r["answer"]})
            elif common_len(core, ans) >= min(4, len(core)):
                hit.append(c["id"])
        keep = [c["id"] for c in cases if c["id"] not in hit]
        res[m] = {
            "조례를_맞힘": hit,
            "이름_없어_사람이_볼_것": unnamed,
            "모름": sum(1 for x in mem if x["model_key"] == m and x["answer"] == "모름"),
            "뺀_점수": f"{sum(1 for i in keep if per[m][i]['correct'])}/{len(keep)}",
        }
    return res


def local_ref(pilot1, ids, gold):
    rows = [json.loads(x) for x in (Path(pilot1) / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    mine = [r for r in rows if r["config"] == "gptoss-low" and r.get("kind", "main") == "main"]
    n = 0
    for i in ids:
        right = sum(1 for r in mine if r["case"] == i and r["answer"] == gold[i])
        n += right >= 2
    return f"{n}/{len(ids)}(첫 시험 로컬 gpt-oss:20b low, 참고)"


def short(a):
    return {"무효": "무", "유효": "유", "읽을 수 없음": "?", "출력 상한": "상한"}.get(a, a)


def write_table(path, cases, gold, per):
    lines = ["| 일련번호 | 정답 | 20b | 120b |", "| --- | --- | --- | --- |"]
    for c in cases:
        i = c["id"]
        cells = [f"{'O' if per[m][i]['correct'] else 'X'} {'·'.join(short(a) for a in per[m][i]['answers'])}" for m in KEYS]
        lines.append(f"| {i} | {gold[i]} | {cells[0]} | {cells[1]} |")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv):
    data, bench, rest = argv[0], argv[1], argv[2:]
    pilot1 = rest[rest.index("--pilot1") + 1] if "--pilot1" in rest else None
    try:
        cases, gold, per, out = summarize(data, bench, pilot1)
    except NotReady as e:
        print(f"채점 거부: {e}")
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if "--table" in rest:
        write_table(rest[rest.index("--table") + 1], cases, gold, per)
    if "--json" in rest:
        Path(rest[rest.index("--json") + 1]).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
