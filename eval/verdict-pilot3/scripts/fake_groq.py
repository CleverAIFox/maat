"""가짜 Groq 서버(시험용). 모델을 부르지 않고 run.py의 모든 길을 지나게 한다.

    python3 -I fake_groq.py <port> [--rate 0.15] [--length 0.03] [--junk 0.03]

- /chat/completions에 OpenAI 꼴로 답한다. 답은 seed로 정한 「무효」·「유효」(외움 확인은 「모름」이나 이름).
- 정한 비율로 429(retry-after 1~3초), 출력 상한(finish_reason=length), 읽을 수 없는 답, 500을 낸다.
- 20번째 요청부터 system_fingerprint를 바꿔 판 바뀜 기록을 시험한다.
"""

from __future__ import annotations

import json
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = sys.argv[1:]
PORT = int(ARGS[0])


def opt(name, default):
    return float(ARGS[ARGS.index(name) + 1]) if name in ARGS else default


RATE, LENGTH, JUNK, ERR = opt("--rate", 0.15), opt("--length", 0.03), opt("--junk", 0.03), opt("--err", 0.02)
rnd = random.Random(7)
COUNT = {"n": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, headers=None):
        b = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n))
        COUNT["n"] += 1
        x = rnd.random()
        if x < RATE:
            self.send(429, {"error": {"message": "Rate limit reached (가짜)"}}, {"retry-after": str(rnd.randint(1, 3))})
            return
        if x < RATE + ERR:
            self.send(500, {"error": {"message": "가짜 서버 오류"}})
            return
        time.sleep(0.02)
        prompt = req["messages"][0]["content"]
        seed = req.get("seed", 0)
        memory = "어떤 조례안을 다툰" in prompt
        y = random.Random(f"{req['model']}|{seed}").random()
        finish = "stop"
        if y < LENGTH:
            content, finish = "생각이 길어", "length"
        elif y < LENGTH + JUNK:
            content = "글쎄요\n잘 모르겠다"
        elif memory:
            content = "모름" if y < 0.8 else "○○시 무엇에 관한 조례안"
        else:
            content = ("무효" if y < 0.55 else "유효") + "\n가짜 이유."
        self.send(
            200,
            {
                "id": f"fake-{COUNT['n']}",
                "model": req["model"],
                "created": int(time.time()),
                "system_fingerprint": "fp_fake_a" if COUNT["n"] < 20 else "fp_fake_b",
                "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content, "reasoning": "가짜 생각"}}],
                "usage": {"prompt_tokens": len(prompt) // 2, "completion_tokens": 30, "completion_tokens_details": {"reasoning_tokens": 10}},
            },
            {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "7000", "x-ratelimit-limit-requests": "1000", "x-ratelimit-remaining-requests": "999"},
        )


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
