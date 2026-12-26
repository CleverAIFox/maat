# backend: Python 판정 엔진

ADR-0015의 판정 엔진이다. 지금은 첫 단계(#55)로 RabbitMQ 큐에서 가짜 작업을 받아 PostgreSQL에 저장한다.

## 켜고 돌리기

계정은 `just secret set`으로 키체인에 넣어 둔다(저장소 루트 PROJECT.md). 명령은 저장소 루트에서 친다.

```sh
just secret run docker compose up -d --wait                                     # PostgreSQL, RabbitMQ
just secret run uv run --directory backend python -m maat.entry.worker.consumer  # 소비자
just secret run uv run --directory backend python -m maat.entry.worker.publish ok # 가짜 작업 하나
just secret run uv run --directory backend pytest tests/integration -v -s         # 통합 시험(약 2분)
```

계정 없이 `uv run pytest`를 돌리면 통합 시험은 건너뛴다.

## 재전달 규칙

`src/maat/entry/worker/topology.py`의 머리 주석에 있다(ADR-0006).
