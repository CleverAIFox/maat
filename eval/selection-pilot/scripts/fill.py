"""링크 없는 참조조문을 후보 찾기로 채워 잰다(#113, ADR-0002). 연습 40건에만 돌린다.

    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/fill.py" "$PWD"

결과는 eval/selection-pilot/fill.json. 판정 입력(고른 것, ADR-0016 V1)에 아래 세 단계를 차례로 더하고,
단계마다 새로 맞힌 판결 참조조문 수와 늘어난 조문 수를 적는다. 앞 단계가 더한 조는 뒤 단계에서 다시 세지 않는다.

1. 위임 풀기: 고른 법률 조마다 law-mcp get_three_tier_comparison(법률 이름, no 없이)의 「위임_조문이_있는_조」
   에서 그 조가 위임한 하위법령 조를 더한다. 법령마다 한 번 부른다.
2. 법제처 연계 짝: 조례 원문이 있는 사건만. compare_ordinance_with_law(mst)의 「연계_법_조」(법제처가 조 단위로
   맞춘 짝)를 더한다. 「인용_법_조」는 조례 본문의 링크라 이미 따라갔으므로 넣지 않는다.
3. BM25: 고른 것에 든 법령과 그 시행령·시행규칙의 조 제목 목록을 글 묶음으로, 시작 글(조례)을 물음으로 하여
   글자 두 개씩 잘라 BM25 점수가 높은 조 5개를 더한다. 로컬에서 돈다.

더한 조는 기준일(의결일) 문안으로 받는다. 3단 비교와 연계 자료는 오늘 기준이라 옛 판의 조 번호와 다를 수
있다. 받지 못한 조는 「받지 못함」으로 센다. 더한 조는 판정 입력에 넣지 않는다(측정만, 후보 표시).
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

from maat.core.bronze import LAW_MCP, Request, SourceError, fetch_once, payload
from maat.core.selection import Missing, Ref, collect, kind_of, select

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("measure", HERE / "measure.py")
assert _spec and _spec.loader
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)

TOP_K = 5
STEPS = ("위임 풀기", "연계 짝", "BM25")
SPLIT = re.compile(r"\s*(?:/|,)\s*")
NAMED = re.compile(r"(.+?)\s+(제\d+조(?:의\d+)?(?:·제\d+조(?:의\d+)?)*)$")


def mcp(raw, store, op, args):
    try:
        resp, _ = fetch_once(raw, store, Request(LAW_MCP, op, args))
    except SourceError as e:
        return None, str(e)
    return payload(resp), None


def parse_refs(text):
    """「○○법 시행령 제3조·제3조의2 / ○○규칙 제5조」→ [(법령, 조)]."""
    out = []
    for part in SPLIT.split(text or ""):
        m = NAMED.match(part.strip())
        if m:
            out += [(m.group(1).strip(), no) for no in m.group(2).split("·")]
    return out


def no_of(label):
    m = re.match(r"(제\d+조(?:의\d+)?)", label)
    return m.group(1) if m else None


def delegated(raw, store, arts, cache):
    """1. 고른 법률 조가 위임한 하위법령 조.

    줄임말(국토계획법 등)로 부르면 3단 비교가 정식 이름을 준다. 그 이름이 조문을 받을 때의 법령 이름
    (Article.names)과 같을 때만 쓴다.
    """
    out, notes = [], []
    for r, a in arts.items():
        if kind_of(r.law) != "법률":
            continue
        if r.law not in cache:
            p, err = mcp(raw, store, "get_three_tier_comparison", {"law_name": r.law})
            table = {}
            known = {M.nospace(x) for x in (r.law, *a.names)}
            if p is None:
                notes.append(f"{r.law}: 3단 비교 받지 못함({err})")
            elif p.get("법률") and M.nospace(p["법률"]) not in known:
                notes.append(f"{r.law}: 3단 비교가 다른 법률({p['법률']})을 줌")
            else:
                for row in p.get("위임_조문이_있는_조") or []:
                    if no := no_of(row.get("조", "")):
                        table[no] = parse_refs(row.get("하위법령", ""))
            cache[r.law] = table
        out += cache[r.law].get(r.no, [])
    return out, notes


def linked(raw, store, mst):
    """2. 법제처 자치법규-법령 연계 짝."""
    p, err = mcp(raw, store, "compare_ordinance_with_law", {"mst": mst})
    if p is None:
        return [], [f"연계 받지 못함({err})"]
    out = []
    for row in p.get("조별_연결") or []:
        for x in row.get("연계_법_조") or []:
            out += parse_refs(x)
    return out, []


def bigrams(s):
    s = re.sub(r"[^가-힣A-Za-z0-9]", "", s or "")
    return [s[i : i + 2] for i in range(len(s) - 1)]


def bm25(query, docs, k1=1.5, b=0.75):
    """docs [(키, 글)]에서 query에 대한 BM25 점수 차례."""
    toks = [bigrams(t) for _, t in docs]
    n = len(docs)
    avg = sum(map(len, toks)) / n if n else 0
    df = Counter(g for t in toks for g in set(t))
    q = Counter(bigrams(query))
    scored = []
    for (key, _), t in zip(docs, toks):
        tf = Counter(t)
        s = 0.0
        for g in q:
            if g in tf:
                idf = math.log(1 + (n - df[g] + 0.5) / (df[g] + 0.5))
                s += idf * tf[g] * (k1 + 1) / (tf[g] + k1 * (1 - b + b * len(t) / (avg or 1)))
        if s > 0:
            scored.append((-s, key))
    return [k for _, k in sorted(scored)]


def searched(src, refs, text, as_of, have):
    """3. 고른 법령과 그 하위법령의 조 제목에서 BM25로 고른 조."""
    laws = set()
    for r in refs:
        base = re.sub(r"\s*시행(?:령|규칙)$", "", r.law)
        laws |= {base, base + " 시행령", base + " 시행규칙"}
    docs = []
    for law in sorted(laws):
        try:
            table = src.titles(law, as_of)
        except Missing:
            continue
        docs += [((law, no), t) for t, no in table.items()]
    ranked = [k for k in bm25(text, docs) if (M.nospace(k[0]), k[1]) not in have]
    return ranked[:TOP_K]


def one(src, raw, store, start, as_of, al, exp, cards, mst, cache):
    g = collect(src, start, as_of, al)
    s1 = select(src, g, as_of, cards)
    arts = {r: a for r, a in s1.articles.items() if M.kind_law(r)}
    names = {r: a.names for r, a in arts.items()}
    hit = {k for k in exp if M.matches(list(arts), names, k)}
    have = {(M.nospace(r.law), r.no) for r in arts} | {(M.nospace(x), r.no) for r in arts for x in names[r]}
    row = {"참조조문": len(exp), "고른것_맞힘": len(hit), "고른_조": len(arts), "단계": {}}
    for step in STEPS:
        notes = []
        if step == "위임 풀기":
            cand, notes = delegated(raw, store, dict(arts), cache)
        elif step == "연계 짝":
            if mst is None:
                row["단계"][step] = {"잼": False, "까닭": "조례 원문 없음(발췌)"}
                continue
            cand, notes = linked(raw, store, mst)
        else:
            cand = searched(src, list(arts), start.text, as_of, have)
        added, missing = [], []
        for law, no in dict.fromkeys(cand):
            if (M.nospace(law), no) in have:
                continue
            try:
                a = src.article(law, no, as_of)
            except Missing as e:
                missing.append(f"{law} {no}: {e.args[0] if e.args else '받지 못함'}")
                have.add((M.nospace(law), no))
                continue
            r = Ref(law, a.ref.no)
            arts[r], names[r] = a, a.names
            have |= {(M.nospace(law), a.ref.no)} | {(M.nospace(x), a.ref.no) for x in a.names}
            added.append(r)
        new = {k for k in exp if k not in hit and M.matches(added, names, k)}
        hit |= new
        row["단계"][step] = {
            "잼": True,
            "새로_맞힘": len(new),
            "새로_맞힌_조": sorted(" ".join(k) for k in new),
            "늘어난_조": len(added),
            "더한_조": sorted(r.label() for r in added),
            "받지_못함": sorted(missing),
            "메모": notes,
        }
    row["끝_맞힘"] = len(hit)
    row["끝_빠뜨림"] = sorted(" ".join(k) for k in exp if k not in hit)
    return row


def total(rows):
    out = {"사건": len(rows), "참조조문": sum(r["참조조문"] for r in rows.values())}
    out["고른것_맞힘"] = sum(r["고른것_맞힘"] for r in rows.values())
    out["고른_조"] = sum(r["고른_조"] for r in rows.values())
    for step in STEPS:
        rs = [r["단계"][step] for r in rows.values() if r["단계"][step]["잼"]]
        out[step] = {
            "잰_사건": len(rs),
            "새로_맞힘": sum(x["새로_맞힘"] for x in rs),
            "늘어난_조": sum(x["늘어난_조"] for x in rs),
            "받지_못함": sum(len(x["받지_못함"]) for x in rs),
        }
    out["끝_맞힘"] = sum(r["끝_맞힘"] for r in rows.values())
    return out


def main(repo):
    repo = Path(repo)
    from maat.core.statute import LawArticles
    from maat.wiring import bronze_store, sources

    crit = M.load("criteria", repo / "eval/verdict-pilot2/scripts/criteria.py")
    raw, store = sources(), bronze_store()
    src = LawArticles(raw, store)
    cases = json.loads((repo / "eval/verdict-pilot1/cases.json").read_text(encoding="utf-8"))
    bodies = {
        c["id"]: json.loads((repo / f"data/prec/bodies/{c['id']}.json").read_text(encoding="utf-8"))["PrecService"]
        for c in cases
    }
    gold = json.loads((repo / "eval/verdict-pilot1/gold.json").read_text(encoding="utf-8"))
    cache: dict = {}
    practice, source = {}, {}
    for c in cases:
        body = bodies[c["id"]]
        exp, cards = M.expected(crit, body), M.issue_cards_of(body)
        text = M.excerpt(repo, c["id"])
        al = M.aliases(text)
        if any(d is not None for d, *_ in M.find_links(text, "조례안", al)):
            start = M.Article(Ref("조례안", c["id"]), "", text, "조례")
            practice[c["id"]] = one(src, raw, store, start, c["의결일"], al, exp, cards, None, cache)
        got, info = M.find_source(raw, store, c, body, gold)
        if got is not None:
            ls = got.get("LawService") or {}
            arts = (ls.get("조문") or {}).get("조") or []
            arts = arts if isinstance(arts, list) else [arts]
            t2 = "\n".join(a.get("조내용") or "" for a in arts if a.get("조문여부", "Y") == "Y")
            start = M.Article(Ref("조례안", c["id"]), "", t2, "조례")
            source[c["id"]] = one(src, raw, store, start, c["의결일"], M.aliases(t2), exp, cards, info["MST"], cache)
        print(c["id"], "발췌" if c["id"] in practice else "-", "원문" if c["id"] in source else "-", flush=True)
    out = {"요약": {"발췌": total(practice), "원문": total(source)}, "발췌": practice, "원문": source}
    print(json.dumps(out["요약"], ensure_ascii=False, indent=1))
    (repo / "eval/selection-pilot/fill.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
