"""A·B 두 판정의 일치를 재고, 사람이 볼 목록(review.json)과 1판 정답 후보(gold_v1_candidate.jsonl)를 만든다."""
import json, collections
from pathlib import Path
P = Path("/mnt/user-data/outputs/prec")
def load(prefix):
    d = {}
    for i in (1, 2, 3):
        for l in open(P / f"{prefix}_{i}.jsonl"):
            if l.strip():
                x = json.loads(l); d[str(x["id"])] = x
    return d
A, B = load("passA"), load("passB")
ids = sorted(set(A) & set(B))
CODES = "A1 A2 A3 B1 B2 C1 C2 D1 D2 D3 E1 F1 G1 Z".split()
def held(x): return set(x.get("codes_held") or [])
def norm_out(o): return (o or "").split("(")[0].strip()
out_agree = sum(norm_out(A[i]["outcome"]) == norm_out(B[i]["outcome"]) for i in ids)
set_agree = sum(held(A[i]) == held(B[i]) for i in ids)
print(f"판결 {len(ids)}건 | 결과 일치 {out_agree} ({out_agree/len(ids):.0%}) | 인정 코드 집합 완전 일치 {set_agree} ({set_agree/len(ids):.0%})")
print("코드별 Cohen's kappa (인정 여부, 판결 단위):")
for c in CODES:
    a = [c in held(A[i]) for i in ids]; b = [c in held(B[i]) for i in ids]
    n = len(ids); po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n; pe = pa * pb + (1 - pa) * (1 - pb)
    if sum(a) + sum(b) == 0: continue
    k = (po - pe) / (1 - pe) if pe < 1 else 1.0
    print(f"  {c}: A {sum(a):3d} B {sum(b):3d} 일치 {po:.0%} kappa {k:.2f}")
review, gold = [], []
for i in ids:
    a, b = A[i], B[i]
    reasons = []
    if norm_out(a["outcome"]) != norm_out(b["outcome"]): reasons.append("결과 불일치")
    if held(a) != held(b): reasons.append(f"인정 코드 불일치 A{sorted(held(a))} B{sorted(held(b))}")
    if "low" in (a.get("confidence"), b.get("confidence")): reasons.append("확신 낮음")
    if a.get("doubt") or b.get("doubt"): reasons.append("판정자 의문")
    dup = a.get("duplicate_of") or b.get("duplicate_of")
    rec = {"id": i, "case_no": a.get("case_no"), "outcome": a["outcome"], "codes_held": sorted(held(a) | held(b)) if reasons else sorted(held(a)),
           "duplicate_of": dup, "agreed": not [r for r in reasons if "불일치" in r]}
    gold.append(rec)
    if reasons:
        review.append({"id": i, "case_no": a.get("case_no"), "reasons": reasons,
                       "A": {k: a.get(k) for k in ("outcome", "codes_held", "confidence", "doubt")},
                       "B": {k: b.get(k) for k in ("outcome", "codes_held", "confidence", "doubt")}})
json.dump(review, open(P / "review.json", "w"), ensure_ascii=False, indent=1)
with open(P / "gold_v1_candidate.jsonl", "w") as f:
    for r in gold: f.write(json.dumps(r, ensure_ascii=False) + "\n")
hard = [r for r in review if any("불일치" in x for x in r["reasons"])]
print(f"사람 확인 대상: 불일치 {len(hard)}건, 의문·확신 낮음만 {len(review)-len(hard)}건")
dupl = [(r["id"], r["duplicate_of"]) for r in gold if r["duplicate_of"]]
print("중복 문서:", dupl)
