"""조례 무효확인 계열 대법원 판결을 모두 받아 저장하고 1차 EDA를 출력한다.

    just prec [폴더]        # 기본 data/prec. 안에서는 just secret run python3 scripts/prec_eda.py <폴더>

인증값은 키체인 항목 law-oc에 두고(secrets.txt), just secret run이 LAW_OC로 넘긴다.

순서: 1 목록 2 링크 제거(OC 키 섞임 방지) 3 본문(받은 건 건너뜀) 4 인사이트 숫자 5 라벨링 표.
저장(<폴더> 안): list.json(목록, 검색어별 합집합), bodies/<판례일련번호>.json(본문),
insights.json(EDA 숫자), cases.csv(라벨링 표).
인증키는 환경 변수로만 받고 파일·출력에 남기지 않는다.
"""

import collections
import csv
import re
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.law.go.kr/DRF"
# 단체장 재의 후 대법원 제소(재의결무효확인)와 주무부장관·시도지사 제소(의결무효확인), 조례 자체 무효확인
QUERIES = ["조례안재의결무효확인", "조례안의결무효확인", "조례무효확인"]

# 1차 분류: 판시사항·판결요지에 나오는 표현 → 우리 유형 코드(조례 제정 범위 노트). 확정이 아니라 후보다.
CODE_HINTS = {
    "A1 상위법령 위반": ["법령에 위반", "법령에 위배", "상위법령", "법률에 위반", "모순·저촉", "저촉"],
    "B1 위임 없는 권리제한": ["법률의 위임", "법률유보", "권리를 제한", "의무를 부과", "벌칙"],
    "B2 위임 범위 일탈": ["위임의 범위", "위임한계", "위임 범위", "위임을 벗어"],
    "C1 소관사무 밖": ["국가사무", "기관위임사무", "자치사무가 아닌", "소관 사무"],
    "C2 권한 침해": ["권한을 침해", "고유권한", "집행기관", "인사권", "견제"],
    "D 법의 일반원칙": ["평등", "비례", "신뢰보호", "명확성", "적법절차"],
    "F1 절차": ["절차", "의결정족수", "공포"],
}


def scrub(obj):
    """응답에 섞여 오는 상세 링크(OC 인증키가 들어 있음)를 지운다. 저장 전에 항상 거친다."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if "링크" not in k and not (isinstance(v, str) and "OC=" in v)}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def scrub_existing() -> None:
    """예전 판이 저장한 파일에서도 링크를 지운다."""
    for f in [Path("list.json"), *Path("bodies").glob("*.json")]:
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8"))
            clean = scrub(data)
            if clean != data:
                f.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"링크 제거: {f}")


def hide(text: str, params: dict[str, str]) -> str:
    """출력할 글에서 OC 인증값을 가린다."""
    oc = params.get("OC")
    return text.replace(oc, "***") if oc else text


def get(path: str, params: dict[str, str]) -> dict:
    """법제처 API GET. 일시적 실패는 지수 백오프와 지터로 최대 3번 다시 시도한다.

    오류 글은 OC 인증값을 가려 내보낸다.
    """
    url = f"{BASE}/{path}?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=10) as res:
                text = res.read().decode("utf-8")
            data = json.loads(text)
            if "result" in data and "msg" in data:
                sys.exit(hide(f"API 오류: {data['result']} {data['msg']}", params))
            return data
        except json.JSONDecodeError:
            sys.exit(hide("JSON이 아닌 응답(미신청 항목이거나 인증 문제): " + text[:200], params))
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 3:
                sys.exit(hide(f"요청 실패: {exc}", params))
            time.sleep(random.uniform(0, min(30, 2**attempt)))
            print(hide(f"재시도 {attempt + 1}: {exc}", params), file=sys.stderr)
    raise RuntimeError("도달하지 않음")


def main() -> None:
    """<폴더>(기본 현재 폴더)에서 받고 저장한다."""
    os.chdir(sys.argv[1] if len(sys.argv) > 1 else ".")
    scrub_existing()
    oc = os.environ.get("LAW_OC")
    if not oc:
        sys.exit("LAW_OC 환경 변수가 없다.")
    rows, seen = [], set()
    for query in QUERIES:
        page, got = 1, []
        while True:
            listing = get(
                "lawSearch.do",
                {"OC": oc, "target": "prec", "type": "JSON", "search": "1", "display": "100", "page": str(page), "query": query},
            )["PrecSearch"]
            prec = listing.get("prec") or []
            got += prec if isinstance(prec, list) else [prec]
            if len(got) >= int(listing["totalCnt"]) or not prec:
                break
            page += 1
        new = [r for r in got if str(r.get("판례일련번호")) not in seen]
        seen.update(str(r.get("판례일련번호")) for r in new)
        for r in new:
            r["검색어"] = query
        rows += new
        print(f"목록 {query}: {len(got)}건, 새로 더한 것 {len(new)}건")
    rows = scrub(rows)
    Path("list.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    dup = [k for k, n in collections.Counter(r.get("사건번호") for r in rows).items() if n > 1]
    print(f"합계 {len(rows)}건 (일련번호 기준). 사건번호가 겹치는 것: {dup}")

    out = Path("bodies")
    out.mkdir(exist_ok=True)
    for i, row in enumerate(rows, 1):
        pid = str(row.get("판례일련번호"))
        path = out / f"{pid}.json"
        if path.exists():
            continue
        body = get("lawService.do", {"OC": oc, "target": "prec", "type": "JSON", "ID": pid})
        path.write_text(json.dumps(scrub(body), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"본문 {i}/{len(rows)} {row.get('사건번호')}")
        time.sleep(0.5)

    want = {str(r.get("판례일련번호")) for r in rows}
    bodies = [json.loads((out / f"{pid}.json").read_text(encoding="utf-8")).get("PrecService", {}) for pid in sorted(want)]
    print(f"\n본문 받은 수: {len(bodies)}")
    print("연도:", sorted(collections.Counter(r.get("선고일자", "")[:4] for r in rows).items()))
    print("법원:", dict(collections.Counter(r.get("법원명") for r in rows)))

    missing = collections.Counter()
    hits = collections.Counter()
    none = []
    for b in bodies:
        for key in ("판시사항", "판결요지", "참조조문", "판례내용"):
            if not (b.get(key) or "").strip():
                missing[key] += 1
        # 판결요지가 빈 판결(123건 중 40건, 2026-12-27)은 판례내용 앞 3,000자(이유 첫머리)로 대신 본다
        text = (b.get("판시사항") or "") + (b.get("판결요지") or "") or ""
        if not (b.get("판결요지") or "").strip():
            text += re.sub(r"<[^>]+>", " ", b.get("판례내용") or "")[:3000]
        found = [code for code, words in CODE_HINTS.items() if any(w in text for w in words)]
        hits.update(found)
        b["_후보"] = found
        if not found:
            none.append(b.get("사건번호"))
    print("비어 있는 필드:", dict(missing))
    print("\n유형 코드 후보(판시사항·판결요지 표현 기준, 한 판결에 여러 개 가능):")
    for code, n in hits.most_common():
        print(f"  {code}: {n}")
    print(f"  어느 표현에도 안 걸림: {len(none)}건 {none[:10]}")
    refs = collections.Counter()
    # 「가.」「가.나.」 같은 판시사항 번호를 법령 이름에서 뗀다
    mark = re.compile(r"^\s*(?:[가-하]\.\s*)+")
    pat = re.compile(r"\s*(구\s*)?((?!제\d)[^\s(]+(?:\s(?!제\d)[^\s(]+)*?)\s*(\([^)]*\))?\s*제\d")
    for b in bodies:
        names, prev = set(), ""  # 한 판결 안에서 같은 법령은 한 번만 센다
        raw = re.sub(r"\[\d+\]", "/", (b.get("참조조문") or "").replace("<br/>", "/"))
        for part in re.split(r"[/,]", raw):
            m = pat.match(mark.sub("", part))
            if not m:
                continue
            name = m.group(2).replace(" ", "")
            if name.startswith(("같은법", "동법")):  # 앞에 나온 법령을 가리킨다
                name = prev.removesuffix("시행령").removesuffix("시행규칙") + name[3 if name.startswith("같은법") else 2:]
            else:
                prev = name
            names.add(("구 " if m.group(1) else "") + name)
        refs.update(names)
    print("\n참조 법령 상위 20(판결 수 기준):")
    for name, n in refs.most_common(20):
        print(f"  {n:3d} {name}")

    insights = {
        "판결 수": len(rows),
        "본문 수": len(bodies),
        "사건번호가 겹치는 것": dup,
        "연도": dict(sorted(collections.Counter(r.get("선고일자", "")[:4] for r in rows).items())),
        "법원": dict(collections.Counter(r.get("법원명") for r in rows)),
        "경로": dict(collections.Counter(
            "지방자치법 소송(대법원 단심)" if "추" in (b.get("사건번호") or "") else "항고소송" for b in bodies)),
        "비어 있는 필드": dict(missing),
        "유형 코드 후보": dict(hits.most_common()),
        "어느 표현에도 안 걸림": len(none),
        "참조 법령 상위 20": dict(refs.most_common(20)),
    }
    Path("insights.json").write_text(json.dumps(insights, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n인사이트 숫자: insights.json")

    # 금 기준(gold set) 라벨링용 표: label 열은 사람이 채운다
    with open("cases.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["판례일련번호", "사건번호", "선고일자", "법원", "경로", "검색어", "판시사항", "후보코드", "label", "메모"])
        by_id = {str(r.get("판례일련번호")): r for r in rows}
        for b in bodies:
            pid = str(b.get("판례정보일련번호") or b.get("판례일련번호") or "")
            r = by_id.get(pid, {})
            no = b.get("사건번호") or ""
            route = "지방자치법 소송(대법원 단심)" if "추" in no else "항고소송"
            w.writerow([pid, no, b.get("선고일자"), b.get("법원명"), route, r.get("검색어", ""),
                        re.sub(r"<[^>]+>", " ", b.get("판시사항") or "").strip(), " ".join(c.split()[0] for c in b["_후보"]), "", ""])
    print("\n라벨링 표: cases.csv (엑셀·Numbers로 열림)")


if __name__ == "__main__":
    main()
