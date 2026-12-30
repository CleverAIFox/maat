"""엔진 2 조문 고르기를 잰다(#84 결정 댓글 2026-12-28, 정리 댓글 2026-12-29, 사용자 승인).

    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/measure.py" "$PWD"
    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/measure.py" "$PWD" --cards  # 카드 제안도 다시
    just secret run uv run --directory backend python "$PWD/eval/selection-pilot/scripts/measure.py" "$PWD" --check  # 회귀만

결과는 eval/selection-pilot/의 practice.json, source.json, pair-pilot2-길의-종류.json(cards.json은 --cards일 때).
같은 요청은 브론즈에서 다시 읽는다.

1. 주된 측정: 연습 40건의 조례안 발췌(첫 시험 입력의 「## 조례안」)에서 링크를 길의 종류로 걸러(ADR-0016) 끝까지
   따라 모으고(모은 것), 쟁점 경로만 고른다(고른 것). 판결 참조조문(법령 조, 조례 제외) 가운데 모은 것과 고른 것에
   든 비율, 쓸데없는 조 수, 멈춘 길 수, 부른 횟수를 잰다. 사건마다 앞 규칙(ADR-0008, 링크를 모두 따라감)의 값을
   「전」에 함께 적는다. 기준일은 의결일이다. 발췌에 상위법령 링크 문구가 없어 잴 수 없는 사건은 빼고 수를 적는다.
   놓친 조문은 까닭을 나눈다. 최종 시험용 68건에는 돌리지 않는다.
1-1. 조례 원문으로 다시 잼: 판결의 조례 이름으로 법제처 Open API 자치법규 연혁(nw=2)을 찾아, 같은 지자체·같은
   이름의 판 가운데 공포일이 의결일 이후인 가장 이른 판을 받는다(새 조례안이면 제정 판, 개정 조례안이면 개정 판).
   그 판의 조문 전부를 시작으로 같게 잰다. 유효 판결 사건만 받는다. 무효 판결을 받은 조례안은 효력이 없어
   뒤의 판이 그 조례안이 아니기 때문이다. 받지 못한 사건은 까닭을 적는다.
2. 카드 조문 제안(결정 4): 판시사항의 말로 사건마다 쟁점(카드)을 붙이고, 사건을 둘로 나눠(선고일 차례로 번갈아)
   한쪽의 참조조문에서 카드별로 자주 나온 조(법령과 조 제목)를 고르고 다른 쪽에서 잰다. 두 방향 모두 한다.
3. 회귀 시험(결정 3): 시범 2판 여섯 단위를 2026-12-24 기준으로 골라 고른 조와 sha256을 적는다. 정답이 아니다.
   --check는 앞 규칙과 견주지 않고 새 규칙의 sha256만 견준다.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

from maat.core.bronze import LAW_API, Request, SourceError, fetch_once
from maat.core.selection import (
    CARDS,
    Article,
    Card,
    GraphTooLarge,
    Ref,
    aliases,
    collect,
    find_links,
    resolve,
    select,
)
from maat.core.statute import LawArticles
from maat.wiring import bronze_store, sources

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


def score(exp, sel, names, linked_laws):
    """참조조문 exp 가운데 sel에 든 것, 놓친 것과 까닭, 쓸데없는 조."""
    refs = [r for r in sel.articles if kind_law(r)]
    miss = []
    for key in exp:
        if matches(refs, names, key):
            continue
        if any(nospace(r.law) == key[0] and r.no == key[1] for r in sel.missing):
            why = "링크는 있으나 받지 못함"
        elif any(r.no == key[1] and "이름 특정 안 됨" in w for r, w in sel.missing.items()):
            why = "링크는 있으나 법령 이름을 맞추지 못함(줄임말·가린 이름·옛 법령)"
        elif key[0] in linked_laws:
            why = "같은 법령의 다른 조(링크 없음)"
        else:
            why = "시작 글에 그 법령의 링크 없음"
        miss.append({"조문": " ".join(key), "까닭": why})
    extra = [
        r.label()
        for r in refs
        if not any(
            r.no == no and (nospace(r.law) == law or law in {nospace(x) for x in names.get(r, ())})
            for law, no in exp
        )
    ]
    return len(exp) - len(miss), miss, sorted(extra), refs


def kind_law(r):
    return r.law not in ("조례안",) and "조례" not in r.law


class Counting:
    """조문 출처를 감싸 부른 횟수를 센다(브론즈에서 다시 읽은 것도 센다)."""

    def __init__(self, src):
        self.src, self.n = src, 0

    def article(self, law, no, as_of):
        self.n += 1
        return self.src.article(law, no, as_of)

    def titles(self, law, as_of):
        self.n += 1
        return self.src.titles(law, as_of)


def run(src, start, as_of, al, follow):
    """(그래프 또는 None, 부른 횟수, 안전 정지 문구)."""
    c = Counting(src)
    try:
        return collect(c, start, as_of, al, follow=follow), c.n, None
    except GraphTooLarge as e:
        return None, c.n, str(e)


RANK_OF = {"헌법": 0, "법률": 1, "시행령": 2, "시행규칙": 3, "조례": 4}


def chain_suspects(g):
    """이름이 다른 위임 사슬을 다른 법령으로 끊었을 수 있는 멈춤: 위계가 더 낮은 법령으로 간 멈춤."""
    from maat.core.selection import kind_of

    return sorted(
        {
            f"{e.src.law} → {e.dst.law}"
            for e in g.stopped
            if RANK_OF.get(kind_of(e.dst.law), 9) > RANK_OF.get(kind_of(e.src.law), 9) and kind_of(e.dst.law) != "조례"
        }
    )


def before(src, start, as_of, al, exp, issue_cards):
    """앞 규칙(ADR-0008, 링크를 모두 따라감)으로 잰 값."""
    g, n, stop = run(src, start, as_of, al, "전부")
    if g is None:
        return {"안전_정지": stop, "부른_횟수": n}
    s1 = select(src, g, as_of, issue_cards)
    full = select(src, g, as_of, issue_cards, full=True)
    names = {r: a.names for r, a in full.articles.items()}
    linked = {nospace(x) for r in full.articles for x in (r.law, *names.get(r, ()))}
    hs, _ms, es, _ = score(exp, s1, names, linked)
    return {"모은_노드": len(g.nodes) - 1, "고른것_맞힘": hs, "고른것_쓸데없음": len(es), "부른_횟수": n, "sha256": s1.sha256}


def one_case(src, start, as_of, al, exp, issue_cards):
    old = before(src, start, as_of, al, exp, issue_cards)
    g, calls, stop = run(src, start, as_of, al, "경로")
    if g is None:
        return {"안전_정지": stop, "부른_횟수": calls, "전": old}
    full = select(src, g, as_of, issue_cards, full=True)
    s1 = select(src, g, as_of, issue_cards)
    s2 = select(src, collect(src, start, as_of, al), as_of, issue_cards)
    names = {r: a.names for r, a in full.articles.items()}
    linked = {nospace(x) for r in full.articles for x in (r.law, *names.get(r, ()))}
    hf, mf, ef, _ = score(exp, full, names, linked)
    hs, ms, es, refs = score(exp, s1, names, linked)
    return {
        "기준일": as_of,
        "카드": [c.name for c in issue_cards],
        "참조조문": [" ".join(k) for k in exp],
        "모은_노드": len(g.nodes) - 1,
        "최대_깊이": max(g.depth.values()),
        "모은것_맞힘": hf,
        "모은것_쓸데없음": len(ef),
        "고른것_맞힘": hs,
        "고른것_쓸데없음": len(es),
        "고른것_빠뜨림": ms,
        "모은것_빠뜨림": mf,
        "고름": sorted(r.label() + f" [{'·'.join(s1.roles[r])}]" for r in refs),
        "고른것_쓸데없는_조": es,
        "미수집(고른 길)": {r.label(): w for r, w in sorted(s1.missing.items())},
        "미수집(모은 것) 수": len(g.missing),
        "같은_입력": s1.sha256 == s2.sha256,
        "sha256": s1.sha256,
        "부른_횟수": calls,
        "멈춘_길": len(g.stopped),
        "멈춘_길_목록": sorted(f"{e.src.label()} → {e.dst.label()} 「{e.phrase}」" for e in g.stopped),
        "위임_사슬_의심": chain_suspects(g),
        "전": old,
    }


def summarize_cases(res, skipped, skipped_key):
    ok = {k: v for k, v in res.items() if "안전_정지" not in v}
    exp_n = sum(len(v["참조조문"]) for v in ok.values())
    return {
        "잰_사건": len(ok),
        "안전_정지": sorted(k for k, v in res.items() if "안전_정지" in v),
        skipped_key: skipped,
        "참조조문": exp_n,
        "모은것_맞힘": sum(v["모은것_맞힘"] for v in ok.values()),
        "고른것_맞힘": sum(v["고른것_맞힘"] for v in ok.values()),
        "모은_노드(조례 빼고)": sum(v["모은_노드"] for v in ok.values()),
        "모은_노드_가장_큰_사건": max(((v["모은_노드"], k) for k, v in ok.items()), default=None),
        "최대_깊이": max((v["최대_깊이"] for v in ok.values()), default=0),
        "모은것_쓸데없음": sum(v["모은것_쓸데없음"] for v in ok.values()),
        "고른것_쓸데없음": sum(v["고른것_쓸데없음"] for v in ok.values()),
        "고른것_빠뜨림_까닭": dict(sorted(Counter(m["까닭"] for v in ok.values() for m in v["고른것_빠뜨림"]).items())),
        "같은_입력": all(v["같은_입력"] for v in ok.values()),
        "멈춘_길": sum(v["멈춘_길"] for v in ok.values()),
        "부른_횟수": sum(v["부른_횟수"] for v in res.values()),
        "전": {
            "안전_정지": sorted(k for k, v in res.items() if "안전_정지" in v["전"]),
            "고른것_맞힘(둘_다_잰_사건)": sum(v["전"]["고른것_맞힘"] for v in ok.values() if "안전_정지" not in v["전"]),
            "뒤_고른것_맞힘(둘_다_잰_사건)": sum(v["고른것_맞힘"] for v in ok.values() if "안전_정지" not in v["전"]),
            "고른것_쓸데없음(둘_다_잰_사건)": sum(
                v["전"]["고른것_쓸데없음"] for v in ok.values() if "안전_정지" not in v["전"]
            ),
            "뒤_고른것_쓸데없음(둘_다_잰_사건)": sum(
                v["고른것_쓸데없음"] for v in ok.values() if "안전_정지" not in v["전"]
            ),
            "부른_횟수": sum(v["전"]["부른_횟수"] for v in res.values()),
            "같은_입력인_사건": sorted(k for k, v in ok.items() if v["전"].get("sha256") == v["sha256"]),
        },
        "줄어든_사건": sorted(
            k for k, v in ok.items() if "안전_정지" not in v["전"] and v["고른것_맞힘"] < v["전"]["고른것_맞힘"]
        ),
    }


def issue_cards_of(body):
    return tuple(CARDS[k] for k in labels(body) if k in CARDS)


def practice(repo, src, crit, cases, bodies):
    out, skipped = {}, []
    for c in cases:
        text = excerpt(repo, c["id"])
        al = aliases(text)
        laws = [d for d, _k, _p, _q in find_links(text, "조례안", al) if d is not None]
        if not laws:
            skipped.append(c["id"])
            continue
        start = Article(Ref("조례안", c["id"]), "", text, "조례")
        exp = expected(crit, bodies[c["id"]])
        out[c["id"]] = one_case(src, start, c["의결일"], al, exp, issue_cards_of(bodies[c["id"]]))
        out[c["id"]]["발췌_링크"] = sorted({d.label() for d in laws})
    return out, skipped


# 따옴표 안의 조례 이름. 지자체 이름(두 자 이상이고 시·도·군·구로 끝남)이 하나 이상 띄어 이어지고, 그 뒤 2~60자.
# 붙여 쓴 지자체 이름(「서울특별시중구」)은 한 덩어리로 읽는다. 덩어리를 여러 갈래로 나눠 보지 않게 해서
# 긴 입력에서 되돌아가기가 지수로 늘지 않는다(CodeQL py/redos). 찾는 것은 앞 식과 같다(PR 본문).
ORD_NAME = re.compile(r"[「‘'](?P<n>[가-힣]+[시도군구](?:\s+[가-힣]+[시도군구])*\s*[^」’']{2,60}?)[」’']")


def base_name(name):
    """조례안 이름에서 지금 조례 이름으로: 「… 조례 일부개정조례안」→「… 조례」, 「… 조례안」→「… 조례」."""
    n = re.sub(r"\s+", " ", name).strip()
    n = re.sub(r"\s*(?:중\s*)?(?:일부\s*)?개정\s*(?:조례)?안$", "", n)
    n = re.sub(r"조례안$", "조례", n)
    return n


def region_of(defendant):
    """「서울특별시 중구의회」→「중구」, 「수원시의회」→「수원시」, 「제주특별자치도의회」→「제주특별자치도」."""
    d = re.sub(r"\s*의회$", "", defendant.strip())
    return d.split()[-1] if d.split() else d


def find_source(src_raw, store, c, body, gold):
    """의결 뒤 처음 공포된 조례 판. (본문 응답, 기록) 또는 (None, 까닭).

    무효 판결을 받은 조례안은 효력이 없어 그 뒤의 판이 그 조례안이 아니므로 받지 않는다.
    새로 만든 조례안(「…조례안」)이면 제정 판만, 개정 조례안이면 개정 판만 받는다.
    """
    if gold[c["id"]] != "유효":
        return None, "무효 판결: 공포된 원문이 그 조례안이 아님"
    t = re.sub(r"<[^>]+>", " ", body.get("판례내용") or "")
    region = region_of(c["피고"])
    names = []
    for m in ORD_NAME.finditer(t):
        raw_name = m.group("n")
        n = base_name(raw_name)
        if "조례" in n and region.replace(" ", "") in n.replace(" ", "") and n not in [x for x, _ in names]:
            names.append((n, bool(re.search(r"개정\s*(?:조례)?안$", raw_name.strip()))))
    if not names:
        return None, "판결에서 지자체가 든 조례 이름을 찾지 못함"
    for name, amend in names[:3]:
        try:
            resp, _ = fetch_once(src_raw, store, Request(LAW_API, "ordin-list", {"query": name, "nw": "2", "display": "100"}))
        except SourceError as e:
            return None, f"연혁 목록을 받지 못함: {e}"
        laws = (resp.get("OrdinSearch") or {}).get("law") or []
        laws = laws if isinstance(laws, list) else [laws]
        same = [
            x for x in laws
            if nospace(x.get("자치법규명")) == nospace(name)
            and region.replace(" ", "") in (x.get("지자체기관명") or "").replace(" ", "")
            and (x.get("공포일자") or "") >= c["의결일"]
            and ((x.get("제개정구분명") or "") != "제정") == amend
        ]
        if same:
            pick = min(same, key=lambda x: (x["공포일자"], x["자치법규일련번호"]))
            body2, _ = fetch_once(src_raw, store, Request(LAW_API, "ordin", {"MST": pick["자치법규일련번호"]}))
            return body2, {"이름": name, "MST": pick["자치법규일련번호"], "공포일자": pick["공포일자"], "제개정": pick.get("제개정구분명")}
    return None, f"의결일({c['의결일']}) 뒤에 공포된 같은 이름·같은 제개정 구분의 판 없음: {names[0][0]}"


def source_measure(repo, src, src_raw, store, crit, cases, bodies):
    gold = json.loads((repo / "eval/verdict-pilot1/gold.json").read_text(encoding="utf-8"))
    out, skipped = {}, {}
    for c in cases:
        body = bodies[c["id"]]
        got, info = find_source(src_raw, store, c, body, gold)
        if got is None:
            skipped[c["id"]] = info
            continue
        ls = got.get("LawService") or {}
        arts = (ls.get("조문") or {}).get("조") or []
        arts = arts if isinstance(arts, list) else [arts]
        text = "\n".join(a.get("조내용") or "" for a in arts if a.get("조문여부", "Y") == "Y")
        al = aliases(text)
        start = Article(Ref("조례안", c["id"]), "", text, "조례")
        exp = expected(crit, body)
        out[c["id"]] = {"원문": info, **one_case(src, start, c["의결일"], al, exp, issue_cards_of(body))}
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


def pair_units(src, store_src, compare=True):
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
        old_g, old_n, old_stop = run(src, start, "20261224", al, "전부") if compare else (None, 0, "견주지 않음")
        old = {"부른_횟수": old_n}
        if old_g is None:
            old["안전_정지"] = old_stop
        else:
            old["모은_노드"] = len(old_g.nodes) - 1
            old["sha256"] = select(src, old_g, "20261224").sha256
        g, calls, stop = run(src, start, "20261224", al, "경로")
        if g is None:
            out[uid] = {"조례": where, "안전_정지": stop, "sha256": None, "부른_횟수": calls, "전": old}
            continue
        s1 = select(src, g, "20261224")
        s2 = select(src, collect(src, start, "20261224", al), "20261224")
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
            "모은_노드": len(g.nodes) - 1,
            "최대_깊이": max(g.depth.values()),
            "같은_입력": s1.sha256 == s2.sha256,
            "sha256": s1.sha256,
            "부른_횟수": calls,
            "멈춘_길": len(g.stopped),
            "멈춘_길_목록": sorted(f"{e.src.label()} → {e.dst.label()} 「{e.phrase}」" for e in g.stopped),
            "위임_사슬_의심": chain_suspects(g),
            "전": old,
        }
    return out


LIST_MAX = 300


def compact(unit):
    """회귀 기록을 읽을 만한 크기로: 300개가 넘는 고름은 법령별 수로, 멈춘 길은 늘 (법령 → 법령)별 수로 적는다.

    sha256은 판정 입력 전체로 매기므로 회귀 시험은 그대로다.
    """
    u = dict(unit)
    law = lambda label: re.sub(r" 제\d+조.*$", "", label)  # noqa: E731
    if len(u.get("고름", [])) > LIST_MAX:
        u["고름_법령별"] = dict(sorted(Counter(law(x) for x in u.pop("고름")).items()))
    if "멈춘_길_목록" in u:
        pairs = Counter(
            f"{law(m.group(1))} → {law(m.group(2))}"
            for m in (re.match(r"^(.*?) → (.*?) 「", x) for x in u.pop("멈춘_길_목록"))
            if m
        )
        u["멈춘_길_법령별"] = dict(sorted(pairs.items()))
    return u


def check(repo):
    """회귀 시험: 시범 2판 여섯 단위를 다시 골라 커밋된 pair-pilot2-길의-종류.json의 sha256과 견준다. 다르면 끝 코드 1."""
    raw, store = sources(), bronze_store()
    src = LawArticles(raw, store)
    old = json.loads((repo / "eval/selection-pilot/pair-pilot2-길의-종류.json").read_text(encoding="utf-8"))
    bad = 0
    for k, v in pair_units(src, (raw, store), compare=False).items():
        if v["sha256"] != old[k]["sha256"]:  # 안전 정지는 None끼리 견준다
            bad += 1
            print(f"바뀜: {k} {old[k]['sha256'][:12]} → {v['sha256'][:12]}")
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
    res, skipped = practice(repo, src, crit, cases, bodies)
    summary = summarize_cases(res, skipped, "뺀_사건(발췌에 상위법령 링크 없음)")
    print("발췌", json.dumps(summary, ensure_ascii=False))
    (dest / "practice.json").write_text(
        json.dumps({"요약": summary, "사건": res}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    res2, skipped2 = source_measure(repo, src, raw, store, crit, cases, bodies)
    summary2 = summarize_cases(res2, sorted(skipped2), "원문을_받지_못한_사건")
    summary2["받지_못한_까닭"] = dict(sorted(Counter(re.sub(r":.*", "", w) for w in skipped2.values()).items()))
    print("원문", json.dumps(summary2, ensure_ascii=False))
    (dest / "source.json").write_text(
        json.dumps({"요약": summary2, "사건": res2, "받지_못함": skipped2}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )

    if "--cards" in rest:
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
        (dest / "cards.json").write_text(json.dumps(card_out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    units = pair_units(src, (raw, store))
    for k, v in units.items():
        if v["sha256"] is None:
            print("시범2판", k, v["안전_정지"])
            continue
        print("시범2판", k, v["같은_입력"], len(v["고름"]), v["모은_노드"], v["멈춘_길"], v["부른_횟수"], v["sha256"][:12])
    units = {k: compact(v) for k, v in units.items()}
    (dest / "pair-pilot2-길의-종류.json").write_text(json.dumps(units, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
