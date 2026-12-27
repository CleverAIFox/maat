"""로컬 AI 전체 채점(maat#75). Claude 세션이 끊겨도 돌도록 따로 띄우고, 끊기면 이어서 돈다.

    python3 -I run.py <eval/verdict-pilot1> <.bench/verdict-pilot1>            # 전체
    python3 -I run.py <eval/verdict-pilot1> <.bench/verdict-pilot1> --smoke <일련번호> [--configs a,b]  # 사건 하나 시범

- 결과: <bench>/results.jsonl(회차마다 한 줄, 끝나는 즉시 fsync), 답 전문: <bench>/text/(시범은 <bench>/smoke-text/), 진행률: <bench>/progress.txt(5초마다).
- 다시 띄우면 results.jsonl에 있는 회차는 건너뛴다.
- 모델은 한 번에 하나만 올린다. 모델을 바꿀 때 앞 모델을 내린다(keep_alive 0).
- 순서: 모델마다 1차(설정 둘 × 20건 × 3번, 외웠는지 확인 20건 × 1번) → 1차 맞힌 수가 13~15건인 설정만 2차.
- 끊는 경우: 시간 제한(생각 끔 10분, 생각 켬·gpt-oss 20분), 같은 문장이 20번 넘게 되풀이(무한 반복).
  읽을 수 없는 답(첫 줄이 「무효」나 「유효」가 아님)과 함께 틀린 것으로 센다.
- 서버에 닿지 않으면(연결 오류) 그 회차는 세지 않고 다시 한다. 서버가 없으면 띄운다.
- 다 끝나면 모델을 내리고 Ollama 서버를 끈다(--keep-ollama면 두고).
"""

from __future__ import annotations

import collections
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score

URL = "http://127.0.0.1:11434"
NUM_CTX = 32768
LOOP_LIMIT = 20
# 숫자·괄호 앞의 마침표(Art. 4, 제3조. (1))에서는 문장을 끊지 않는다(dotfiles scripts/hermes-bench/bench.py와 같은 규칙).
SENT = re.compile(r"(?<=[.!?。])\s+(?=[^\d(\s])|\n+")
MEMORY_Q = (
    "대법원 {no} 판결(선고 {date})은 지방의회가 (재)의결한 조례안의 효력을 다툰 사건이다.\n"
    "법원은 그 조례안을 무효로 보았나, 유효로 보았나?\n"
    "첫 줄에 「무효」, 「유효」, 「모름」 가운데 한 단어만 쓴다. 기억나지 않으면 「모름」이라고 쓴다."
)

lock = threading.Lock()
S: dict = {}  # 지금 회차의 상태(진행률 스레드와 나눠 씀)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


class Repeat:
    """한 응답 안의 문장 되풀이를 센다."""

    def __init__(self):
        self.buf = ""
        self.count = collections.Counter()

    def feed(self, text):
        self.buf += text
        parts = SENT.split(self.buf)
        self.buf = parts.pop()
        for p in parts:
            key = re.sub(r"\s+", " ", p).strip(" |-*#>`")
            if len(key) < 15:
                continue
            self.count[key] += 1
            if self.count[key] > LOOP_LIMIT:
                return f"같은 문장 {self.count[key]}번: {key[:80]}"
        return None


def parse(text, allow_unknown=False):
    """첫 줄(빈 줄·꾸밈 빼고)에서 무효·유효(·모름)를 읽는다. 둘 다 있거나 없으면 읽을 수 없음."""
    for line in text.splitlines():
        s = re.sub(r"[*#>`「」『』\"'“”‘’:：\-\s.。]", "", line)
        s = re.sub(r"^(답|결론|판단|정답)", "", s)
        if not s:
            continue
        words = [
            w
            for w in (("무효", "유효", "모름") if allow_unknown else ("무효", "유효"))
            if s.startswith(w)
        ]
        if len(words) == 1 and not any(
            w in s for w in ("무효", "유효") if w != words[0]
        ):
            return words[0]
        return "읽을 수 없음"
    return "읽을 수 없음"


def api(path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def ensure_server(log):
    try:
        api("/api/version")
        return
    except (OSError, ValueError) as e:
        log(f"응답 없음: {e}")
    log("Ollama 서버가 없어 띄운다")
    subprocess.Popen(
        ["ollama", "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(60):
        time.sleep(1)
        try:
            api("/api/version")
            return
        except (OSError, ValueError):
            time.sleep(0)
    raise RuntimeError("Ollama 서버를 띄우지 못함")


def loaded():
    try:
        return [m["name"] for m in api("/api/ps").get("models", [])]
    except (OSError, ValueError):
        return None


def unload_others(model, log):
    for m in loaded() or []:
        if m != model:
            log(f"다른 모델을 내린다: {m}")
            try:
                api("/api/generate", {"model": m, "keep_alive": 0}, timeout=120)
            except (OSError, ValueError) as e:
                log(f"내리기 실패 {m}: {e}")


def digest(model):
    try:
        for m in api("/api/tags")["models"]:
            if m["name"] == model:
                return m["digest"][:12], m.get("details", {})
    except (OSError, ValueError, KeyError):
        return None, {}
    return None, {}


def call(cfg, prompt, seed):
    """한 회차. (status, answer_text, thinking, final, why)를 돌려준다. 연결 오류는 예외로 올린다."""
    _name, model, think, limit, sampling = cfg
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "think": think,
        "options": dict(sampling, seed=seed, num_ctx=NUM_CTX),
        "keep_alive": "30m",
    }
    req = urllib.request.Request(
        URL + "/api/chat",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    rt, rc = Repeat(), Repeat()
    think_t, text, final = [], [], {}
    start = time.monotonic()
    status, why = "완료", ""
    resp = urllib.request.urlopen(req, timeout=60)
    try:
        while True:
            line = resp.readline()
            if not line:
                break
            d = json.loads(line)
            m = d.get("message", {})
            t, c = m.get("thinking") or "", m.get("content") or ""
            if t:
                think_t.append(t)
            if c:
                text.append(c)
            with lock:
                S["tokens"] += 1 if (t or c) else 0
                S["phase"] = "생각" if t else ("답" if c else S["phase"])
            hit = (t and rt.feed(t)) or (c and rc.feed(c))
            if hit:
                status, why = "무한 반복", hit
                break
            if time.monotonic() - start > limit:
                status, why = "시간 제한", f"{limit}초 넘음"
                break
            if d.get("done"):
                final = d
                break
    finally:
        resp.close()
    if status == "완료" and not final:
        raise ConnectionError("스트림이 done 없이 끝남")
    return status, "".join(text), "".join(think_t), final, why, time.monotonic() - start


def progress_loop(path, stop):
    while not stop.is_set():
        with lock:
            s = dict(S)
        if s:
            el = time.monotonic() - s["start"] if s.get("start") else 0
            rate = s["tokens"] / el if el > 0 else 0
            eta = s.get("eta")
            line = (
                f"{now()} | {s.get('stage', '')} | {s.get('config', '')} {s.get('kind', '')} {s.get('case', '')} "
                f"{s.get('rep', '')}번째 | 끝난 회차 {s.get('done', 0)}/{s.get('planned', 0)} | 이번 회차 {int(el)}초 "
                f"{s.get('phase', '')} 조각 {s['tokens']}개 {rate:.1f}/초 | 남은 시간 약 {fmt(eta) if eta else '?'}"
            )
            tmp = path.with_suffix(".tmp-write")
            tmp.write_text(
                line + "\n" + "\n".join(s.get("notes", [])[-15:]) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, path)
        stop.wait(5)


def fmt(sec):
    sec = int(sec)
    return (
        f"{sec // 3600}시간 {sec % 3600 // 60}분"
        if sec >= 3600
        else f"{sec // 60}분 {sec % 60}초"
    )


def main(data, bench, *rest):
    data, bench = Path(data), Path(bench)
    cases = json.loads(Path(data / "cases.json").read_text(encoding="utf-8"))
    gold = json.loads(Path(data / "gold.json").read_text(encoding="utf-8"))
    smoke = rest[rest.index("--smoke") + 1] if "--smoke" in rest else None
    # 시범 답은 채점 답과 이름이 같아도 섞이지 않게 다른 폴더에 둔다.
    text_dir = bench / ("smoke-text" if smoke else "text")
    text_dir.mkdir(parents=True, exist_ok=True)
    res_path = bench / ("smoke.jsonl" if smoke else "results.jsonl")
    # 같은 결과 파일에 두 실행이 함께 쓰지 않게 막는다. 살아 있는 pid가 적혀 있으면 끝낸다.
    pid_file = bench / ("smoke.pid" if smoke else "run.pid")
    if pid_file.exists():
        try:
            other = int(pid_file.read_text().strip())
            os.kill(other, 0)
        except (ValueError, ProcessLookupError):
            pass
        else:
            sys.exit(
                f"이미 도는 실행이 있다(pid {other}, {pid_file}). 그것이 끝난 뒤 다시 띄운다."
            )
    pid_file.write_text(str(os.getpid()))
    log_path = bench / "run.log"
    done = set()
    if res_path.exists():
        for x in Path(res_path).read_text(encoding="utf-8").splitlines():
            if x.strip():
                r = json.loads(x)
                done.add((r["config"], r["kind"], r["case"], r["rep"]))

    def log(msg):
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"{now()} {msg}\n")
        with lock:
            S.setdefault("notes", []).append(f"{now()} {msg}")

    stop = threading.Event()
    with lock:
        S.update(tokens=0, start=None, done=0, planned=0, notes=[], stage="시작")
    th = threading.Thread(
        target=progress_loop,
        args=(bench / ("smoke-progress.txt" if smoke else "progress.txt"), stop),
        daemon=True,
    )
    th.start()
    signal.signal(
        signal.SIGTERM, lambda *a: (log("SIGTERM로 멈춤"), stop.set(), sys.exit(1))
    )
    log(f"시작 pid={os.getpid()} smoke={smoke}")
    ensure_server(log)
    durations = collections.defaultdict(list)

    def jobs_for(cfg_name, rnd):
        ids = [c["id"] for c in cases if c["회차"] == rnd]
        js = [(cfg_name, "main", i, rep) for i in ids for rep in (1, 2, 3)]
        js += [(cfg_name, "memory", i, 1) for i in ids]
        return js

    def run_jobs(jobs, stage):
        cfgs = {c[0]: c for c in score.CONFIGS}
        todo = [j for j in jobs if j[:4] not in done]
        with lock:
            S["planned"] += len(todo)
            S["stage"] = stage
        for cname, kind, cid, rep in todo:
            cfg = cfgs[cname]
            meta = next(c for c in cases if c["id"] == cid)
            if kind == "main":
                prompt = (data / "inputs" / f"{cid}.txt").read_text(encoding="utf-8")
            else:
                d = meta["선고일"]
                prompt = MEMORY_Q.format(
                    no=meta["사건번호"], date=f"{d[:4]}. {int(d[4:6])}. {int(d[6:])}."
                )
            seed = zlib.crc32(f"{cname}|{kind}|{cid}|{rep}".encode()) & 0x7FFFFFFF
            remain = [j for j in todo if j[:4] not in done]
            avg = [x for k, v in durations.items() for x in v]
            eta = (sum(avg) / len(avg)) * len(remain) if avg else None
            for attempt in range(1, 21):
                ensure_server(log)
                unload_others(cfg[1], log)
                with lock:
                    S.update(
                        config=cname,
                        kind=kind,
                        case=cid,
                        rep=rep,
                        tokens=0,
                        start=time.monotonic(),
                        phase="입력 읽기",
                        eta=eta,
                    )
                ps_before = loaded()
                try:
                    status, text, thinking, final, why, el = call(cfg, prompt, seed)
                    break
                except (
                    urllib.error.URLError,
                    ConnectionError,
                    OSError,
                    json.JSONDecodeError,
                ) as e:
                    log(
                        f"연결 오류(세지 않고 다시 함, {attempt}번째): {cname} {kind} {cid} {rep}: {e}"
                    )
                    time.sleep(min(60, 5 * attempt))
            else:
                log("연결 오류가 20번 이어져 멈춘다")
                stop.set()
                sys.exit(3)
            answer = (
                parse(text, allow_unknown=(kind == "memory"))
                if status == "완료"
                else status
            )
            st = (
                status
                if status != "완료" or answer != "읽을 수 없음"
                else "읽을 수 없음"
            )
            fname = f"{cname}/{kind}-{cid}-{rep}.txt"
            (text_dir / cname).mkdir(exist_ok=True)
            (text_dir / fname).write_text(
                f"### thinking\n{thinking}\n\n### answer\n{text}\n", encoding="utf-8"
            )
            pe = final.get("prompt_eval_count")
            row = {
                "config": cname,
                "model": cfg[1],
                "digest": digest(cfg[1])[0],
                "think": cfg[2],
                "kind": kind,
                "round": meta["회차"],
                "case": cid,
                "rep": rep,
                "seed": seed,
                "options": cfg[4],
                "num_ctx": NUM_CTX,
                "limit_s": cfg[3],
                "status": st,
                "answer": answer,
                "why": why,
                "elapsed_s": round(el, 1),
                "prompt_tokens": pe,
                "output_tokens": final.get("eval_count"),
                "tok_per_s": round(
                    final["eval_count"] / (final["eval_duration"] / 1e9), 1
                )
                if final.get("eval_duration")
                else None,
                "ctx_full": bool(pe and pe >= NUM_CTX - 64),
                "done_reason": final.get("done_reason"),
                "loaded_before": ps_before,
                "finished": now(),
                "text": fname,
                "first_line": next(
                    (x.strip() for x in text.splitlines() if x.strip()), ""
                )[:120],
            }
            with open(res_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            done.add((cname, kind, cid, rep))
            durations[(cname, kind)].append(el)
            with lock:
                S["done"] += 1
            log(f"{cname} {kind} {cid} {rep}: {st} {answer} {el:.0f}초")

    if smoke:
        only = (
            rest[rest.index("--configs") + 1].split(",")
            if "--configs" in rest
            else [c[0] for c in score.CONFIGS]
        )
        for cfg in [c for c in score.CONFIGS if c[0] in only]:
            run_jobs(
                [(cfg[0], "main", smoke, 1), (cfg[0], "memory", smoke, 1)],
                f"시범 {cfg[0]}",
            )
    else:
        gate_path = bench / "gate.json"
        gate = (
            json.loads(Path(gate_path).read_text(encoding="utf-8"))
            if gate_path.exists()
            else {}
        )
        for model, (a, b) in score.PAIRS.items():
            run_jobs(jobs_for(a, 1) + jobs_for(b, 1), f"1차 {model}")
            rows = [
                json.loads(x)
                for x in Path(res_path).read_text(encoding="utf-8").splitlines()
                if x.strip()
            ]
            for name in (a, b):
                if name not in gate:
                    j1 = score.judge(name, cases, gold, rows, (1,))
                    gate[name] = {
                        "r1_correct": j1["correct"],
                        "open_second": score.needs_second(j1),
                        "decided": now(),
                    }
                    log(
                        f"2차 판정 {name}: 1차 {j1['correct']}/20 → 2차 {'연다' if gate[name]['open_second'] else '열지 않음'}"
                    )
                    gate_path.write_text(
                        json.dumps(gate, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
            second = [
                j
                for name in (a, b)
                if gate[name]["open_second"]
                for j in jobs_for(name, 2)
            ]
            if second:
                run_jobs(second, f"2차 {model}")
            log(f"모델을 내린다: {model}")
            try:
                api("/api/generate", {"model": model, "keep_alive": 0}, timeout=120)
            except (OSError, ValueError) as e:
                log(f"내리기 실패: {e}")
    with lock:
        S["stage"] = "끝"
        S["start"] = None
    log("끝")
    if "--keep-ollama" not in rest and not smoke:
        subprocess.run(["pkill", "-f", "ollama serve"], check=False)
        log("Ollama 서버를 껐다")
    time.sleep(6)
    stop.set()


if __name__ == "__main__":
    main(*sys.argv[1:])
