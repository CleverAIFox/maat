"""세 번째 판정 시험(maat#75 사전 등록 2026-12-29): Groq의 gpt-oss-20b와 gpt-oss-120b.

    python3 scripts/keychain.py run python3 -I run.py <eval/verdict-pilot3> <bench> --max-tokens N
    python3 scripts/keychain.py run python3 -I run.py <eval/verdict-pilot3> <bench> --probe --max-tokens N

- 키는 환경 변수 GROQ_API_KEY로만 받는다(`just secret run`). 값을 화면·파일에 쓰지 않는다.
- 본 시험: 40건 × 3회 × 모델 둘 = 240회. 차례는 정한 seed로 섞고, 같은 사건·회차의 두 모델을 잇달아 부른다.
  그 뒤 외움 확인 40건 × 모델 둘 = 80회.
- 결과: <bench>/results.jsonl(회차마다 한 줄, 쓰는 즉시 fsync). 다시 띄우면 있는 회차는 건너뛴다.
- 한도 초과(429)는 retry-after만큼 기다렸다 같은 회차를 다시 부른다. 연결 오류·5xx도 다시 부른다.
  둘 다 회차의 retries에 센다. 기다림은 벽시계로 재므로 맥이 잠들었다 깨어도 이어 간다.
- 끝나는 경우: 출력 상한(finish_reason=length), 읽을 수 없는 답. 둘 다 틀림으로 센다(채점에서).
- --probe: 가장 긴 입력을 모델마다 한 번 부르고 <bench>/probe.jsonl에 쓴다. 채점에 넣지 않는다.
- --base-url: 가짜 서버(fake_groq.py)로 돌릴 때.
"""

from __future__ import annotations

import datetime
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "verdict-pilot1" / "scripts"))
import run as r1  # noqa: E402  첫 시험의 parse()를 그대로 쓴다

BASE_URL = "https://api.groq.com/openai/v1"
MODELS = [("20b", "openai/gpt-oss-20b"), ("120b", "openai/gpt-oss-120b")]
SAMPLING = {"temperature": 1.0, "top_p": 1.0, "reasoning_effort": "low"}
REPS = 3
ORDER_SEED = 20261229
TIMEOUT = 600
CONN_WAIT_MAX = 600
MEMORY_Q = (
    "대법원 {no} 판결(선고 {date})은 지방의회가 의결한 조례안의 효력을 다툰 사건이다.\n"
    "어떤 조례안을 다툰 사건인가?\n"
    "첫 줄에 조례안의 이름만 쓴다. 기억나지 않으면 「모름」이라고만 쓴다."
)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def seed_of(kind, cid, rep):
    """두 모델에 같은 seed(회차별)."""
    return zlib.crc32(f"{kind}|{cid}|{rep}".encode()) & 0x7FFFFFFF


def plan(cases):
    """본 시험 240회와 외움 확인 80회의 차례. 정한 seed로 섞는다."""
    rnd = random.Random(ORDER_SEED)
    pairs = [(c["id"], rep) for c in cases for rep in range(1, REPS + 1)]
    rnd.shuffle(pairs)
    jobs = []
    for cid, rep in pairs:
        order = MODELS[:] if rnd.random() < 0.5 else MODELS[::-1]
        jobs += [(m, "main", cid, rep) for m, _ in order]
    ids = [c["id"] for c in cases]
    rnd.shuffle(ids)
    for cid in ids:
        order = MODELS[:] if rnd.random() < 0.5 else MODELS[::-1]
        jobs += [(m, "memory", cid, 1) for m, _ in order]
    return jobs


def prompt_of(data, meta, kind):
    if kind == "main":
        return (data.parent / "verdict-pilot1" / "inputs" / f"{meta['id']}.txt").read_text(
            encoding="utf-8"
        )
    d = meta["선고일"]
    return MEMORY_Q.format(no=meta["사건번호"], date=f"{d[:4]}. {int(d[4:6])}. {int(d[6:])}.")


class Fatal(Exception):
    """다시 불러도 안 되는 오류(요청이 너무 큼, 인증 실패 등). 멈추고 알린다."""


def call(base, key, model, prompt, seed, max_tokens):
    """한 번 부른다. (응답 JSON, 한도 헤더)를 돌려준다. 429는 HTTPError로 올린다."""
    body = dict(
        SAMPLING,
        model=model,
        messages=[{"role": "user", "content": prompt}],
        seed=seed,
        max_completion_tokens=max_tokens,
    )
    req = urllib.request.Request(
        base + "/chat/completions",
        json.dumps(body).encode(),
        {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": "verdict-pilot3",
        },
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items() if k.lower().startswith("x-ratelimit")}
        return json.loads(resp.read()), headers


def wait_seconds(err):
    """429의 기다릴 초. retry-after가 없으면 60초."""
    v = err.headers.get("retry-after") if err.headers else None
    try:
        return max(1.0, float(v))
    except (TypeError, ValueError):
        return 60.0


def sleep_until(deadline, stop):
    """벽시계 기준으로 기다린다. 잠들었다 깨어도 지난 시간을 센다."""
    while not stop["flag"] and time.time() < deadline:
        time.sleep(min(5.0, max(0.1, deadline - time.time())))


def one(base, key, model, prompt, seed, max_tokens, log, stop, status_cb):
    """회차 하나를 끝낼 때까지 부른다. (응답, 헤더, retries, 걸린 초)."""
    retries = {"429": 0, "연결": 0}
    conn_wait = 10.0
    while not stop["flag"]:
        start = time.time()
        try:
            resp, headers = call(base, key, model, prompt, seed, max_tokens)
            return resp, headers, retries, time.time() - start
        except urllib.error.HTTPError as e:
            text = e.read()[:500].decode("utf-8", "replace")
            if e.code == 429:
                retries["429"] += 1
                w = wait_seconds(e)
                log(f"{model}: 한도 초과(429), {w:.0f}초 기다림. {text[:160]}")
                status_cb(f"한도 초과, {datetime.datetime.fromtimestamp(time.time() + w).strftime('%m-%d %H:%M')}까지 기다림")
                sleep_until(time.time() + w, stop)
                continue
            if e.code >= 500:
                retries["연결"] += 1
                log(f"{model}: 서버 오류 {e.code}, {conn_wait:.0f}초 뒤 다시. {text[:160]}")
            else:
                raise Fatal(f"{model}: HTTP {e.code} {text[:300]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            retries["연결"] += 1
            log(f"{model}: 연결 오류 {e!r}, {conn_wait:.0f}초 뒤 다시")
        status_cb(f"연결 오류, {conn_wait:.0f}초 뒤 다시")
        sleep_until(time.time() + conn_wait, stop)
        conn_wait = min(CONN_WAIT_MAX, conn_wait * 2)
    raise KeyboardInterrupt


def judge_text(resp, kind):
    ch = (resp.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = msg.get("content") or ""
    finish = ch.get("finish_reason")
    if finish == "length":
        status, answer = "출력 상한", "출력 상한"
    else:
        answer = memory_answer(content) if kind == "memory" else r1.parse(content)
        status = "읽을 수 없음" if answer == "읽을 수 없음" else "완료"
    return status, answer, content, msg.get("reasoning") or "", finish


def memory_answer(text):
    """외움 확인의 첫 줄. 「모름」이면 모름, 아니면 적힌 이름."""
    for line in text.splitlines():
        s = re.sub(r"[*#>`「」『』\"'“”‘’]", "", line).strip()
        if not s:
            continue
        return "모름" if s.startswith("모름") else s[:200]
    return "읽을 수 없음"


def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def main(argv):
    data, bench = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    rest = argv[2:]
    probe = "--probe" in rest
    base = rest[rest.index("--base-url") + 1] if "--base-url" in rest else BASE_URL
    if "--max-tokens" not in rest:
        print("--max-tokens가 없다. 상한은 probe로 정해 #75에 적은 값을 쓴다.")
        return 2
    max_tokens = int(rest[rest.index("--max-tokens") + 1])
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        print("GROQ_API_KEY가 없다. just secret run으로 띄운다.")
        return 2
    bench.mkdir(parents=True, exist_ok=True)
    if (bench / "FATAL").exists() and not probe:
        print(f"앞 실행이 멈췄다: {(bench / 'FATAL').read_text().strip()}. 사람이 보고 FATAL을 지운 뒤 다시 띄운다.")
        return 0
    (bench / "text").mkdir(exist_ok=True)
    cases = json.loads((data.parent / "verdict-pilot1" / "cases.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in cases}
    log_path = bench / "run.log"

    def log(msg):
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"{now()} {msg}\n")

    pid_file = bench / "run.pid"
    if pid_file.exists():
        try:
            other = int(pid_file.read_text().strip())
            os.kill(other, 0)
            if other != os.getpid():
                print(f"이미 돌고 있다: pid {other}")
                return 3
        except (ValueError, ProcessLookupError, PermissionError):
            pass
    pid_file.write_text(str(os.getpid()))
    stop = {"flag": False}

    def on_term(signum, _frame):
        stop["flag"] = True
        log(f"신호 {signum}: 지금 부르는 회차가 끝나면 멈춘다(기다리는 중이면 바로)")

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    # 쉴 때 잠들기를 막는다. 덮개를 닫거나 꺼지면 launchd가 다시 띄워 이어 간다.
    caff = None
    if Path("/usr/bin/caffeinate").exists():
        caff = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])

    models = dict(MODELS)
    try:
        if probe:
            longest = max(cases, key=lambda c: len(prompt_of(data, c, "main")))
            prompt = prompt_of(data, longest, "main")
            out = bench / "probe.jsonl"
            for m, model in MODELS:
                resp, headers, retries, el = one(
                    base, key, model, prompt, seed_of("probe", longest["id"], 1), max_tokens, log, stop, lambda s: None
                )
                status, answer, content, reasoning, finish = judge_text(resp, "main")
                row = {
                    "model_key": m,
                    "model": resp.get("model"),
                    "case": longest["id"],
                    "chars": len(prompt),
                    "max_tokens": max_tokens,
                    "status": status,
                    "finish_reason": finish,
                    "usage": resp.get("usage"),
                    "system_fingerprint": resp.get("system_fingerprint"),
                    "ratelimit": headers,
                    "retries": retries,
                    "elapsed_s": round(el, 1),
                    "finished": now(),
                }
                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                u = resp.get("usage") or {}
                print(
                    f"{m}: {status} finish={finish} 입력 {u.get('prompt_tokens')} 출력 {u.get('completion_tokens')} "
                    f"{el:.0f}초 한도 {headers}"
                )
            return 0

        res = bench / "results.jsonl"
        done = set()
        if res.exists():
            for line in res.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    done.add((d["model_key"], d["kind"], d["case"], d["rep"]))
        jobs = plan(cases)
        cfg = bench / "config.json"
        if cfg.exists():
            old = json.loads(cfg.read_text(encoding="utf-8"))
            if old["max_tokens"] != max_tokens or old["base_url"] != base:
                msg = f"앞 실행과 설정이 다르다: {old}. 같은 값으로 띄운다."
                print(msg)
                log(msg)
                return 0  # launchd가 되풀이해 띄우지 않게 0으로 끝낸다
        else:
            write_atomic(cfg, json.dumps({"max_tokens": max_tokens, "base_url": base, "sampling": SAMPLING,
                                          "models": MODELS, "order_seed": ORDER_SEED, "started": now()},
                                         ensure_ascii=False, indent=1) + "\n")
        log(f"시작 pid={os.getpid()} 남은 회차 {sum(1 for j in jobs if j not in done)}/{len(jobs)}")
        times = []
        for i, (m, kind, cid, rep) in enumerate(jobs):
            if (m, kind, cid, rep) in done:
                continue
            if stop["flag"]:
                break
            meta = by_id[cid]
            prompt = prompt_of(data, meta, kind)
            seed = seed_of(kind, cid, rep)
            n_done = len(done)

            def status_cb(s, m=m, kind=kind, cid=cid, rep=rep, n_done=n_done):
                write_atomic(bench / "progress.txt", f"{now()} | {m} {kind} {cid} {rep}회 | 끝난 회차 {n_done}/{len(jobs)} | {s}\n")

            avg = sum(times[-20:]) / len(times[-20:]) if times else None
            eta = f"남은 시간 어림 {avg * (len(jobs) - n_done) / 3600:.1f}시간(최근 회차 평균, 한도 기다림 포함)" if avg else ""
            status_cb(f"부르는 중 {eta}")
            t0 = time.time()
            resp, headers, retries, el = one(base, key, models[m], prompt, seed, max_tokens, log, stop, status_cb)
            status, answer, content, reasoning, finish = judge_text(resp, kind)
            name = f"{m}/{kind}-{cid}-{rep}.txt"
            (bench / "text" / m).mkdir(exist_ok=True)
            (bench / "text" / name).write_text(f"### reasoning\n{reasoning}\n\n### answer\n{content}\n", encoding="utf-8")
            u = resp.get("usage") or {}
            row = {
                "model_key": m,
                "model": resp.get("model") or models[m],
                "kind": kind,
                "case": cid,
                "rep": rep,
                "order": i,
                "seed": seed,
                "sampling": SAMPLING,
                "max_tokens": max_tokens,
                "status": status,
                "answer": answer,
                "finish_reason": finish,
                "prompt_tokens": u.get("prompt_tokens"),
                "completion_tokens": u.get("completion_tokens"),
                "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                "system_fingerprint": resp.get("system_fingerprint"),
                "response_id": resp.get("id"),
                "created": resp.get("created"),
                "retries": retries,
                "elapsed_s": round(el, 1),
                "ratelimit_remaining": {k: v for k, v in headers.items() if "remaining" in k},
                "finished": now(),
                "text": name,
            }
            with res.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            done.add((m, kind, cid, rep))
            times.append(time.time() - t0)
            log(f"{m} {kind} {cid} {rep}: {status} 429 {retries['429']} 연결 {retries['연결']} {el:.0f}초")
        if len(done) >= len(jobs):
            write_atomic(bench / "progress.txt", f"{now()} | 끝 | 끝난 회차 {len(done)}/{len(jobs)}\n")
            log("끝")
            (bench / "DONE").write_text(now() + "\n")
        return 0
    except Fatal as e:
        log(f"멈춤(다시 불러도 안 되는 오류): {e}")
        write_atomic(bench / "progress.txt", f"{now()} | 멈춤 | {e}\n")
        (bench / "FATAL").write_text(f"{now()} {e}\n")
        return 0  # launchd가 되풀이해 띄우지 않게 0으로 끝낸다. FATAL 파일로 알린다.
    except KeyboardInterrupt:
        return 1
    finally:
        if caff:
            caff.terminate()
        try:
            if pid_file.read_text().strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
