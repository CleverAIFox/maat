"""두 번째 시험 실행(maat#75 결정 댓글). 따로 띄우고, 끊기면 같은 명령으로 이어서 돈다.

    python3 -I run.py <.bench/verdict-pilot2>                 # 실제 실행(Ollama)
    python3 -I run.py <폴더> --fake [--fake-delay 0.01]       # 모델 없이 가짜 답으로 끝까지 돌려 본다

띄우기는 launch.py가 한다(잠들기 막기 포함). 이 파일을 바로 띄우면 맥이 잠들 수 있다.

- 설정: 첫 시험의 gemma-off, gptoss-low(pilot1 score.CONFIGS 그대로: 모델, 샘플링, 시간 제한).
- 순서: 모델마다 (가) 40건 × 3회 → (나) 40건 × 질문 6 × 1회 → (다) 40건 × 질문 6 × 1회. 설정마다 600회, 모두 1,200회.
- seed: (가)는 첫 시험 본 채점과 같은 값(crc32 「설정|main|사건|회차」). (나)·(다)는 첫 시험 1회차의 값을 질문 여섯에 쓴다.
- 한 회차를 부르는 방법(스트리밍, 끊는 규칙: 시간 제한·같은 문장 20번 넘게 되풀이, 연결 오류는 세지 않고 다시 함)은
  첫 시험 run.py의 call()을 그대로 쓴다.
- 결과: <bench>/results.jsonl(회차마다 한 줄, 끝나는 즉시 fsync), 답 전문: <bench>/text/, 진행률: <bench>/progress.txt.
  다시 띄우면 results.jsonl에 있는 회차는 건너뛴다. 같은 폴더에 두 실행이 함께 쓰지 못하게 run.pid로 막는다.
- Ollama 서버: 없으면 띄우고, 이 실행이 띄운 서버만 끝날 때 끈다. 모델은 바꿀 때와 끝날 때 내린다.
"""

from __future__ import annotations

import collections
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompts

r1 = prompts._load("pilot1_run", prompts.PILOT1 / "scripts/run.py")
score1 = sys.modules["score"]  # pilot1 run.py가 불러 둔 pilot1 score

CONFIG_NAMES = ("gemma-off", "gptoss-low")
CONFIGS = [c for c in score1.CONFIGS if c[0] in CONFIG_NAMES]
REPS = {"ga": 3, "na": 1, "da": 1}


def seed(cname, cid, rep):
    return zlib.crc32(f"{cname}|main|{cid}|{rep}".encode()) & 0x7FFFFFFF


def jobs(cases):
    """(설정, 조건, 사건, 질문, 회차). 질문은 (가)에서 0."""
    out = []
    for cfg in CONFIGS:
        for cond in prompts.CONDITIONS:
            for c in cases:
                qs = [0] if cond == "ga" else range(1, len(prompts.CARDS) + 1)
                for q in qs:
                    for rep in range(1, REPS[cond] + 1):
                        out.append((cfg[0], cond, c["id"], q, rep))
    return out


def fake_call(delay):
    """모델을 부르지 않는 가짜 call(). 답 꼴을 섞어 채점까지 모든 갈래를 지나게 한다."""
    state = {"n": 0}

    def call(cfg, prompt, sd):
        state["n"] += 1
        if state["n"] == 3:
            raise ConnectionError("가짜 연결 오류(다시 하는지 본다)")
        rnd = random.Random(sd ^ zlib.crc32(prompt.encode()))
        time.sleep(delay)
        with r1.lock:
            r1.S["tokens"] += 5
        card = "## 질문\n이 조례안은" in prompt
        x = rnd.random()
        if x < 0.02:
            return "시간 제한", "", "", {}, "가짜 시간 제한", delay
        if x < 0.04:
            text = "잘 모르겠다."
        elif card:
            text = ("어긋남" if x < 0.25 else "어긋나지 않음") + "\n가짜 이유"
        else:
            text = ("무효" if x < 0.5 else "유효") + "\n가짜 이유"
        final = {
            "prompt_eval_count": len(prompt) // 2,
            "eval_count": 7,
            "eval_duration": 1e8,
            "done_reason": "stop",
        }
        return "완료", text, "", final, "", delay

    return call


class Server:
    """Ollama 서버. 이 실행이 띄운 것만 끝날 때 끈다."""

    def __init__(self, log):
        self.log, self.proc = log, None

    def ensure(self):
        try:
            r1.api("/api/version")
            return
        except (OSError, ValueError) as e:
            self.log(f"응답 없음: {e}")
        self.log("Ollama 서버가 없어 띄운다")
        self.proc = subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(60):
            time.sleep(1)
            try:
                r1.api("/api/version")
                return
            except (OSError, ValueError):
                continue
        raise RuntimeError("Ollama 서버를 띄우지 못함")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.log(f"이 실행이 띄운 Ollama 서버(pid {self.proc.pid})를 껐다")


def main(bench, *rest):
    bench = Path(bench)
    fake = "--fake" in rest
    delay = float(rest[rest.index("--fake-delay") + 1]) if "--fake-delay" in rest else 0.01
    call = fake_call(delay) if fake else r1.call
    bench.mkdir(parents=True, exist_ok=True)
    text_dir = bench / "text"
    text_dir.mkdir(exist_ok=True)
    res_path = bench / "results.jsonl"
    pid_file = bench / "run.pid"
    if pid_file.exists():
        try:
            other = int(pid_file.read_text().strip())
            os.kill(other, 0)
        except (ValueError, ProcessLookupError):
            pass
        else:
            sys.exit(f"이미 도는 실행이 있다(pid {other}, {pid_file}). 그것이 끝난 뒤 다시 띄운다.")
    pid_file.write_text(str(os.getpid()))
    cases = prompts.cases()
    meta = {c["id"]: c for c in cases}
    crit = prompts.criteria()
    done = set()
    if res_path.exists():
        for x in res_path.read_text(encoding="utf-8").splitlines():
            if x.strip():
                r = json.loads(x)
                done.add((r["config"], r["cond"], r["case"], r["q"], r["rep"]))
    log_path = bench / "run.log"

    def log(msg):
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"{r1.now()} {msg}\n")
        with r1.lock:
            r1.S.setdefault("notes", []).append(f"{r1.now()} {msg}")

    stop = threading.Event()
    with r1.lock:
        r1.S.update(tokens=0, start=None, done=0, planned=0, notes=[], stage="시작")
    threading.Thread(
        target=r1.progress_loop, args=(bench / "progress.txt", stop), daemon=True
    ).start()

    def on_term(*_):
        log("SIGTERM로 멈춤")
        stop.set()
        sys.exit(1)

    signal.signal(signal.SIGTERM, on_term)
    server = Server(log)
    log(f"시작 pid={os.getpid()} fake={fake}")
    if not fake:
        server.ensure()
    todo = [j for j in jobs(cases) if j not in done]
    cfgs = {c[0]: c for c in CONFIGS}
    durations = []
    with r1.lock:
        r1.S["planned"] = len(todo)
    current_model = None
    try:
        for cname, cond, cid, q, rep in todo:
            cfg = cfgs[cname]
            if not fake and current_model and current_model != cfg[1]:
                log(f"모델을 내린다: {current_model}")
                try:
                    r1.api("/api/generate", {"model": current_model, "keep_alive": 0}, timeout=120)
                except (OSError, ValueError) as e:
                    log(f"내리기 실패: {e}")
            current_model = cfg[1]
            prompt = prompts.build(cid, cond, q or None, crit, meta[cid])
            sd = seed(cname, cid, rep)
            left = len(todo) - r1.S["done"]
            eta = (sum(durations) / len(durations)) * left if durations else None
            for attempt in range(1, 21):
                if not fake:
                    server.ensure()
                    r1.unload_others(cfg[1], log)
                with r1.lock:
                    r1.S.update(
                        stage=f"{cname} {prompts.CONDITION_NAMES[cond]}",
                        config=cname,
                        kind=cond + (str(q) if q else ""),
                        case=cid,
                        rep=rep,
                        tokens=0,
                        start=time.monotonic(),
                        phase="입력 읽기",
                        eta=eta,
                    )
                before = None if fake else r1.loaded()
                try:
                    status, text, thinking, final, why, el = call(cfg, prompt, sd)
                    break
                except (urllib.error.URLError, ConnectionError, OSError, json.JSONDecodeError) as e:
                    log(f"연결 오류(세지 않고 다시 함, {attempt}번째): {cname} {cond} {cid} {q} {rep}: {e}")
                    time.sleep(0 if fake else min(60, 5 * attempt))
            else:
                log("연결 오류가 20번 이어져 멈춘다")
                sys.exit(3)
            if status != "완료":
                answer = status
            elif cond == "ga":
                answer = r1.parse(text)
            else:
                answer = prompts.parse_card(text)
            st = status if status != "완료" or answer != "읽을 수 없음" else "읽을 수 없음"
            fname = f"{cname}/{cond}-{cid}-{q}-{rep}.txt"
            (text_dir / cname).mkdir(exist_ok=True)
            (text_dir / fname).write_text(
                f"### thinking\n{thinking}\n\n### answer\n{text}\n", encoding="utf-8"
            )
            pe = final.get("prompt_eval_count")
            row = {
                "config": cname,
                "model": cfg[1],
                "digest": "fake" if fake else r1.digest(cfg[1])[0],
                "think": cfg[2],
                "cond": cond,
                "case": cid,
                "q": q,
                "card": prompts.CARDS[q - 1][0] if q else None,
                "rep": rep,
                "seed": sd,
                "options": cfg[4],
                "num_ctx": r1.NUM_CTX,
                "limit_s": cfg[3],
                "criteria_n": crit["사건"][cid]["넣은_판례"] if cond != "na" else 0,
                "status": st,
                "answer": answer,
                "why": why,
                "elapsed_s": round(el, 1),
                "prompt_tokens": pe,
                "output_tokens": final.get("eval_count"),
                "ctx_full": bool(pe and pe >= r1.NUM_CTX - 64),
                "done_reason": final.get("done_reason"),
                "loaded_before": before,
                "finished": r1.now(),
                "text": fname,
                "first_line": next((x.strip() for x in text.splitlines() if x.strip()), "")[:120],
            }
            with open(res_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            durations.append(el)
            with r1.lock:
                r1.S["done"] += 1
            log(f"{cname} {cond}{q or ''} {cid} {rep}: {st} {answer} {el:.0f}초")
    finally:
        if not fake and current_model:
            try:
                r1.api("/api/generate", {"model": current_model, "keep_alive": 0}, timeout=120)
            except (OSError, ValueError) as e:
                log(f"내리기 실패: {e}")
        server.stop()
    with r1.lock:
        r1.S["stage"] = "끝"
        r1.S["start"] = None
    log("끝")
    time.sleep(0 if fake else 6)
    stop.set()
    pid_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
