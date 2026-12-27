"""사건 40건(1차 20, 2차 20)을 고른다(maat#75 확정 댓글).

    python3 -I pick.py <cases.json> <picks.json> [<빼는 사건.json>]

- 대상: 결론이 무효나 유효인 사건(각하 제외).
- 유효는 선고일이 이른 차례로 고른다(1차 10건, 그다음 2차 10건).
- 유효 하나마다 아직 안 쓴 무효 가운데 선고일이 가장 가까운 것을 짝으로 고른다. 거리가 같으면 일련번호가 작은 것.
- 같은 날 같은 원고·피고 사건은 한 건만: 이미 고른 사건과 선고일·원고·피고가 모두 같은 무효는 건너뛰고 다음으로
  가까운 것을 고른다(확정 댓글의 143659·143660·143661. 원고·피고만 같은 사건까지 넓히지는 않았다).
  이름의 띄어쓰기는 무시한다(「인천광역시 의회」 = 「인천광역시의회」).
- 빼는 사건(상위법 원문을 구하지 못한 사건 등): {"일련번호": "까닭"}. 유효면 다음 유효로, 무효면 다음으로 가까운 무효로 바뀐다.
"""

import json
import sys
from datetime import date
from pathlib import Path


def d(s):
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def key(c):
    return (c["선고일"], c["원고"].replace(" ", ""), c["피고"].replace(" ", ""))


def main(src, out, drop_path=None):
    cases = [
        c
        for c in json.loads(Path(src).read_text(encoding="utf-8"))
        if c["결론"] in ("무효", "유효")
    ]
    drop = json.loads(Path(drop_path).read_text(encoding="utf-8")) if drop_path else {}
    valid = sorted(
        (c for c in cases if c["결론"] == "유효"),
        key=lambda c: (c["선고일"], int(c["id"])),
    )
    void = [c for c in cases if c["결론"] == "무효"]
    picked, used, log = [], set(), []
    parties = set()
    vi = iter(valid)
    for rnd in (1, 2):
        for pair in range(1, 11):
            for v in vi:
                if v["id"] in drop:
                    log.append(f"{rnd}차 짝{pair}: 유효 {v['id']} 뺌({drop[v['id']]})")
                    continue
                break
            else:
                sys.exit("유효 사건이 모자란다")
            for c in sorted(
                void,
                key=lambda c: (
                    abs((d(c["선고일"]) - d(v["선고일"])).days),
                    int(c["id"]),
                ),
            ):
                if c["id"] in used:
                    continue
                if c["id"] in drop:
                    log.append(f"{rnd}차 짝{pair}: 무효 {c['id']} 뺌({drop[c['id']]})")
                    used.add(c["id"])
                    continue
                if key(c) in parties:
                    log.append(
                        f"{rnd}차 짝{pair}: 무효 {c['id']} 건너뜀(선고일·원고·피고가 이미 고른 사건과 같음: {c['선고일']} {c['원고']} 대 {c['피고']})"
                    )
                    continue
                break
            else:
                sys.exit("무효 사건이 모자란다")
            for x in (v, c):
                used.add(x["id"])
                parties.add(key(x))
                picked.append(dict(x, 회차=rnd, 짝=pair))
    Path(out).write_text(
        json.dumps({"사건": picked, "기록": log}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    for x in picked:
        print(
            x["회차"],
            x["짝"],
            x["결론"],
            x["id"],
            x["사건번호"],
            x["선고일"],
            x["의결일"],
            x["원고"],
            "|",
            x["피고"],
        )
    print("\n".join(log))


if __name__ == "__main__":
    main(*sys.argv[1:])
