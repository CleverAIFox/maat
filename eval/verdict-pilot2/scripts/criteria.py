"""사건마다 넣을 판단 기준(먼저 선고된 다른 판례의 판결요지 가운데 일반 법리)을 고른다(maat#75 결정 댓글).

    just secret run uv run --directory backend python <maat>/eval/verdict-pilot2/scripts/criteria.py <maat>

판례 원문은 #83 브론즈(maat.bronze_response, law-api prec)에서 읽는다. 결과는 eval/verdict-pilot2/criteria.json.

- 후보: 판례 123건에서 최종 시험 68건과, 그와 같은 문서인 중복 일련번호를 뺀 것.
  최종 시험 68건 = 지방자치법 소송(대법원) 가운데 결론이 무효·유효인 사건(같은 사건번호는 일련번호가 작은 쪽) − 연습 40건.
- 사건마다 후보 가운데 선고일이 그 사건보다 이른 것만 쓴다. 같은 날과 같은 사건번호는 쓰지 않는다.
- 판결요지를 [1]·[2](옛 판례는 가.·나.) 항목으로 나누고, 「사안에서」나 「사례」가 든 항목은 뺀다.
  남은 항목에서도 그 사건의 조례에 적용한 문장(SPECIFIC: 조례 제명을 들거나 「이 사건」·「위 조례」를 쓴 문장)은
  「다.」로 문장을 나눠 뺀다. 판결요지가 빈 판례는 쓰지 않는다.
- 고르는 순서: 그 사건의 상위법 조문·참조조문과 겹치는 조문 수가 많은 것, 같으면 선고일이 늦은 것, 그다음 일련번호.
  쓸 항목이 남는 판례만 세어 셋까지 고른다.
- 길이: 법리 항목은 모두 합해 LIMIT자까지 넣는다. 한 판례가 상한을 다 쓰지 않게 판례마다 차례로 한 항목씩(첫 판례의
  [1], 둘째의 [1], 셋째의 [1], 첫 판례의 [2] …) 통째로 넣고, 들어가지 않는 항목은 건너뛴다. 항목이 하나도 들어가지
  않은 판례는 남은 자리만큼 첫 항목을 잘라 넣는다(남은 자리가 MIN_CUT자보다 적으면 그 판례를 뺀다). 건너뛴 항목 수와
  자른 것을 기록한다.
- 앞서 다툰 같은 사건으로 보이는 것은 막지 않고 표시한다: 원고·피고가 같으면 「같은_당사자」, 주문·청구취지에서 뽑은
  조례 제명이 같으면 「같은_조례」. 제명은 뽑히지 않는 판결이 많아(기각 판결의 주문에는 제명이 없다) 표시는 어림이다.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

from maat.core.bronze import LAW_API, Request, request_key
from maat.wiring import bronze_store

LIMIT = 1500
PICK = 3
MIN_CUT = 100
MIN_ITEM = 30
ARTICLE = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
CITE = re.compile(r"\((?:대법원|헌법재판소)[^()]*?(?:판결|결정)[^()]*?\)")
TITLE = re.compile(r"[‘'“\"「『][^’'”\"」』]{0,80}?조례[^’'”\"」』]{0,40}[’'”\"」』]")
APPLIED = ("사안에서", "사례")
# 그 사건의 조례에 적용한 문장: 따옴표로 든 제명, 붙여 쓴 제명(「…지원조례안」, 「…중 개정조례안」),
# 「…에 관한 조례안」, 「이 사건」·「위 조례」·「당해 조례」.
SPECIFIC = re.compile(
    r"[가-힣]{2,}조례안|관한\s*조례안|조례\s*(?:중|일부)\s*개정\s*조례안|이\s*사건|위\s*조례|위\s*\[\d+\]항|당해\s*조례"
)


def clean(s):
    s = re.sub(r"<br\s*/?>", "\n", s or "")
    return re.sub(r"<[^>]+>", "", s)


def ruling(text):
    m = re.search(r"【주\s*문】(.*?)(?:【청구취지】|【이\s*유】)", text, re.DOTALL)
    body = m.group(1) if m else ""
    if "청구를 기각" in body:
        return "유효"
    if "각하" in body:
        return "각하"
    if "효력이 없" in body:
        return "무효"
    return "모름"


def law_name(s):
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"^\s*(?:구|舊)\s+", "", s)
    s = re.sub(r"[\s·ㆍ]", "", s)
    return s


def refs(text):
    """「지방자치법 제15조, 제43조, 같은 법 시행령 제41조 / 헌법 제117조」를 {(법령, 조)}로 읽는다."""
    out = set()
    for chunk in re.split(r"[/\n]", clean(text)):
        chunk = re.sub(r"^\s*\[\d+\]|^\s*[가-하]\.", "", chunk)
        law = ""
        for part in re.split(r"[,，]", chunk):
            m = ARTICLE.search(part)
            if not m:
                continue
            head = part[: m.start()].strip()
            if head:
                if re.match(r"같은\s*법", head):
                    rest = re.sub(r"^같은\s*법", "", head)
                    base = re.sub(r"(시행령|시행규칙)$", "", law)
                    head = base + rest
                law = law_name(head)
            if not law:
                continue
            art = f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")
            out.add((law, art))
    return out


def items(gist):
    """판결요지를 항목으로 나눈다. 일반 법리가 아닌 항목·문장은 뺀다."""
    t = clean(gist).strip()
    if not t:
        return []
    if re.search(r"\[\d+\]", t):
        parts = re.split(r"(?:^|\n)\s*(?=\[\d+\])", t)
    elif re.match(r"\s*가\.", t):
        parts = re.split(r"(?:(?<=\n)|^)\s*(?=[가-하]\.\s)", t)
    else:
        parts = [t]
    out = []
    for p in parts:
        p = re.sub(r"\s+", " ", CITE.sub("", p)).strip()
        if not p or any(w in p for w in APPLIED):
            continue
        sents = re.split(r"(?<=다\.)\s+", p)
        keep = [s for s in sents if not TITLE.search(s) and not SPECIFIC.search(s)]
        rest = " ".join(keep).strip()
        if len(re.sub(r"^\[\d+\]|^[가-하]\.", "", rest).strip()) >= MIN_ITEM:
            out.append(rest)
    return out


NAMED = re.compile(r"[‘'“\"「『]([^’'”\"」』]{2,100}?조례[^’'”\"」』]{0,30}?안)\s*[’'”\"」』]")


def ordinance_title(text):
    """주문·청구취지에서 따옴표로 든 조례안 제명. 없으면 빈 문자열."""
    m = re.search(r"【주\s*문】(.*?)【이\s*유】", text, re.DOTALL)
    x = NAMED.search(m.group(1) if m else "")
    return re.sub(r"\s", "", x.group(1)) if x and len(x.group(1)) > 4 else ""


def party(text, role):
    m = re.search(rf"【{role}[^】]*】\s*(.*?)(?:\n|【)", text)
    return re.sub(r"\s", "", re.sub(r"\s*\(.*$", "", m.group(1))) if m else ""


def parties(b):
    t = clean(b.get("판례내용"))
    return (party(t, "원\\s*고"), party(t, "피\\s*고"))


def fill(ranked):
    """판례마다 차례로 한 항목씩 통째로 넣는다. (넣은 것, 쓴 글자, 건너뛴 항목 수, 자름)."""
    take = [[] for _ in ranked]
    used, skipped, cut = 0, 0, False
    depth = max((len(r[-1]) for r in ranked), default=0)
    for k in range(depth):
        for n, r in enumerate(ranked):
            its = r[-1]
            if k >= len(its):
                continue
            if used + len(its[k]) <= LIMIT:
                take[n].append(its[k])
                used += len(its[k])
            else:
                skipped += 1
    for n, r in enumerate(ranked):
        room = LIMIT - used
        if not take[n] and room >= MIN_CUT:
            take[n] = [r[-1][0][:room].rstrip() + "…"]
            used += len(take[n][0])
            skipped -= 1
            cut = True
    return take, used, skipped, cut


def main(repo):
    repo = Path(repo)
    store = bronze_store()
    rows = list(
        csv.DictReader(
            (repo / "data/prec/cases.csv").read_text(encoding="utf-8-sig").splitlines()
        )
    )
    body = {}
    for r in rows:
        i = r["판례일련번호"]
        got = store.get(request_key(Request(LAW_API, "prec", {"ID": i})))
        if not got:
            sys.exit(f"{i}: 브론즈에 없다. maat.entry.collect precedent로 먼저 모은다")
        body[i] = got["PrecService"]
    practice = json.loads(
        (repo / "eval/verdict-pilot1/cases.json").read_text(encoding="utf-8")
    )
    practice_ids = {c["id"] for c in practice}
    # 최종 시험 68건과 그 중복 문서를 정한다(pilot1 ruling.py와 같은 규칙).
    seen, twin, decided = {}, {}, []
    for r in sorted(rows, key=lambda r: int(r["판례일련번호"])):
        i = r["판례일련번호"]
        if r["법원"] != "대법원" or "지방자치법" not in r["경로"]:
            continue
        no = body[i].get("사건번호", "").strip()
        if no in seen:
            twin[i] = seen[no]
            continue
        seen[no] = i
        if ruling(clean(body[i].get("판례내용"))) in ("무효", "유효"):
            decided.append(i)
    final = set(decided) - practice_ids
    excluded = final | {i for i, t in twin.items() if t in final}
    pool = sorted((r["판례일련번호"] for r in rows if r["판례일련번호"] not in excluded), key=int)
    if len(final) != 68 or not practice_ids <= set(pool):
        sys.exit(f"최종 시험 {len(final)}건, 후보 {len(pool)}건: 결정 댓글과 다르다")

    out = {
        "규칙": {"상한_자": LIMIT, "판례_수": PICK},
        "후보": pool,
        "최종_시험": sorted(final, key=int),
        "사건": {},
    }
    for c in practice:
        me = body[c["id"]]
        my_date, my_no = me["선고일자"].strip(), me["사건번호"].strip()
        mine = refs(me.get("참조조문"))
        for law in c["상위법"]:
            mine |= refs(re.sub(r"\(시행 \d+\)$", "", law))
        my_title = ordinance_title(clean(me.get("판례내용")))
        my_parties = parties(me)
        cand = []
        for j in pool:
            b = body[j]
            if j == c["id"] or b["사건번호"].strip() == my_no:
                continue
            if not b["선고일자"].strip() < my_date:
                continue
            its = items(b.get("판결요지"))
            if not its:
                continue
            overlap = sorted(mine & refs(b.get("참조조문")))
            cand.append((len(overlap), b["선고일자"].strip(), -int(j), j, overlap, its))
        cand.sort(reverse=True)
        ranked = cand[:PICK]
        take, used, skipped, cut = fill(ranked)
        chosen = []
        for (n, date, _, j, overlap, _its), got in zip(ranked, take, strict=True):
            if not got:
                continue
            title = ordinance_title(clean(body[j].get("판례내용")))
            chosen.append(
                {
                    "id": j,
                    "사건번호": body[j]["사건번호"].strip(),
                    "선고일": date,
                    "겹친_조문": [" ".join(x) for x in overlap],
                    "같은_당사자": parties(body[j]) == my_parties,
                    "같은_조례": bool(title) and title == my_title,
                    "항목": got,
                }
            )
        out["사건"][c["id"]] = {
            "선고일": my_date,
            "먼저_선고된_후보": len(cand),
            "넣은_판례": len(chosen),
            "글자": used,
            "건너뛴_항목": skipped,
            "잘림": cut,
            "판단_기준": chosen,
        }
    dest = repo / "eval/verdict-pilot2/criteria.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    few = {k: v["넣은_판례"] for k, v in out["사건"].items() if v["넣은_판례"] < PICK}
    print(f"후보 {len(pool)}건, 최종 시험 {len(final)}건, 셋보다 적은 사건 {few}")


if __name__ == "__main__":
    main(*sys.argv[1:])
