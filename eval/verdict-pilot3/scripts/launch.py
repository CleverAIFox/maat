"""세 번째 시험을 launchd 사용자 에이전트로 띄운다. 맥이 잠들었다 깨거나 다시 켜져도 이어 돈다.

    python3 -I launch.py start <bench> --max-tokens N            # 실제(키는 키체인 groq-api-key)
    python3 -I launch.py start <bench> --max-tokens N --fake URL # 가짜 서버로
    python3 -I launch.py status <bench>
    python3 -I launch.py stop <bench>                             # 에이전트를 내린다(다시 start하면 잇는다)

- ~/Library/LaunchAgents/<label>.plist를 쓰고 `launchctl bootstrap gui/<uid>`로 올린다.
  RunAtLoad(로그인하면 띄움)와 KeepAlive SuccessfulExit=false(0이 아닌 값으로 끝나거나 죽으면 다시 띄움).
- 실제 실행은 `scripts/keychain.py run`(= just secret run)으로 감싸 GROQ_API_KEY를 넘긴다. plist에 키는 없다.
- 다 끝나거나(DONE) 멈춤(FATAL)이면 run.py가 0으로 끝나 launchd가 다시 띄우지 않는다. 그 뒤 stop으로 내린다.
- 맥이 꺼진 동안은 돌지 않는다. 다시 켜고 로그인하면 이어 간다.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DATA = HERE.parent
AGENTS = Path.home() / "Library" / "LaunchAgents"


def label(bench: Path) -> str:
    return "local.maat.verdict-pilot3" + ("" if bench.name == "verdict-pilot3" else f".{bench.name}")


def plist_path(bench: Path) -> Path:
    return AGENTS / f"{label(bench)}.plist"


def domain() -> str:
    return f"gui/{os.getuid()}"


def start(bench: Path, max_tokens: str, fake: str | None) -> int:
    bench.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    run = [py, "-I", str(HERE / "run.py"), str(DATA), str(bench), "--max-tokens", max_tokens]
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "ko_KR.UTF-8"}
    if fake:
        args = run + ["--base-url", fake]
        env["GROQ_API_KEY"] = "fake"
    else:
        args = [py, "-I", str(REPO / "scripts" / "keychain.py"), "run"] + run
    pl = {
        "Label": label(bench),
        "ProgramArguments": args,
        "WorkingDirectory": str(REPO),
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 60,
        "ProcessType": "Background",
        "StandardOutPath": str(bench / "launchd.log"),
        "StandardErrorPath": str(bench / "launchd.log"),
    }
    AGENTS.mkdir(parents=True, exist_ok=True)
    p = plist_path(bench)
    if p.exists():
        subprocess.run(["launchctl", "bootout", f"{domain()}/{label(bench)}"], capture_output=True)
    with p.open("wb") as f:
        plistlib.dump(pl, f)
    r = subprocess.run(["launchctl", "bootstrap", domain(), str(p)], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"launchctl bootstrap 실패: {r.stderr.strip()}")
        return 1
    print(f"띄움: {label(bench)} ({p})")
    print(f"진행률: cat {bench}/progress.txt")
    print(f"끝난 회차: wc -l {bench}/results.jsonl  (본 시험 240 + 외움 확인 80 = 320)")
    print(f"멈추기: python3 -I {HERE / 'launch.py'} stop {bench}")
    return 0


def status(bench: Path) -> int:
    r = subprocess.run(["launchctl", "print", f"{domain()}/{label(bench)}"], capture_output=True, text=True)
    if r.returncode != 0:
        print("에이전트가 올라 있지 않다.")
    else:
        keep = [x.strip() for x in r.stdout.splitlines() if x.strip().startswith(("state =", "pid =", "runs =", "last exit code"))]
        print("\n".join(keep))
    for name in ("progress.txt", "DONE", "FATAL"):
        f = bench / name
        if f.exists():
            print(f"{name}: {f.read_text(encoding='utf-8').strip()}")
    res = bench / "results.jsonl"
    if res.exists():
        print(f"끝난 회차: {sum(1 for x in res.read_text(encoding='utf-8').splitlines() if x.strip())}/320")
    return 0


def stop(bench: Path) -> int:
    r = subprocess.run(["launchctl", "bootout", f"{domain()}/{label(bench)}"], capture_output=True, text=True)
    p = plist_path(bench)
    if p.exists():
        p.unlink()
    print("내림" if r.returncode == 0 else f"올라 있지 않았다({r.stderr.strip()})")
    return 0


def main(argv):
    if len(argv) < 2 or argv[0] not in ("start", "status", "stop"):
        print(__doc__)
        return 2
    cmd, bench = argv[0], Path(argv[1]).resolve()
    rest = argv[2:]
    if cmd == "start":
        if "--max-tokens" not in rest:
            print("--max-tokens가 없다.")
            return 2
        fake = rest[rest.index("--fake") + 1] if "--fake" in rest else None
        return start(bench, rest[rest.index("--max-tokens") + 1], fake)
    return status(bench) if cmd == "status" else stop(bench)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
