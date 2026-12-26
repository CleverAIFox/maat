# PROJECT.md

maat의 맥락이다. 에이전트는 [AGENTS.md](AGENTS.md)의 공통 규칙과 함께 이 파일을 읽는다.

이 파일은 프로젝트가 소유한다. 템플릿 갱신 때 덮어쓰지 않는다. 모든 저장소에 맞는 규칙은 여기가 아니라 aind 템플릿의 AGENTS.md에 올린다.

## 목적

서울시 조례와 상위법령 사이의 불일치를 찾아 근거와 함께 보여 주는 도구

## 용어

## 구조

## 이 저장소만의 규칙

### 로컬 DB와 RabbitMQ 계정

- PostgreSQL과 RabbitMQ의 계정은 웹에서 가입하는 계정이 아니다. 로컬 맥의 Docker 안에서 돌아가는 서버에 처음 켤 때 만드는 계정이다.
- 아이디와 비밀번호는 사람이 정해 `just secret set <이름>`으로 macOS 키체인에 넣는다. 이름은 `secrets.txt`의 `maat-db-user`, `maat-db-password`, `maat-rabbitmq-user`, `maat-rabbitmq-password`다.
- 값은 `just secret run <명령>`이 실행할 때만 환경 변수로 넘긴다. 저장소, `.env`, 에이전트가 만드는 파일에는 쓰지 않는다.
- 값은 외부 서버로 보내지 않는다. 받는 곳은 로컬 맥의 컨테이너뿐이고, 컨테이너의 포트는 로컬 맥 안(127.0.0.1)에만 연다.

### 통합 시험

- `.github/workflows/integration.yml`이 PR마다(Renovate PR 포함) PostgreSQL·RabbitMQ를 켜고 `backend/tests/integration`을 돌린다. 계정은 그 작업 안에서만 쓰고 사라지는 가짜 값이다.
- 필수 검사는 aind가 관리하는 `main` 룰셋(`.github/ruleset.json`)과 따로, 이 저장소의 `integration` 룰셋(`.github/ruleset-integration.json`)에 둔다. 템플릿 갱신이 `main` 룰셋을 덮어써도 이 검사는 남는다.
- 룰셋을 바꿨으면 저장소 루트에서 적용한다: `gh api -X PUT repos/{owner}/{repo}/rulesets/<id> --input .github/ruleset-integration.json`(처음이면 `-X POST repos/{owner}/{repo}/rulesets`). id는 `gh api repos/{owner}/{repo}/rulesets`로 본다.
