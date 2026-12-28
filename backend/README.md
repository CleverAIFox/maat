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

## 원문 모으기(브론즈, #83)

법제처 원응답을 `maat.bronze_response`에 jsonb 그대로 둔다. 요청 하나(출처, 동작, 인자)에 한 줄이고, 같은 요청은 다시 받지 않는다. 저장 전에 OC 키를 지운다.

```sh
# 조례 하나(자치법규일련번호)와 거기 걸린 상위법 조문의 기준일 문안. --article로 조례 조를 고른다
just secret run uv run --directory backend python -m maat.entry.collect ordinance --mst 2171833 --date 20200101 --article 제4조
# 판례 본문(판결문 전문). 법제처 Open API로 받고 키체인의 law-oc를 쓴다
just secret run uv run --directory backend python -m maat.entry.collect precedent --id 172734
```

- 조례의 판은 자치법규일련번호가, 상위법 조문의 판은 기준일이 정한다(ADR-0007).
- 판례는 law-mcp가 판결문을 잘라 주므로 Open API로 받는다. 뒤에 판단 기준을 뽑는 데 쓴다.

## 인용 검증(#85)

`maat.core.citations.verify`가 판정자가 댄 법령 조문·조례 조문·판례를 원문으로 확인하고, `decide`가 하나라도 없으면 보류(근거를 지어냄, 다음 단계 L2→L3), 출처 장애로 확인하지 못했으면 보류(자료 빠짐)로 바꾼다(vault 「maat 판단 보류와 재시도 정책」 2-1·4절). 법령 문구는 판정 기준일의 판과 견준다. 받은 원응답은 브론즈에 남는다.

## 재전달 규칙

`src/maat/entry/worker/topology.py`의 머리 주석에 있다(ADR-0006).
