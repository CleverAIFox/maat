"""두 번째 시험을 따로 띄운다. Claude 세션이 끊겨도 돌고, 맥이 잠들지 않게 막는다(maat#75).

    python3 -I eval/verdict-pilot2/scripts/launch.py .bench/verdict-pilot2            # 실제 실행
    python3 -I eval/verdict-pilot2/scripts/launch.py <폴더> --fake [--fake-delay 0.2]  # 가짜 답으로

- run.py를 `caffeinate -dims`로 감싸 새 세션으로 띄운다. caffeinate는 run.py가 끝날 때까지 잠들기를 막는다:
  -i 쉴 때 잠들기, -m 디스크 잠들기, -s 시스템 잠들기(전원에 꽂혀 있을 때만 듣는다), -d 화면 꺼짐.
- macOS는 전원 없이 덮개를 닫으면 caffeinate가 있어도 잠든다. 그래서 띄우기 전에 전원을 보고,
  배터리면 띄우지 않는다(--allow-battery로 넘길 수 있다). 덮개는 열어 둔다.
- 띄운 뒤 `pmset -g assertions`에서 caffeinate가 잠들기 막기를 쥐고 있는지 확인해 알린다.
- 끊기면(잠듦, 꺼짐, 세션 끊김) 같은 명령을 다시 치면 results.jsonl에 있는 회차는 건너뛰고 이어서 돈다.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def power():
    out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
    return "AC Power" in out, out.strip().splitlines()[0] if out.strip() else "?"


def held(pid):
    """caffeinate가 pid를 위해 쥔 잠들기 막기 이름들. caffeinate는 명령을 제 pid로 실행하고(exec),
    잠들기 막기는 따로 띄운 caffeinate가 「on behalf of … (pid N)」로 쥔다."""
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    lines = out.splitlines()
    names = []
    for k, line in enumerate(lines[1:], 1):
        if "on behalf of" in line and line.rstrip().endswith(f"(pid {pid})"):
            prev = lines[k - 1]
            for name in ("PreventUserIdleSystemSleep", "PreventUserIdleDisplaySleep", "PreventSystemSleep", "PreventDiskIdle"):
                if name in prev:
                    names.append(name)
    return names


def main(bench, *rest):
    bench = Path(bench).resolve()
    bench.mkdir(parents=True, exist_ok=True)
    ac, line = power()
    print(f"전원: {line}")
    if not ac and "--allow-battery" not in rest:
        sys.exit("배터리로 돌고 있다. 전원에 꽂고 다시 띄운다(덮개를 닫으면 잠든다).")
    log = open(bench / "nohup.log", "a", encoding="utf-8")
    cmd = ["caffeinate", "-dims", sys.executable, "-I", str(HERE / "run.py"), str(bench), *rest]
    cmd = [x for x in cmd if x != "--allow-battery"]
    p = subprocess.Popen(
        cmd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    (bench / "launcher.pid").write_text(str(p.pid))
    time.sleep(2)
    if p.poll() is not None:
        sys.exit(f"바로 끝났다(끝 코드 {p.returncode}). {bench / 'nohup.log'}를 본다.")
    names = held(p.pid)
    print(f"띄움: caffeinate pid {p.pid}, 잠들기 막기 {names or '확인 못 함'}")
    print(f"진행률: cat {bench / 'progress.txt'}")
    print(f"끝난 회차: wc -l {bench / 'results.jsonl'}")
    print(f"멈추기: kill {p.pid}  (caffeinate가 run.py를 이 pid로 실행한다. 다시 띄우면 이어서 돈다)")


if __name__ == "__main__":
    main(*sys.argv[1:])
