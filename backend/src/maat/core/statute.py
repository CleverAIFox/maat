"""조문을 기준일 문안으로 받는 `selection.Articles` 구현(#84).

law-mcp 응답은 브론즈에 한 번만 저장한다.

- 조문: get_law_as_of_date{law_name, no, date}. 「결과: 없음」은 조문 찾지
  못함, 「결과: 시행 전」은 시행 전, 「법령명_주의」(요청한 이름과 다른
  법령을 찾음)는 법령 이름 특정 안 됨으로 본다. 비슷한 이름의 다른 법령을
  그 법령처럼 쓰지 않기 위해서다.
- 조 제목 목록: get_law_as_of_date{law_name, date}의 조문목록(앞 100개).
  잘렸으면 get_article_list{mst, ef_yd, offset}로 나머지를 받는다.
- 출처 오류(SourceError)와 장애(Unavailable)도 Missing으로 바꿔 미수집에 까닭을 남긴다.
"""

from __future__ import annotations

from typing import Any

from maat.core.bronze import (
    LAW_MCP,
    NotFound,
    Request,
    SourceError,
    Unavailable,
    fetch_once,
    payload,
)
from maat.core.ports import BronzeStore, Source
from maat.core.selection import Article, Missing, Ref, kind_of


def article_text(raw: dict[str, Any]) -> str:
    """조문_원문을 한 덩어리 글로 편다(본문, 항, 호, 목)."""
    lines = [raw.get("본문") or raw.get("내용") or ""]
    for p in raw.get("항") or []:
        lines.append(p.get("내용", ""))
        for h in p.get("호") or []:
            lines.append(h.get("내용", ""))
            for m in h.get("목") or []:
                lines.append(m.get("내용", ""))
    for h in raw.get("호") or []:
        lines.append(h.get("내용", ""))
    return "\n".join(x.strip() for x in lines if x and x.strip())


class LawArticles:
    """law-mcp 조문을 브론즈를 거쳐 받는다."""

    def __init__(self, source: Source, store: BronzeStore) -> None:
        self.source, self.store = source, store

    def _get(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            resp, _ = fetch_once(self.source, self.store, Request(LAW_MCP, op, args))
        except NotFound as e:
            raise Missing("조문 찾지 못함") from e
        except Unavailable as e:
            raise Missing("받지 못함(장애)") from e
        except SourceError as e:
            raise Missing(f"받지 못함({e})") from e
        return payload(resp)

    def article(self, law: str, no: str, as_of: str) -> Article:
        """법령 law의 조 no를 기준일 as_of의 시행본으로 준다."""
        p = self._get("get_law_as_of_date", {"law_name": law, "no": no, "date": as_of})
        if p.get("법령명_주의"):
            raise Missing(f"법령 이름 특정 안 됨(찾은 법령: {p.get('법령명', '?')})")
        if p.get("결과") == "시행 전":
            raise Missing("기준일에 시행 전")
        if p.get("결과") == "없음" or not p.get("조문_원문"):
            raise Missing("조문 찾지 못함")
        raw = p["조문_원문"]
        names = tuple(sorted({x for x in (p.get("법령명"), p.get("당시_법령명")) if x}))
        ver = (p.get("적용버전") or {}).get("시행일자", "")
        return Article(
            Ref(law, raw.get("조문") or no),
            raw.get("제목", ""),
            article_text(raw),
            kind_of(p.get("법령명") or law),
            ver,
            names,
        )

    def titles(self, law: str, as_of: str) -> dict[str, str]:
        """기준일 시행본의 {조 제목: 조 번호}."""
        p = self._get("get_law_as_of_date", {"law_name": law, "date": as_of})
        if p.get("법령명_주의"):
            raise Missing("법령 이름 특정 안 됨")
        rows = list(p.get("조문목록") or [])
        if p.get("조문목록_잘림"):
            ver = p.get("적용버전") or {}
            total = int(p.get("조문수") or 0)
            while len(rows) < total:
                q = self._get(
                    "get_article_list",
                    {
                        "mst": ver.get("mst"),
                        "ef_yd": ver.get("ef_yd"),
                        "offset": len(rows),
                    },
                )
                more = q.get("조문목록") or q.get("조문") or []
                if not more:
                    break
                rows += more
        out: dict[str, str] = {}
        for r in rows:
            t, no = r.get("제목", ""), r.get("조문", "")
            if t and no and t not in out:
                out[t] = no
        return out
