"""law-mcp(법제처 OPEN LAW MCP)를 부르는 근거 출처(ADR-0005 결정 1).

LangChain MCP 어댑터로 세션을 열고 도구를 부른다. 원응답은 MCP CallToolResult를 JSON으로
바꾼 것이다. law-mcp는 인증키를 받지 않는다. 그래도 응답은 scrub을 거친다.

재시도는 호출 감싸개(adapters/call.py)만 한다(ADR-0013 결정 3). 이 어댑터는 다시 보내지
않고, 일시 오류를 TransientError로 바꿔 올린다.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import anyio
import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp.shared.exceptions import McpError

from maat.adapters.call import TransientError, call
from maat.core.bronze import LAW_MCP, NotFound, Request, SourceError, scrub

URL = "https://www.law.go.kr/lawmcp"
# law-mcp가 「찾지 못했다」(없는 판례 등)에 쓰는 JSON-RPC 오류 번호(2026-12-28 관찰).
NOT_FOUND = -32001
TIMEOUT = timedelta(seconds=60)


def _transient(exc: BaseException) -> bool:
    """예외(묶음 안까지)에 일시 오류가 있는지 본다."""
    if isinstance(exc, BaseExceptionGroup):
        return any(_transient(e) for e in exc.exceptions)
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    if isinstance(exc, (httpx.TransportError, TimeoutError)):
        return True
    if isinstance(exc, (anyio.ClosedResourceError, anyio.BrokenResourceError)):
        # 서버가 연결을 끊은 뒤 쓰기 통로가 닫힘(원인이 끊겨 올라온다)
        return True
    if isinstance(exc, McpError) and exc.error.code != NOT_FOUND:
        # law-mcp가 법제처 쪽 장애를 알리는 오류(「잠시 후 다시 시도할 것」)
        return "다시 시도" in (exc.error.message or "")
    return exc.__cause__ is not None and _transient(exc.__cause__)


def _not_found(exc: BaseException) -> str | None:
    """예외(묶음 안까지)가 law-mcp의 「찾지 못했다」이면 그 글을 돌려준다."""
    if isinstance(exc, BaseExceptionGroup):
        return next((m for e in exc.exceptions if (m := _not_found(e))), None)
    if isinstance(exc, McpError) and exc.error.code == NOT_FOUND:
        return exc.error.message
    return None


class LawMcp:
    """law-mcp 근거 출처."""

    def __init__(self, url: str = URL) -> None:
        self.client = MultiServerMCPClient(
            {"law": {"transport": "streamable_http", "url": url, "timeout": TIMEOUT}}
        )

    async def _call(self, req: Request) -> dict[str, Any]:
        async with self.client.session("law") as session:
            result = await session.call_tool(req.op, dict(req.args))
        return result.model_dump(mode="json", exclude_none=True)

    def _once(self, req: Request) -> dict[str, Any]:
        try:
            return asyncio.run(self._call(req))
        except Exception as exc:
            missing = _not_found(exc)
            if missing:
                raise NotFound(f"law-mcp {req.op}: {missing}") from None
            if _transient(exc):
                raise TransientError(f"law-mcp {req.op}: {type(exc).__name__}") from exc
            raise

    def fetch(self, req: Request) -> dict[str, Any]:
        """도구 하나를 불러 원응답을 돌려준다.

        Raises:
            TransientError: 3번 모두 일시 오류일 때.
            SourceError: 도구가 오류(isError)를 돌려줬을 때.
        """
        if req.source != LAW_MCP:
            raise SourceError(f"law-mcp 요청이 아니다: {req.source}")
        response = call(lambda: self._once(req))
        if response.get("isError"):
            raise SourceError(f"law-mcp {req.op}가 오류를 돌려줬다")
        return scrub(response)
