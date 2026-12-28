"""원문 모으기 입구(#83).

조례 하나와 거기 걸린 상위법 조문, 또는 판례를 브론즈에 저장한다.

    just secret run uv run --directory backend python -m maat.entry.collect \
        ordinance --mst 2171833 --date 20200101 [--article 제4조 ...]
    just secret run uv run --directory backend python -m maat.entry.collect \
        precedent --id 172734 [--id ...]

같은 요청은 다시 받지 않는다. 판례는 법제처 Open API로 받아 OC 키(LAW_OC)가 든다.
"""

from __future__ import annotations

import argparse
import json
import sys

from maat import wiring
from maat.core.bronze import collect_ordinance, collect_precedent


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
    args = ap.parse_args(argv)

    source, store = wiring.sources(), wiring.bronze_store()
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
