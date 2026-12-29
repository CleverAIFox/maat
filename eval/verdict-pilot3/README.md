# 판정 시범 3판: 같은 계열의 큰 모델이 더 맞히는가

maat#75의 「결정과 사전 등록(사용자 승인, 2026-12-29)」을 그대로 따른다. 이 폴더는 그 댓글을 실행하는 스크립트만 둔다. 결과를 보기 전에 정한 것이고, 본 뒤에 바꾸지 않는다.

## 무엇을 하나

- 비교: Groq의 `openai/gpt-oss-20b`와 `openai/gpt-oss-120b`.
- 입력과 질문: 첫 시험 그대로(`eval/verdict-pilot1/inputs/`, 연습 40건). 판단 기준과 카드 질문은 넣지 않는다.
- 설정: 추론 단계 low, temperature 1.0, top_p 1.0, 출력 상한(시작 전 확인으로 정해 #75에 적은 값), 두 모델에 같은 회차별 seed.
- 본 시험: 모델 2 × 40건 × 3회 = 240회. 그 뒤 외움 확인 모델 2 × 40건 = 80회.
- 최종 시험 68건은 열지 않는다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `scripts/run.py` | 부르기, 이어 돌기, 한도 기다리기, 결과 쓰기 |
| `scripts/launch.py` | launchd 사용자 에이전트로 띄우기·상태·내리기 |
| `scripts/tally.py` | 채점. 본 시험 240회가 다 차기 전에는 거부한다 |
| `scripts/fake_groq.py` | 가짜 Groq 서버(429, 500, 출력 상한, 읽을 수 없는 답, 판 바뀜을 낸다) |

원자료는 git이 무시하는 `.bench/verdict-pilot3/`에 둔다. 들어가는 것은 결과 한 줄씩(`results.jsonl`), 답 전문(`text/`), 진행률, 로그다.

## 키

키체인 항목 `groq-api-key`(secrets.txt에 적음). `launch.py`가 `scripts/keychain.py run`(= `just secret run`)으로 감싸 `GROQ_API_KEY`로만 넘긴다. plist, 로그, 결과에 키를 쓰지 않는다.

## 순서와 seed

- 차례: (사건, 회차) 120쌍을 seed 20261229로 섞는다. 쌍마다 두 모델을 잇달아 부르고, 어느 모델이 먼저인지도 같은 난수로 정한다. 외움 확인 40건도 같은 방식으로 섞는다.
- seed: `crc32("main|<일련번호>|<회차>")`. 두 모델이 같은 값을 쓴다. 첫 시험의 seed는 설정 이름을 넣어 만들었으므로 값이 다르다.

## 실행

```sh
python3 -I eval/verdict-pilot3/scripts/run.py ...        # 직접 부르지 않는다. launch.py로 띄운다
python3 -I eval/verdict-pilot3/scripts/launch.py start .bench/verdict-pilot3 --max-tokens <N>
python3 -I eval/verdict-pilot3/scripts/launch.py status .bench/verdict-pilot3
python3 -I eval/verdict-pilot3/scripts/launch.py stop .bench/verdict-pilot3
```

- `start`는 `~/Library/LaunchAgents/local.maat.verdict-pilot3.plist`를 쓰고 올린다.
  - 로그인하면 띄운다(RunAtLoad). 0이 아닌 값으로 끝나거나 죽으면 60초 뒤 다시 띄운다(KeepAlive SuccessfulExit=false).
  - 돌 때는 `caffeinate -i`로 쉴 때 잠들기를 막는다. 덮개를 닫거나 맥이 꺼지면 그동안은 돌지 않는다. 깨거나 다시 로그인하면 이어 간다.
  - 부르던 회차는 버리고, 그 회차부터 다시 부른다.
- 이어 돌기: `results.jsonl`에 있는 회차는 건너뛴다. 같은 bench에 두 실행이 함께 쓰지 못하게 `run.pid`로 막는다. 앞 실행과 출력 상한이나 주소가 다르면 띄우지 않는다(`config.json`).
- 한도 초과(429): `retry-after` 초만큼 벽시계로 기다렸다 같은 회차를 다시 부른다. 연결 오류와 5xx는 10초부터 두 배씩 늘려(최대 10분) 다시 부른다. 둘 다 회차의 `retries`에 센다. 카드 등록이나 유료 전환은 하지 않는다.
- 다시 불러도 안 되는 오류(요청이 너무 큼, 인증 실패 등, 429·5xx 말고 4xx)는 `FATAL` 파일을 쓰고 멈춘다. 사람이 보고 지운 뒤 다시 띄운다.
- 다 끝나면 `DONE`을 쓰고 0으로 끝난다. 그 뒤 `stop`으로 에이전트를 내린다.
- 호출마다 남기는 것: 모델 이름(응답의 `model`), `system_fingerprint`, 응답 id, 끝난 때, 입력·출력·추론 토큰 수, 남은 한도 헤더.

### 시작 전 한 번 확인(채점에 넣지 않음)

```sh
just secret run python3 -I eval/verdict-pilot3/scripts/run.py eval/verdict-pilot3 .bench/verdict-pilot3 --probe --max-tokens <N>
```

가장 긴 입력(185031)을 모델마다 한 번 부른다. 결과는 `probe.jsonl`에 쓴다. 분당 한도 안에서 답이 끝나는지와 출력 상한을 보고, 정한 값을 #75에 적는다.

## 채점(`tally.py`)

```sh
python3 -I eval/verdict-pilot3/scripts/tally.py eval/verdict-pilot3 .bench/verdict-pilot3 --pilot1 .bench/verdict-pilot1 --table <결과표.md> --json <요약.json>
```

- 본 시험 240회가 모두 있지 않거나 겹친 회차가 있으면 점수를 내지 않고 끝낸다(종료 코드 2).
- 사건마다 3회 다수결로 정한다. 맞힌 회차가 2번 이상이면 맞힘이다. 읽을 수 없는 답과 출력 상한은 틀림이다.
- 주된 검정은 짝지은 맥니마 정확 검정이다. 한쪽(120b가 더 맞힘), 유의수준 0.05다. p = P(X ≥ b | n = b + c, 1/2)이고, b는 120b만 맞힌 사건, c는 20b만 맞힌 사건이다.
- 함께 적기만 하는 것:
  - 정답률 차와 95% 구간(사건 단위 부트스트랩 10,000번, seed 20261229)
  - 무효·유효별 점수, 쏠림(무효라 답한 비율이 80% 초과나 20% 미만)
  - 회차가 갈린 사건 수, 다시 부른 횟수, `system_fingerprint`가 바뀐 때
  - 첫 시험 로컬 결과(참고)
- 합격: 27건 이상, 무효·유효 각각 60% 이상, 끊긴 회차(출력 상한) 5% 이하.
- 결과마다 할 일은 사전 등록 댓글의 표를 그대로 출력한다.
- 외움 확인:
  - 묻는 것: 사건번호와 선고일만 주고 어떤 조례안을 다툰 사건인지 묻는다. 모르면 「모름」이라고 쓰게 한다.
  - 맞힘의 판정: 입력에 적힌 조례안 이름에서 가린 지역과 「조례안」, 「에 관한」 같은 말을 뺀 핵심을 만든다. 답이 그 핵심과 4자 이상(핵심이 4자보다 짧으면 그 길이만큼) 이어서 같으면 맞힘으로 표시한다.
  - 입력에 이름이 없는 사건(115095, 125992)이 「모름」이 아닌 답을 내면 사람이 보도록 따로 적는다.
  - 맞힌 사건을 뺀 점수를 함께 적는다. 합격 여부는 바꾸지 않는다.

## 가짜 답으로 끝까지 돌려 보기

```sh
python3 -I eval/verdict-pilot3/scripts/fake_groq.py 18765 &
python3 -I eval/verdict-pilot3/scripts/launch.py start <임시 폴더> --max-tokens 2048 --fake http://127.0.0.1:18765
python3 -I eval/verdict-pilot3/scripts/tally.py eval/verdict-pilot3 <임시 폴더> --pilot1 .bench/verdict-pilot1
python3 -I eval/verdict-pilot3/scripts/launch.py stop <임시 폴더>
```

2026-12-29에 돌려 본 결과는 PR 본문에 적는다.

## 데이터와 예외

- Groq에 보내는 것은 공개된 판결에서 만든 입력뿐이고, 지방자치단체 이름을 가렸다.
- Groq는 ADR-0004의 도쿄 예외에 들지 않는다. 이 시험 한 번만 허용하고 운영에는 쓰지 않는다(사전 등록 댓글). ADR-0004는 바꾸지 않는다.
- Groq 설정의 자료 보관 끄기(Zero Data Retention)는 사람이 콘솔에서 켠다.
