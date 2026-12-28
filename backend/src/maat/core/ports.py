"""core가 바깥을 아는 길(ADR-0015 결정 7). 지금은 근거 출처와 브론즈 저장소 둘이다.

판정자와 시계 포트는 쓰는 코드가 생길 때 더한다.
"""

from __future__ import annotations

from typing import Any, Protocol

from maat.core.bronze import Request


class Source(Protocol):
    """근거 출처. law-mcp와 법제처 Open API가 구현한다."""

    def fetch(self, req: Request) -> dict[str, Any]:
        """요청 하나를 보내 원응답을 돌려준다.

        Args:
            req: 보낼 요청.

        Returns:
            원응답. OC 키 같은 비밀값은 이미 지운 것이다.

        Raises:
            maat.adapters.call.TransientError: 다시 해 볼 만한 일시 오류.
            maat.core.bronze.SourceError: 다시 해도 안 되는 오류
                (없는 조례, 인증 실패 등).
        """
        ...


class BronzeStore(Protocol):
    """브론즈(원응답) 저장소. 요청 키 하나에 한 줄만 둔다."""

    def get(self, key: str) -> dict[str, Any] | None:
        """저장한 원응답을 돌려준다. 없으면 None."""
        ...

    def put(self, req: Request, key: str, response: dict[str, Any]) -> bool:
        """원응답을 저장한다.

        Args:
            req: 보낸 요청.
            key: request_key(req).
            response: 원응답.

        Returns:
            새로 저장했으면 참, 같은 키가 이미 있어 그대로 뒀으면 거짓.
        """
        ...
