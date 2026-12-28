"""ADR-0015 결정 9: 경계를 어기면 실패한다.

계약은 pyproject.toml의 [tool.importlinter]에 있다. `just check`(pre-commit)는
aind 템플릿이 관리해 여기서 바꾸지 않는다. 그래서 이 시험이 pytest로 돈다
(CI python.yml, `just test`).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_import_contracts_are_kept() -> None:
    exe = Path(sys.executable).parent / "lint-imports"
    out = subprocess.run(
        [str(exe), "--no-cache"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "0 broken" in out.stdout
