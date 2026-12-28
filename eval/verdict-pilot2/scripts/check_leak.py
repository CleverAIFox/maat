"""두 번째 시험의 누출 검사(maat#75 결정 댓글). 실행 전에 돌리고 결과(leak.json)를 커밋한다.

    python3 -I check_leak.py <maat 저장소>

하나라도 걸리면 끝 코드 1. 검사하는 것:
1. 판단 기준에 든 판례가 모두 후보 53건 안이고, 최종 시험 68건이 아니며, 그 사건보다 선고일이 이르고,
   그 사건 자신이나 같은 사건번호가 아닌지. 판례 수(셋 이하)와 글자 수(1,500자 이하).
2. 판단 기준의 글이 그 판례 판결요지의 글자 그대로인지(띄어쓰기를 빼고, 끝에 자른 표시 「…」를 빼고).
3. 만든 입력 전부(ga 40, na·da 각 240)에 첫 시험의 검사(pilot1 check_leak.check)를 그대로 건다:
   사건번호 꼴, 그 사건의 선고일, 당사자, 지방자치단체 이름, 조례안 부분의 결론·판단 말과 법원 말투,
   조례안 부분과 그 사건 판시사항·판결요지·주문의 판단 말이 든 겹침.
   na·da는 질문이 첫 시험과 달라 「질문이 한 번이 아님」만 빼고, 카드 질문이 한 번 있는지를 따로 본다.
4. 판단 기준 부분에 그 사건의 사건번호·당사자 이름이 있는지(3과 겹치지만 부분을 따로 적는다).
   장관 같은 국가기관 당사자는 법리 문장에 늘 나오므로 찾지 않는다(첫 시험과 같은 규칙).
참고(실패로 세지 않음): 판단 기준과 그 사건 판결요지가 띄어쓰기를 빼고 40자 넘게 겹치는 곳.
법원이 앞선 판결의 법리를 그대로 옮겨 쓰는 일이 흔해서 겹침 자체는 누출이 아니다. 몇 곳인지 적는다.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompts

OVERLAP = 40


def nospace(s):
    return re.sub(r"\s+", "", s or "")


def body(repo, i):
    return json.loads(
        (repo / f"data/prec/bodies/{i}.json").read_text(encoding="utf-8")
    )["PrecService"]


def main(repo):
    repo = Path(repo)
    crit = prompts.criteria()
    pool, final = set(crit["후보"]), set(crit["최종_시험"])
    limit, pick = crit["규칙"]["상한_자"], crit["규칙"]["판례_수"]
    cases = prompts.cases()
    report = {"사건": {}, "걸린_사건": 0, "입력_수": 0, "참고_겹침": 0}
    for c in cases:
        cid = c["id"]
        me = body(repo, cid)
        entry = crit["사건"][cid]
        hits, notes = [], []
        if len(entry["판단_기준"]) > pick:
            hits.append(f"판례 {len(entry['판단_기준'])}건(상한 {pick})")
        total = sum(len(t) for s in entry["판단_기준"] for t in s["항목"])
        if total > limit:
            hits.append(f"판단 기준 {total}자(상한 {limit})")
        mine = nospace(prompts.leak1.clean(me.get("판결요지")))
        for s in entry["판단_기준"]:
            src = body(repo, s["id"])
            if s["id"] not in pool:
                hits.append(f"후보 밖의 판례 {s['id']}")
            if s["id"] in final:
                hits.append(f"최종 시험 사건 {s['id']}")
            if s["id"] == cid or src["사건번호"].strip() == c["사건번호"]:
                hits.append(f"그 사건 자신 {s['id']}")
            if not src["선고일자"].strip() < c["선고일"]:
                hits.append(f"늦거나 같은 날 선고된 판례 {s['id']}({src['선고일자']})")
            gist = nospace(prompts.leak1.clean(src.get("판결요지")))
            for t in s["항목"]:
                if nospace(t.rstrip("…")) not in gist:
                    hits.append(f"{s['id']}: 판결요지에 없는 글 「{t[:30]}」")
                # 참고: 그 사건 판결요지와 긴 겹침
                flat = nospace(t)
                i = 0
                while i <= len(flat) - OVERLAP:
                    if flat[i : i + OVERLAP] in mine:
                        notes.append(f"{s['id']}: {flat[i : i + OVERLAP]}")
                        i += OVERLAP
                    else:
                        i += 1
        block = prompts.criteria_block(cid, c, crit)
        # 장관 같은 국가기관(이름에 지방자치단체가 없음)은 법리 문장에 늘 나오므로 첫 시험처럼 찾지 않는다.
        named = [w for w in (c["원고"], c["피고"]) if prompts.leak1.places({"원고": w, "피고": ""})]
        for who in named + [c["사건번호"]]:
            if nospace(who) and nospace(who) in nospace(block):
                hits.append(f"판단 기준 부분에 {who}")
        inputs = [("ga", None)] + [(k, q) for k in ("na", "da") for q in range(1, 7)]
        for cond, q in inputs:
            text = prompts.build(cid, cond, q, crit, c)
            report["입력_수"] += 1
            got = prompts.leak1.check(text, c, me)
            if cond != "ga":
                got = [h for h in got if h != "질문이 한 번이 아님"]
                card = prompts.CARDS[q - 1][1]
                if text.count(card) != 1 or text.count(prompts.CARD_FORMAT) != 1:
                    got.append("카드 질문이 한 번이 아님")
                if prompts.leak1.QUESTION in text:
                    got.append("첫 시험 질문이 남음")
            hits += [f"{cond}{q or ''}: {h}" for h in got]
        report["사건"][cid] = {"걸림": hits, "참고_겹침": notes}
        report["참고_겹침"] += len(notes)
        if hits:
            report["걸린_사건"] += 1
            print(f"{cid}: " + " / ".join(hits))
    dest = prompts.PILOT2 / "leak.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        f"걸린 사건 {report['걸린_사건']}/{len(cases)}, 입력 {report['입력_수']}개, "
        f"참고 겹침 {report['참고_겹침']}곳 → {dest.name}"
    )
    sys.exit(1 if report["걸린_사건"] else 0)


if __name__ == "__main__":
    main(*sys.argv[1:])
