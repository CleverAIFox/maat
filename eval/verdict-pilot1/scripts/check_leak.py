"""입력에 판결의 결론, 사건번호, 선고일, 당사자가 남았는지 기계로 검사한다(maat#75).

    python3 -I check_leak.py <eval/verdict-pilot1> <maat 저장소>

하나라도 걸리면 끝 코드 1. 검사하는 것:
1. 사건번호(「96추84」 꼴 전부)와 그 사건의 선고일(세 가지 표기).
2. 당사자: 원고·피고 이름 전체, 그리고 그 이름에 든 지방자치단체 이름(「인천광역시」, 「남동구」 등).
   이 사건 당사자가 아니어도 시·도 이름은 모두 걸린다(build.py가 가린다).
3. 조례안 부분의 결론·판단 말(WORDS)과 법원 말투(COURT: 「재의결」, 「판단하건대」, 「소를 각하」, 「볼 수 없」 등).
   「재의」는 「문화재의」에도 들어 있어 「재의결」, 「재의 요구」 꼴로만 찾는다.
   「판단」, 「각하」 같은 낱말은 조례안 문구에도 나오므로(「판단되는 지역」, 「매각하는」) 말투로만 찾는다.
4. 조례안 부분과 판결의 판시사항·주문(청구취지 포함)·판결요지가 띄어쓰기를 빼고 20자 이상 똑같이 겹치고,
   그 겹친 구간에 판단 말(EVAL: 위 WORDS와 「사례」, 「허용되」, 「침해」 등)이 든 곳.
   판시사항·판결요지·주문은 조례 제명과 조례 내용을 늘 되풀이하므로, 판단 말이 든 구간만 건다.
   그래서 결론 말이 없는 쟁점 문장(예: 「지방자치단체의 사무가 특정인을 위한 사무인지」)은 걸리지 않는다(한계).
   당사자 가운데 장관 같은 국가기관은 상위법 문구에 늘 나오므로 조례안 부분에서만 찾는다.
5. 질문이 한 번만 있는지.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SIDO = [
    "서울특별시",
    "부산광역시",
    "대구광역시",
    "인천광역시",
    "광주광역시",
    "대전광역시",
    "울산광역시",
    "세종특별자치시",
    "경기도",
    "강원도",
    "강원특별자치도",
    "충청북도",
    "충청남도",
    "전라북도",
    "전북특별자치도",
    "전라남도",
    "경상북도",
    "경상남도",
    "제주특별자치도",
    "제주도",
    "대구직할시",
    "인천직할시",
    "광주직할시",
    "대전직할시",
    "부산직할시",
]
SIDO_MASK = {
    "특별시": "○○특별시",
    "광역시": "○○광역시",
    "직할시": "○○직할시",
    "특별자치시": "○○특별자치시",
    "특별자치도": "○○특별자치도",
    "도": "○○도",
}
SUFFIX = re.compile(r"(교육감|지사|시장|군수|구청장|청장|장관|의회|외\s*\d+인)$")
WORDS = [
    "무효",
    "유효",
    "위법",
    "적법",
    "위반",
    "위배",
    "기각",
    "효력이 없",
    "이유 없",
    "이유 있",
    "(소극)",
    "(적극)",
    "할 것이",
    "보아야",
    "주장",
    "원고",
    "피고",
    "법원",
    "판결",
]
# 낱말이 조례안 문구에도 흔한 것은 법원의 말투로만 찾는다(「판단되는 지역」, 「매각하는」은 조례안 문구다).
COURT = [
    r"재의(?:결|\s*요구|를|의\s*요구)",
    r"판단하건대",
    r"판단한다",
    r"판단컨대",
    r"라고\s*판단",
    r"판단된다\s*할",
    r"(?<!매)각하(?:한다|하였|하고|하기로)",
    r"소를\s*각하",
    r"볼\s*수\s*없",
    r"할\s*수\s*없다\s*할",
    r"인정할\s*수\s*없",
]
# 판결과 겹친 구간이 이런 말을 품으면 판단이 샌 것으로 본다. 조례안 제명이나 조례 문구만 겹친 것은 걸지 않는다.
EVAL = WORDS + [
    "인지 여부",
    "한지 여부",
    "사례",
    "허용되",
    "아니한다고",
    "한다고 할",
    "볼 수",
    "할 수 없다고",
    "어긋",
    "벗어",
    "침해",
]
CASE_NO = re.compile(r"\d{2,4}\s*추\s*\d+")
QUESTION = "이 조례안 조문은 상위법령에 비추어 무효인가, 유효인가."


def places(case):
    """원고·피고 이름에서 지방자치단체 이름을 뽑는다. 「서울특별시 서초구청장」 → 서울특별시, 서초구."""
    out = set()
    for who in (case["원고"], case["피고"]):
        for tok in who.split():
            tok = SUFFIX.sub("", tok)
            if (
                re.search(
                    r"(특별시|광역시|직할시|특별자치시|특별자치도|도|시|군|구)$", tok
                )
                and len(tok) >= 2
            ):
                out.add(tok)
            elif tok:
                # 「서초구청장」→「서초」+구, 「순천시장」→「순천」+시
                m = re.match(
                    r"(.+?)(시|군|구)(청장|장|수|의회)?$", who.replace(" ", "")
                )
                if m:
                    out.add(m.group(1) + m.group(2))
        flat = SUFFIX.sub("", who.replace(" ", ""))
        m = re.match(
            r"(.+?(?:특별시|광역시|직할시|특별자치시|특별자치도|도))?(.+?(?:시|군|구))?$",
            flat,
        )
        if m:
            out.update(x for x in m.groups() if x)
    out = {p for p in out if p not in ("도", "시", "군", "구") and not p.endswith("부")}
    # 「서울특별시중구」처럼 시·도와 붙은 것은 따로 든 두 이름으로 충분하다.
    return {p for p in out if not any(p != s and p.startswith(s) for s in SIDO)}


def pattern(n):
    """이름을 찾는 정규식. 띄어쓰기를 무시한다. 줄기가 한 글자인 이름(중구, 동구)은 낱말 첫머리이거나
    시·도 이름 바로 뒤일 때만 잡는다(「활동구역」의 「동구」를 잡지 않게)."""
    body = r"\s?".join(map(re.escape, n))
    if len(n) <= 2:
        after = "|".join(
            f"(?<={x})"
            for y in ("특별시", "광역시", "직할시", "○○도")
            for x in (y, y + " ")
        )
        return rf"(?:{after}|(?<![가-힣]))" + body
    return body


def mask(text, case):
    """시·도 이름 전부와 이 사건 당사자의 시·군·구 이름을 ○○로 가린다. 긴 이름부터."""
    names = set(SIDO) | places(case)
    for n in sorted(names, key=len, reverse=True):
        kind = next(
            (k for k in sorted(SIDO_MASK, key=len, reverse=True) if n.endswith(k)), None
        )
        if n in SIDO:
            rep = SIDO_MASK[kind]
        else:
            rep = "○○" + n[-1]
        text = re.sub(pattern(n), rep, text)
    return text


def nospace(s):
    return re.sub(r"\s+", "", s or "")


def clean(s):
    s = re.sub(r"<br\s*/?>", "\n", s or "")
    return re.sub(r"<[^>]+>", "", s)


def check(text, case, body):
    hits = []
    flat = nospace(text)
    for m in CASE_NO.finditer(text):
        hits.append(f"사건번호 꼴: {m.group(0)}")
    d = case["선고일"]
    for f in (d, f"{d[:4]}-{d[4:6]}-{d[6:]}", f"{d[:4]}.{int(d[4:6])}.{int(d[6:])}."):
        if nospace(f) in flat:
            hits.append(f"선고일: {f}")
    part = (
        text.split("## 조례안", 1)[1].split("## 상위법령", 1)[0]
        if "## 조례안" in text
        else text
    )
    for who in (case["원고"], case["피고"]):
        # 장관 같은 국가기관 이름은 상위법 문구에 늘 나오므로 조례안 부분에서만 찾는다.
        where = part if not places({"원고": who, "피고": ""}) else text
        if nospace(who) and nospace(who) in nospace(where):
            hits.append(f"당사자: {who}")
    for p in places(case) | set(SIDO):
        m = re.search(pattern(p), text)
        if m:
            hits.append(
                f"지방자치단체 이름: {p} …{text[max(0, m.start() - 15) : m.end() + 15]}…"
            )
    for w in WORDS:
        if w in part:
            i = part.index(w)
            hits.append(
                f"조례안 부분의 결론·판단 말 「{w}」: …{part[max(0, i - 20) : i + 20]}…"
            )
    for rx in COURT:
        m = re.search(rx, part)
        if m:
            hits.append(
                f"조례안 부분의 법원 말투 「{m.group(0)}」: …{part[max(0, m.start() - 20) : m.end() + 20]}…"
            )
    pf = nospace(part)
    src = (
        nospace(clean(body.get("판시사항")))
        + "|"
        + nospace(clean(body.get("판결요지")))
    )
    m = re.search(
        r"【주\s*문】(.*?)【이\s*유】", clean(body.get("판례내용")), re.DOTALL
    )
    src += "|" + nospace(m.group(1) if m else "")
    i = 0
    while i < len(pf) - 19:
        if pf[i : i + 20] in src:
            j = i + 20
            while j < len(pf) and pf[i : j + 1] in src:
                j += 1
            run = pf[i:j]
            bad = [w for w in EVAL if nospace(w) in run]
            if bad:
                hits.append(
                    f"판시사항·판결요지·주문과 겹친 구간에 판단 말 {bad}: {run[:60]}"
                )
            i = j
        else:
            i += 1
    if text.count(QUESTION) != 1:
        hits.append("질문이 한 번이 아님")
    return hits


def main(out, repo):
    out, repo = Path(out), Path(repo)
    cases = json.loads(Path(out / "cases.json").read_text(encoding="utf-8"))
    bad = 0
    for c in cases:
        meta = c
        text = (out / "inputs" / f"{c['id']}.txt").read_text(encoding="utf-8")
        body = json.loads(
            Path(repo / f"data/prec/bodies/{c['id']}.json").read_text(encoding="utf-8")
        )["PrecService"]
        hits = check(text, meta, body)
        if hits:
            bad += 1
            print(f"{c['id']}: " + " / ".join(hits))
    print(f"걸린 사건 {bad}/{len(cases)}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main(*sys.argv[1:])
