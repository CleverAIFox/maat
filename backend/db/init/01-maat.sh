#!/bin/sh
# PostgreSQL을 처음 켤 때 한 번만 돈다(데이터 폴더가 비어 있을 때).
# 1) 바깥 접속은 판정 엔진 계정만 maat DB로 받는다. 관리 계정 postgres는 컨테이너 안 소켓으로만.
# 2) 판정 엔진 계정을 만들고 maat 스키마만 준다(ADR-0015 결정 2). app 스키마는 0.4.0에서 만든다.
set -eu

# 접속 규칙을 먼저 쓴다. 뒤 단계가 실패해도 넓은 규칙이 남지 않게 한다.
cat > "$PGDATA/pg_hba.conf" <<HBA
local   all   all                       trust
host    all   postgres     all          reject
host    maat  "$MAAT_DB_USER"  all      scram-sha-256
HBA

psql -v ON_ERROR_STOP=1 -v u="$MAAT_DB_USER" -v p="$MAAT_DB_PASSWORD" \
     --username postgres --dbname maat <<'SQL'
CREATE ROLE :"u" LOGIN PASSWORD :'p';
REVOKE ALL ON DATABASE maat FROM PUBLIC;
GRANT CONNECT ON DATABASE maat TO :"u";
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA maat AUTHORIZATION :"u";
ALTER ROLE :"u" SET search_path = maat;
SQL
