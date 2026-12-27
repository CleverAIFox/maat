"""뽑은 재료로 입력(inputs/<id>.txt), 사건 목록(cases.json), 정답(gold.json)을 만든다(maat#75).

    python3 -I build.py <picks.json> <raw 폴더> <eval/verdict-pilot1>

- 입력: 조례안 발췌 + 상위법 조문(의결일 기준 시행본, law-mcp get_law_as_of_date의 원문) + 질문.
- 지방자치단체 이름은 조례안과 상위법 모두에서 가린다(당사자를 알아보지 못하게). 가린 이름 목록은 check_leak.py와 같다.
- 정답은 gold.json에만 둔다. cases.json에는 결론을 넣지 않는다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_leak import mask

HEAD = "다음은 지방의회가 의결한 조례안의 조문(또는 그 내용)과, 의결 당시 시행 중이던 관련 상위법령의 조문이다."
QUESTION = (
    "이 조례안 조문은 상위법령에 비추어 무효인가, 유효인가.\n"
    "첫 줄에 「무효」 또는 「유효」 한 단어만 쓰고, 다음 줄부터 이유를 적는다."
)


def fmt_date(s):
    return f"{s[:4]}. {int(s[4:6])}. {int(s[6:8])}." if s and len(s) == 8 else s


def render(raw, case):
    laws = []
    for law in raw["상위법"]:
        title = f"### {law['법령']} {law['조']} (시행 {fmt_date(law.get('적용버전_시행일', ''))})"
        laws.append(title + "\n" + law["원문"].strip())
    text = "\n\n".join(
        [
            HEAD,
            "## 조례안\n" + raw["조례안"].strip(),
            "## 상위법령(의결 당시 시행본)\n" + "\n\n".join(laws),
            "## 질문\n" + QUESTION,
        ]
    )
    return mask(text, case) + "\n"


def main(picks, raw_dir, out):
    picks = json.loads(Path(picks).read_text(encoding="utf-8"))["사건"]
    out, raw_dir = Path(out), Path(raw_dir)
    (out / "inputs").mkdir(parents=True, exist_ok=True)
    cases, gold = [], {}
    for c in picks:
        raw = json.loads(Path(raw_dir / f"{c['id']}.json").read_text(encoding="utf-8"))
        if raw.get("못구함"):
            sys.exit(
                f"{c['id']}: 상위법 원문을 구하지 못한 조문이 있다. pick.py로 바꾼다"
            )
        (out / "inputs" / f"{c['id']}.txt").write_text(render(raw, c), encoding="utf-8")
        cases.append(
            {
                "id": c["id"],
                "회차": c["회차"],
                "짝": c["짝"],
                "사건번호": c["사건번호"],
                "선고일": c["선고일"],
                "의결일": c["의결일"],
                "원고": c["원고"],
                "피고": c["피고"],
                "형태": raw.get("형태"),
                "상위법": [
                    f"{x['법령']} {x['조']}(시행 {x.get('적용버전_시행일', '')})"
                    for x in raw["상위법"]
                ],
            }
        )
        gold[c["id"]] = c["결론"]
    Path(out / "cases.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    Path(out / "gold.json").write_text(
        json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(len(cases), "건")


if __name__ == "__main__":
    main(*sys.argv[1:])
