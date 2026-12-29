"""원문 모으기 입구(#83).

조례 하나와 거기 걸린 상위법 조문, 또는 판례를 브론즈에 저장한다.

    just secret run uv run --directory backend python -m maat.entry.collect \
        ordinance --mst 2171833 --date 20200101 [--article 제4조 ...]
    just secret run uv run --directory backend python -m maat.entry.collect \
        precedent --id 172734 [--id ...]
    just secret run uv run --directory backend python -m maat.entry.collect \
        opinions [--interval 1.2]
    just secret run uv run --directory backend python -m maat.entry.collect \
        opinions-stats

같은 요청은 다시 받지 않는다. 판례는 법제처 Open API로 받아 OC 키(LAW_OC)가 든다.
의견제시 사례(#44)는 국민참여입법센터 API로 받아 OC(LAWMAKING_OC)가 든다.
목록을 100건씩 받아 caseSeq를 모으고 상세를 하나씩 받는다. 요청 사이는
--interval초(1초 이상) 쉰다. 끊겨도 다시 돌리면 받은 것은 브론즈에서 다시 읽고
남은 것만 받는다. 오류, 403, 느린 응답에서 멈춘다. 끝나면 브론즈의 의견제시 행에
OC가 남았는지 세어 수만 적는다.
받은 원문은 학습에만 쓰고 시험의 정답으로 쓰지 않는다(ADR-0011).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import date
from typing import Any

from maat import wiring
from maat.core.bronze import (
    LAWMAKING,
    Request,
    SourceError,
    Unavailable,
    collect_ordinance,
    collect_precedent,
    fetch_once,
)

PAGE_SIZE = 100
DETAIL_FIELDS = ("caseNo", "caseNm", "reqOrgNm", "reqOrgAsndofiNm", "cdtDt")
CONTENT_KINDS = ("질의요지", "의견", "이유")


def _tag(text: str, name: str) -> str:
    m = re.search(
        rf"<{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", text, re.S
    )
    return m.group(1).strip() if m else ""


def oc_left(store: Any, oc: str) -> int:
    """브론즈의 의견제시 행 가운데 OC 값이나 OC 인자가 남은 행 수."""
    n = 0
    for op in ("list", "detail"):
        for args, resp in store.responses(LAWMAKING, op):
            text = json.dumps([args, resp], ensure_ascii=False)
            n += int((bool(oc) and oc in text) or "OC=" in text)
    return n


def opinions(source: Any, store: Any, interval: float) -> dict[str, Any]:
    """의견제시 사례 목록과 상세를 모두 받는다. 막히면 멈추고 한 데까지 돌려준다."""
    if interval < 1.0:
        raise SystemExit("--interval은 1초 이상이다")
    today = date.today().strftime("%Y%m%d")
    out: dict[str, Any] = {"새로 받음": 0, "다시 씀": 0}

    def get(req: Request) -> str:
        resp, fresh = fetch_once(source, store, req)
        out["새로 받음" if fresh else "다시 씀"] += 1
        if fresh:
            time.sleep(interval)
        return str(resp["본문"])

    def page(n: int) -> str:
        args = {"pageIndex": str(n), "pageSize": str(PAGE_SIZE), "받은날": today}
        return get(Request(LAWMAKING, "list", args))

    seqs: list[str] = []
    try:
        first = page(1)
        total = int(_tag(first, "totalCnt") or 0)
        out["목록_전체"] = total
        pages = [first] + [page(n) for n in range(2, math.ceil(total / PAGE_SIZE) + 1)]
        for t in pages:
            seqs += re.findall(r"<caseSeq>(\d+)</caseSeq>", t)
        out["목록에서_읽은_caseSeq"] = len(seqs)
        seqs = list(dict.fromkeys(seqs))
        out["겹치지_않는_caseSeq"] = len(seqs)
        for i, seq in enumerate(seqs, 1):
            get(Request(LAWMAKING, "detail", {"caseSeq": seq}))
            if i % 200 == 0:
                print(f"상세 {i}/{len(seqs)}", file=sys.stderr, flush=True)
        out["상세"] = len(seqs)
    except (SourceError, Unavailable) as exc:
        out["멈춤"] = str(exc)
    out["OC가_남은_행"] = oc_left(store, os.environ.get("LAWMAKING_OC", ""))
    return out


def opinion_stats(store: Any) -> dict[str, Any]:
    """받은 상세의 건수, 연도별 수, 칸마다 빈 비율. 원문은 내지 않는다."""
    rows = [str(r["본문"]) for _a, r in store.responses(LAWMAKING, "detail")]
    years: Counter[str] = Counter()
    empty: Counter[str] = Counter()
    for t in rows:
        y = re.match(r"\s*(\d{4})", _tag(t, "cdtDt"))
        years[y.group(1) if y else "날짜 없음"] += 1
        for f in DETAIL_FIELDS:
            empty[f] += not _tag(t, f)
        kinds = {
            _tag(v, "ctsCls"): _tag(v, "cts")
            for v in re.findall(r"<LoLsOrdcasectsVo>(.*?)</LoLsOrdcasectsVo>", t, re.S)
        }
        for k in CONTENT_KINDS:
            empty[k] += not kinds.get(k)
    n = len(rows)
    return {
        "상세_건수": n,
        "연도별": dict(sorted(years.items())),
        "빈_칸_비율": {
            k: round(empty[k] / n, 4) if n else None
            for k in (*DETAIL_FIELDS, *CONTENT_KINDS)
        },
    }


def main(argv: list[str] | None = None) -> int:
    """명령줄 진입점."""
    ap = argparse.ArgumentParser(prog="maat.entry.collect")
    sub = ap.add_subparsers(dest="what", required=True)
    o = sub.add_parser("ordinance", help="조례와 상위법 조문")
    o.add_argument("--mst", required=True, help="자치법규일련번호")
    o.add_argument("--date", required=True, help="기준일 YYYYMMDD")
    o.add_argument("--article", action="append", default=[], help="조례 조(제4조)")
    p = sub.add_parser("precedent", help="판례 본문")
    p.add_argument("--id", action="append", required=True, help="판례일련번호")
    q = sub.add_parser("opinions", help="자치법규 의견제시 사례 전부(#44)")
    q.add_argument("--interval", type=float, default=1.2, help="요청 사이 초(1 이상)")
    sub.add_parser(
        "opinions-stats", help="받은 의견제시 사례의 건수·연도별 수·빈 칸 비율"
    )
    args = ap.parse_args(argv)

    source, store = wiring.sources(), wiring.bronze_store()
    if args.what == "opinions":
        got = opinions(source, store, args.interval)
        print(json.dumps(got, ensure_ascii=False, indent=1))
        return 1 if "멈춤" in got or got["OC가_남은_행"] else 0
    if args.what == "opinions-stats":
        print(json.dumps(opinion_stats(store), ensure_ascii=False, indent=1))
        return 0
    if args.what == "ordinance":
        got = collect_ordinance(source, store, args.mst, args.date, tuple(args.article))
        out = {
            "mst": got.mst,
            "기준일": got.as_of,
            "상위법 조문": [f"{law} {no}" for law, no in got.law_refs],
            "새로 받음": got.fetched,
            "다시 씀": got.reused,
        }
    else:
        fresh = [collect_precedent(source, store, i) for i in args.id]
        out = {"새로 받음": sum(fresh), "다시 씀": len(fresh) - sum(fresh)}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
