"""엔진 2 조문 고르기를 잰다(#84 결정 댓글, 2026-12-28 사용자 승인).

    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/measure.py" "$PWD"
    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/measure.py" "$PWD" --check  # 회귀만

결과는 eval/selection-pilot/의 practice.json, cards.json, pair-pilot2.json. 같은 요청은 브론즈에서 다시 읽는다.

1. 주된 측정(결정 1·2): 연습 40건의 조례안 발췌(첫 시험 입력의 「## 조례안」)에서 링크를 따라 고르고,
   판결 참조조문(법령 조, 조례 제외) 가운데 고른 것에 든 비율을 잰다. 기준일은 의결일이다.
   발췌에 상위법령 링크 문구가 없어 잴 수 없는 사건은 빼고 수를 적는다. 놓친 조문은 까닭을 나눈다.
   최종 시험용 68건에는 돌리지 않는다.
2. 카드 조문 제안(결정 4): 판시사항의 말로 사건마다 쟁점(카드)을 붙이고, 사건을 둘로 나눠(선고일 차례로 번갈아)
   한쪽의 참조조문에서 카드별로 자주 나온 조(법령과 조 제목)를 고르고 다른 쪽에서 잰다. 두 방향 모두 한다.
3. 회귀 시험(결정 3): 시범 2판 여섯 단위를 2026-12-24 기준으로 골라 고른 조와 sha256을 적는다. 정답이 아니다.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

from maat.core.selection import (
    Article,
    Card,
    Ref,
    aliases,
    collect,
    find_links,
    resolve,
    select,
)
from maat.core.statute import LawArticles
from maat.wiring import bronze_store, sources

HOPS = (1, 2, None)
MIN_CASES = 2
MIN_SHARE = 0.3
# 판시사항에 든 말로 쟁점(검사 카드, ADR-0009)을 붙인다. 한 사건에 여럿이 붙을 수 있다.
ISSUES = {
    "소관사무": r"국가사무|기관위임사무|자치사무|단체위임사무|사무의\s*성격|사무에\s*해당|사무인지",
    "법령 우위": r"법령에\s*(?:위반|위배|저촉)|모순|저촉|범위를\s*(?:벗어|넘)",
    "법률 유보": r"법률의\s*위임|법률유보|권리\s*제한|의무\s*부과|권리를\s*제한|의무를\s*부과|벌칙",
    "견제와 균형": r"견제|고유권한|고유\s*권한|인사권|집행기관|권한을\s*침해|권한\s*침해|사전에\s*적극적",
    "법의 일반원칙": r"평등|비례|신뢰보호|과잉금지",
    "절차": r"승인|협의|절차",
}


def hop_name(h):
    return "제한 없음" if h is None else f"{h}홉"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def nospace(s):
    s = re.sub(r"[\s·ㆍ]", "", re.sub(r"^\s*구\s+", "", s or ""))
    return "헌법" if s == "대한민국헌법" else s


def excerpt(repo, cid):
    t = (repo / f"eval/verdict-pilot1/inputs/{cid}.txt").read_text(encoding="utf-8")
    return t.split("## 조례안", 1)[1].split("## 상위법령", 1)[0].strip()


def header_titles(repo, cid):
    """첫 시험 입력의 상위법 머리(### 법령 제N조 (시행 …) 다음 줄 「제N조 (제목)」)에서 {(법령, 조): 제목}."""
    t = (repo / f"eval/verdict-pilot1/inputs/{cid}.txt").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"^### (.+?) (제\d+조(?:의\d+)?) \(시행[^\n]*\n\2\s*\(([^)]+)\)", t, re.M):
        out[(nospace(m.group(1)), m.group(2))] = (m.group(1), m.group(3).strip())
    return out


def expected(crit, body):
    return sorted(
        {(nospace(law), no) for law, no in crit.refs(body.get("참조조문")) if "조례" not in law}
    )


def matches(sel_refs, names, key):
    law, no = key
    return any(
        no == r.no and (nospace(r.law) == law or law in {nospace(x) for x in names.get(r, ())})
        for r in sel_refs
    )


def practice(repo, src, crit, cases, bodies, hops):
    out, skipped = {}, []
    for c in cases:
        text = excerpt(repo, c["id"])
        al = aliases(text)
        laws = [d for d, _k, _p, _q in find_links(text, "조례안", al) if d is not None]
        exp = expected(crit, bodies[c["id"]])
        if not laws:
            skipped.append(c["id"])
            continue
        start = Article(Ref("조례안", c["id"]), "", text, "조례")
        g = collect(src, start, c["의결일"], al, hops)
        s1 = select(src, g, c["의결일"])
        s2 = select(src, collect(src, start, c["의결일"], al, hops), c["의결일"])
        names = {r: a.names for r, a in s1.articles.items()}
        refs = [r for r in s1.articles if r.law != "조례안"]
        linked_laws = {nospace(d.law) for d in laws} | {
            nospace(x) for r in refs for x in (r.law, *names.get(r, ()))
        }
        miss = []
        for key in exp:
            if matches(refs, names, key):
                continue
            if any(nospace(r.law) == key[0] and r.no == key[1] for r in s1.missing):
                why = "링크는 있으나 받지 못함"
            elif any(r.no == key[1] and "이름 특정 안 됨" in w for r, w in s1.missing.items()):
                why = "링크는 있으나 법령 이름을 맞추지 못함(줄임말·가린 이름·옛 법령)"
            elif key[0] in linked_laws:
                why = "같은 법령의 다른 조(링크 없음)"
            else:
                why = "발췌에 그 법령의 링크 없음"
            miss.append({"조문": " ".join(key), "까닭": why})
        hit = len(exp) - len(miss)
        extra = [
            r.label()
            for r in refs
            if not any(
                r.no == no and (nospace(r.law) == law or law in {nospace(x) for x in names[r]})
                for law, no in exp
            )
        ]
        out[c["id"]] = {
            "기준일": c["의결일"],
            "발췌_링크": sorted({d.label() for d in laws}),
            "참조조문": [" ".join(k) for k in exp],
            "고름": sorted(r.label() + f" [{'·'.join(s1.roles[r])}]" for r in refs),
            "맞힘": hit,
            "빠뜨림": miss,
            "쓸데없음": sorted(extra),
            "미수집": {r.label(): w for r, w in sorted(s1.missing.items())},
            "미추적": len(g.untraced),
            "같은_입력": s1.sha256 == s2.sha256,
            "sha256": s1.sha256,
        }
    return out, skipped


def labels(body):
    t = re.sub(r"<[^>]+>", " ", body.get("판시사항") or "")
    return sorted(k for k, rx in ISSUES.items() if re.search(rx, t))


def propose(fold, repo, crit, bodies):
    per_card = {k: Counter() for k in ISSUES}
    n_card = Counter()
    for c in fold:
        ts = header_titles(repo, c["id"])
        seen = set()
        for key in expected(crit, bodies[c["id"]]):
            if key in ts:
                seen.add(ts[key])
        for card in labels(bodies[c["id"]]):
            n_card[card] += 1
            for lt in seen:
                per_card[card][lt] += 1
    cards = {}
    for card, cnt in per_card.items():
        pick = sorted(
            lt
            for lt, k in cnt.items()
            if k >= MIN_CASES and n_card[card] and k / n_card[card] >= MIN_SHARE
        )
        cards[card] = {
            "사건_수": n_card[card],
            "조": [{"법령": law, "제목": t, "사건": cnt[(law, t)]} for law, t in pick],
        }
    return cards


def measure(fold, cards, src, crit, bodies):
    cs = tuple(
        Card(name, tuple((x["법령"], x["제목"]) for x in v["조"])) for name, v in cards.items()
    )
    total = hit_base = hit_card = attached = useless = 0
    rows = {}
    for c in fold:
        exp = expected(crit, bodies[c["id"]])
        got = {}
        for card in cs:
            for ref, _why in resolve(src, card, c["의결일"]):
                if ref is not None:
                    got.setdefault(ref, []).append(card.name)
        base = [r for r, _ in resolve(src, Card("기본", (("대한민국헌법", "117"), ("지방자치법", "조례"))), c["의결일"]) if r]
        hb = sum(1 for k in exp if matches(base, {}, k))
        hc = sum(1 for k in exp if matches(base + list(got), {}, k))
        extra = [r.label() for r in got if not any(matches([r], {}, k) for k in exp)]
        total += len(exp)
        hit_base += hb
        hit_card += hc
        attached += len(got)
        useless += len(extra)
        rows[c["id"]] = {"참조조문": len(exp), "기본만": hb, "기본과_카드": hc, "붙인_조": len(got), "쓸데없음": len(extra)}
    return {
        "참조조문": total,
        "기본만_맞힘": hit_base,
        "기본과_카드_맞힘": hit_card,
        "붙인_조": attached,
        "쓸데없음": useless,
        "사건": rows,
    }


def pair_units(src, store_src, hops):
    from maat.core.bronze import LAW_MCP, Request, fetch_once, payload

    src_raw, store = store_src
    resp, _ = fetch_once(src_raw, store, Request(LAW_MCP, "get_ordinance", {"mst": "2171833"}))
    ordi = payload(resp)
    name = ordi["자치법규"]["이름"]
    arts = {a["조"]: a["내용"] for a in ordi["조문"]}
    al = {}
    for t in arts.values():
        al.update(aliases(t))

    def para(text, k):
        marks = "①②③④⑤⑥⑦⑧⑨⑩"
        i = text.find(marks[k - 1])
        j = text.find(marks[k]) if k < len(marks) else -1
        return text[i : j if j > 0 else None]

    def item(text, n):
        m = re.search(rf"(?:^|[\s>])({n}\.\s.*?)(?=\s?{n + 1}\.\s|$)", text, re.S)
        return m.group(1) if m else ""

    p2 = para(arts["제6조"], 2)
    units = {
        "P1": ("제6조제2항 본문", re.split(r"\s?1\.\s", p2, maxsplit=1)[0]),
        "P2": ("제6조제2항제5호", re.split(r"\s?1\.\s", p2, maxsplit=1)[0] + "\n" + item(p2, 5)),
        "P3": ("제6조제2항제1호", re.split(r"\s?1\.\s", p2, maxsplit=1)[0] + "\n" + item(p2, 1)),
        "P4a": ("제9조", arts["제9조"]),
        "P4b": ("제9조", arts["제9조"]),
        "P4c": ("제9조", arts["제9조"]),
    }
    out = {}
    for uid, (where, text) in units.items():
        start = Article(Ref(name, where), "", text, "조례")
        g = collect(src, start, "20261224", al, hops)
        s1 = select(src, g, "20261224")
        s2 = select(src, collect(src, start, "20261224", al, hops), "20261224")
        out[uid] = {
            "조례": where,
            "고름": sorted(
                r.label()
                + (f" {','.join(s1.linked_paras[r])}" if s1.linked_paras.get(r) else "")
                + f" [{'·'.join(s1.roles[r])}]"
                for r in s1.articles
                if r.law != name
            ),
            "미수집": {r.label(): w for r, w in sorted(s1.missing.items())},
            "대상_특정_안_된_링크": sorted({f"{e.kind} 「{e.phrase}」" for e in s1.open_links}),
            "미추적": len(g.untraced),
            "같은_입력": s1.sha256 == s2.sha256,
            "sha256": s1.sha256,
        }
    return out


def check(repo):
    """회귀 시험: 시범 2판 여섯 단위를 다시 골라 커밋된 pair-pilot2.json의 sha256과 견준다. 다르면 끝 코드 1."""
    raw, store = sources(), bronze_store()
    src = LawArticles(raw, store)
    old = json.loads((repo / "eval/selection-pilot/pair-pilot2.json").read_text(encoding="utf-8"))
    bad = 0
    for hops in HOPS:
        new = pair_units(src, (raw, store), hops)
        for k, v in new.items():
            was = old[hop_name(hops)][k]["sha256"]
            if v["sha256"] != was:
                bad += 1
                print(f"바뀜: {hop_name(hops)} {k} {was[:12]} → {v['sha256'][:12]}")
    print("시범 2판 회귀:", "바뀐 것 없음" if not bad else f"{bad}곳 바뀜")
    return 1 if bad else 0


def main(repo, *rest):
    repo = Path(repo)
    if "--check" in rest:
        sys.exit(check(repo))
    crit = load("criteria", repo / "eval/verdict-pilot2/scripts/criteria.py")
    raw, store = sources(), bronze_store()
    src = LawArticles(raw, store)
    cases = json.loads((repo / "eval/verdict-pilot1/cases.json").read_text(encoding="utf-8"))
    bodies = {
        c["id"]: json.loads((repo / f"data/prec/bodies/{c['id']}.json").read_text(encoding="utf-8"))["PrecService"]
        for c in cases
    }
    dest = repo / "eval/selection-pilot"
    prac = {}
    for hops in HOPS:
        res, skipped = practice(repo, src, crit, cases, bodies, hops)
        exp_n = sum(len(v["참조조문"]) for v in res.values())
        hit_n = sum(v["맞힘"] for v in res.values())
        reasons = Counter(m["까닭"] for v in res.values() for m in v["빠뜨림"])
        summary = {
            "잰_사건": len(res),
            "뺀_사건(발췌에 상위법령 링크 없음)": skipped,
            "참조조문": exp_n,
            "맞힘": hit_n,
            "빠뜨림_까닭": dict(sorted(reasons.items())),
            "고른_조(조례 제외)": sum(len(v["고름"]) for v in res.values()),
            "쓸데없음": sum(len(v["쓸데없음"]) for v in res.values()),
            "노드_상한에_닿음": sum(1 for v in res.values() if any("노드 상한" in w for w in v["미수집"].values())),
            "같은_입력": all(v["같은_입력"] for v in res.values()),
        }
        prac[hop_name(hops)] = {"요약": summary, "사건": res}
        print("연습", hop_name(hops), json.dumps(summary, ensure_ascii=False))
    (dest / "practice.json").write_text(json.dumps(prac, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    order = sorted(cases, key=lambda c: (c["선고일"], int(c["id"])))
    folds = {"A": order[0::2], "B": order[1::2]}
    card_out = {"쟁점_붙이기": {c["id"]: labels(bodies[c["id"]]) for c in order}, "방향": {}}
    for pick, test in (("A", "B"), ("B", "A")):
        cards = propose(folds[pick], repo, crit, bodies)
        m = measure(folds[test], cards, src, crit, bodies)
        card_out["방향"][f"{pick}로 고르고 {test}에서 잼"] = {
            "고른_사건": [c["id"] for c in folds[pick]],
            "잰_사건": [c["id"] for c in folds[test]],
            "카드": cards,
            "잰_결과": m,
        }
        print(f"카드 {pick}→{test}:", {k: v for k, v in m.items() if k != "사건"})
    (dest / "cards.json").write_text(json.dumps(card_out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    pair = {}
    for hops in HOPS:
        units = pair_units(src, (raw, store), hops)
        if hops is None:
            units = {k: {**v, "고름": f"{len(v['고름'])}개(목록 생략)"} for k, v in units.items()}
        pair[hop_name(hops)] = units
        for k, v in units.items():
            n = v["고름"] if isinstance(v["고름"], str) else len(v["고름"])
            print("시범2판", hop_name(hops), k, v["같은_입력"], n, v["sha256"][:12])
    (dest / "pair-pilot2.json").write_text(json.dumps(pair, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
