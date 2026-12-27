"""판례 본문에서 결론(주문), 당사자, 의결일을 뽑아 cases.json을 만든다(maat#75).

    python3 -I ruling.py <maat 저장소> <cases.json>

결론: 【주문】(청구취지 앞까지)이 「청구를 기각」이면 유효, 「각하」면 각하, 「효력이 없다」면 무효.
의결일: 주문·청구취지의 「피고가 YYYY. M. D.에 한 … (재)의결」. 상위법 원문의 기준일로 쓴다.
대상: cases.csv의 대법원 지방자치법 소송(항고소송 제외). 같은 사건번호가 두 일련번호로 있으면(같은 문서) 일련번호가 작은 쪽만 남긴다.
"""

import csv
import json
import re
import sys
from pathlib import Path

DATE = r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\."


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


def party(text, role):
    m = re.search(rf"【{role}[^】]*】\s*(.*?)(?:\n|【)", text)
    if not m:
        return ""
    return re.sub(r"\s*\(.*$", "", m.group(1)).strip()


def redecided(text):
    """다툰 (재)의결의 날짜. 먼저 주문·청구취지의 「피고가(의) 1996. 6. 17.에 한(자) … (재)의결」에서,
    없으면 이유에서 「재의결」 바로 앞의 날짜(「같은 해 6. 14.」 포함)를 읽는다."""
    t = re.sub(r"(\d{4})\.(\d)", r"\1. \2", text)
    m = re.search(r"【주\s*문】(.*?)【이\s*유】", t, re.DOTALL)
    head = m.group(1) if m else ""
    d = re.search(r"피고(?:가|의)\s*" + DATE + r"[^。]{0,400}?(?:의결|공포)", head)
    if d:
        return f"{d.group(1)}{int(d.group(2)):02d}{int(d.group(3)):02d}"
    reason = t.split("【이", 1)[1] if "【이" in t else t
    for k in re.finditer(
        r"재의결(?!을?\s*요구)", reason
    ):  # 「재의결을 요구」는 재의 요구라 건너뛴다
        win = reason[max(0, k.start() - 80) : k.start()]
        full = list(re.finditer(DATE, win))
        if full:
            y, mo, da = full[-1].groups()
            return f"{y}{int(mo):02d}{int(da):02d}"
        same = list(re.finditer(r"같은 해\s*(\d{1,2})\.\s*(\d{1,2})\.", win))
        years = re.findall(r"(\d{4})\.\s*\d{1,2}\.\s*\d{1,2}\.", reason[: k.start()])
        if same and years:
            mo, da = same[-1].groups()
            return f"{years[-1]}{int(mo):02d}{int(da):02d}"
    return ""


def main(repo, out):
    repo = Path(repo)
    rows = list(
        csv.DictReader(
            Path(repo / "data/prec/cases.csv")
            .read_text(encoding="utf-8-sig")
            .splitlines()
        )
    )
    seen, cases = {}, []
    for r in sorted(rows, key=lambda r: int(r["판례일련번호"])):
        if r["법원"] != "대법원" or "지방자치법" not in r["경로"]:
            continue
        d = json.loads(
            Path(repo / f"data/prec/bodies/{r['판례일련번호']}.json").read_text(
                encoding="utf-8"
            )
        )["PrecService"]
        text = clean(d.get("판례내용"))
        key = d.get("사건번호", "").strip()
        if key in seen:
            print(f"같은 문서: {r['판례일련번호']} = {seen[key]} (뺌)", file=sys.stderr)
            continue
        seen[key] = r["판례일련번호"]
        cases.append(
            {
                "id": r["판례일련번호"],
                "사건번호": d.get("사건번호", "").strip(),
                "선고일": d.get("선고일자", "").strip(),
                "결론": ruling(text),
                "원고": party(text, "원\\s*고"),
                "피고": party(text, "피\\s*고"),
                "의결일": redecided(text),
                "참조조문": clean(d.get("참조조문")).strip(),
            }
        )
    Path(out).write_text(
        json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    c = {}
    for x in cases:
        c[x["결론"]] = c.get(x["결론"], 0) + 1
    print(
        len(cases),
        c,
        "의결일 없음:",
        sum(1 for x in cases if not x["의결일"]),
        file=sys.stderr,
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
