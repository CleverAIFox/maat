"""엔진 2 조문 고르기(#84) 단위 시험. 출처는 가짜다."""

from __future__ import annotations

import pytest

from maat.core.selection import (
    CARDS,
    Article,
    Card,
    GraphTooLarge,
    Missing,
    Ref,
    aliases,
    collect,
    find_links,
    select,
)

ORDINANCE = "시험 조례"
LAW = "주차장법"


class FakeLaw:
    """조문 몇 개만 가진 출처. 부른 횟수를 센다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.arts = {
            (LAW, "제9조"): Article(
                Ref(LAW, "제9조"),
                "노상주차장의 주차요금 징수 등",
                "① 주차요금을 받을 수 있다.\n"
                "③ 제8조의2제1항 각 호에 해당하는 경우 가산금을 받는다.",
            ),
            (LAW, "제8조의2"): Article(
                Ref(LAW, "제8조의2"),
                "주차행위 제한",
                "「도로교통법」 제2조제22호에 따른 긴급자동차는 제외한다.",
            ),
            ("도로교통법", "제2조"): Article(
                Ref("도로교통법", "제2조"), "정의", '22. "긴급자동차"란 …'
            ),
            (LAW, "제17조"): Article(
                Ref(LAW, "제17조"),
                "노외주차장의 관리",
                "정당한 사유 없이 거절하지 못한다.",
            ),
            ("대한민국헌법", "제117조"): Article(
                Ref("대한민국헌법", "제117조"), "", "법령의 범위안에서", "헌법"
            ),
            ("지방자치법", "제28조"): Article(
                Ref("지방자치법", "제28조"), "조례", "법령의 범위에서"
            ),
        }

    def article(self, law: str, no: str, as_of: str) -> Article:
        self.calls.append((law, no))
        if (law, no) not in self.arts:
            raise Missing("조문 찾지 못함")
        return self.arts[(law, no)]

    def titles(self, law: str, as_of: str) -> dict[str, str]:
        if law == "지방자치법":
            return {"목적": "제1조", "조례": "제28조"}
        if law == "도로교통법":
            return {"목적": "제1조", "정의": "제2조"}
        raise Missing("법령 이름 특정 안 됨")


def start(text: str) -> Article:
    return Article(Ref(ORDINANCE, "제6조"), "", text, "조례")


def test_aliases_and_relative_names() -> None:
    text = (
        '「주차장법」(이하 "법"이라 한다) 제3조제1항과 같은 법 시행령 제2조, '
        "법 제9조제3항에 따른다. 제4조를 본다."
    )
    al = aliases(text)
    assert al == {"법": LAW}
    got = [
        (d.label() if d else None, k, p)
        for d, k, _, p in find_links(text, ORDINANCE, al)
    ]
    assert ("주차장법 제3조", "인용", "제1항") in got
    assert ("주차장법 시행령 제2조", "인용", "") in got
    assert ("주차장법 제9조", "인용", "제3항") in got
    # 조례 안의 다른 조(제4조)는 따라가지 않는다.
    assert all(g[0] != f"{ORDINANCE} 제4조" for g in got)


def test_unknown_short_name_is_not_guessed() -> None:
    got = find_links("법 제160조에 따라", "조례안", {})
    assert got[0][0] is None and got[0][1] == "이름 특정 안 됨"


def test_follow_links_with_hop_limit_and_definition() -> None:
    src = FakeLaw()
    al = {"법": LAW}
    g1 = collect(src, start("법 제9조제3항에 따른 가산금"), "20261224", al, max_hops=1)
    assert set(g1.nodes) == {Ref(ORDINANCE, "제6조"), Ref(LAW, "제9조")}
    assert [e.dst for e in g1.untraced] == [Ref(LAW, "제8조의2")]
    g = collect(src, start("법 제9조제3항에 따른 가산금"), "20261224", al)
    assert Ref("도로교통법", "제2조") in g.nodes
    defs = [e for e in g.edges if e.kind == "정의"]
    assert [e.dst for e in defs] == [Ref("도로교통법", "제2조")]


def test_missing_is_kept_with_reason() -> None:
    g = collect(FakeLaw(), start("법 제99조에 따라"), "20261224", {"법": LAW})
    assert g.missing == {Ref(LAW, "제99조"): "조문 찾지 못함"}


def test_conformity_does_not_count_as_hop() -> None:
    src = FakeLaw()
    src.arts[(LAW, "제19조")] = Article(
        Ref(LAW, "제19조"), "부설주차장", "제17조를 준용한다."
    )
    g = collect(src, start("법 제19조에 따른"), "20261224", {"법": LAW}, max_hops=1)
    assert Ref(LAW, "제17조") in g.nodes
    assert any(e.kind == "준용" for e in g.edges)


def test_select_adds_base_by_title_and_is_deterministic() -> None:
    src = FakeLaw()
    g = collect(src, start("법 제9조제3항에 따른 가산금"), "20261224", {"법": LAW})
    s1 = select(src, g, "20261224")
    s2 = select(
        src,
        collect(src, start("법 제9조제3항에 따른 가산금"), "20261224", {"법": LAW}),
        "20261224",
    )
    assert s1.sha256 == s2.sha256
    assert "기본" in s1.roles[Ref("지방자치법", "제28조")]
    assert "기본" in s1.roles[Ref("대한민국헌법", "제117조")]
    assert s1.linked_paras[Ref(LAW, "제9조")] == ["제3항"]
    # 위계 차례: 헌법 → 법률 → 조례.
    heads = [line for line in s1.text.splitlines() if line.startswith("### ")]
    assert heads[0].startswith("### 대한민국헌법")
    assert heads[-1].startswith(f"### {ORDINANCE}")


def test_card_title_not_found_is_recorded() -> None:
    src = FakeLaw()
    g = collect(src, start("법 제9조"), "20261224", {"법": LAW})
    s = select(
        src, g, "20261224", (Card("견제와 균형", (("지방자치법", "없는 제목"),)),)
    )
    assert any("제목 찾지 못함" in w for w in s.missing.values())


def test_listed_articles_keep_the_law() -> None:
    text = (
        "법 제10조의2제1항, 제17조제2항 및 제19조의3제2항에 따른 주차장. 제4조를 본다."
    )
    got = [d.label() for d, *_ in find_links(text, ORDINANCE, {"법": LAW}) if d]
    assert got == ["주차장법 제10조의2", "주차장법 제17조", "주차장법 제19조의3"]


def test_range_and_chapter_keep_the_law() -> None:
    text = (
        "「형법」 제250조부터 제253조까지의 죄 또는 그 미수죄, "
        "제287조부터 제289조까지ㆍ제292조의 죄. "
        "형법 제8장 공무방해에 관한 죄중 제136조ㆍ제141조의 죄. 제5조를 본다. "
        "「형법」 제292조(제287조부터 제289조까지의 규정에 해당하는 경우로 "
        "한정한다)ㆍ제293조의 죄 또는 그 미수죄, 제297조. "
        "「형법」 제337조 전단ㆍ제338조 전단ㆍ제339조의 미수죄, 제347조. "
        "제6조의 규정에 따라"
    )
    got = [d.label() for d, *_ in find_links(text, LAW, {}) if d]
    assert got == [
        "형법 제250조",
        "형법 제253조",
        "형법 제287조",
        "형법 제289조",
        "형법 제292조",
        "형법 제136조",
        "형법 제141조",
        f"{LAW} 제5조",
        "형법 제292조",
        "형법 제287조",
        "형법 제289조",
        "형법 제293조",
        "형법 제297조",
        "형법 제337조",
        "형법 제338조",
        "형법 제339조",
        "형법 제347조",
        f"{LAW} 제6조",
    ]


def test_own_heading_is_not_a_link() -> None:
    src = FakeLaw()
    src.arts[(LAW, "제9조")] = Article(
        Ref(LAW, "제9조"), "주차요금", "제9조 (주차요금) 주차요금을 받는다."
    )
    g = collect(src, start("법 제9조"), "20261224", {"법": LAW})
    assert all(e.src != e.dst for e in g.edges)


def test_cycle_ends_and_nodes_appear_once() -> None:
    src = FakeLaw()
    src.arts[(LAW, "제1조")] = Article(Ref(LAW, "제1조"), "가", "제2조에 따른다.")
    src.arts[(LAW, "제2조")] = Article(Ref(LAW, "제2조"), "나", "제1조에 따른다.")
    g = collect(src, start("법 제1조"), "20261224", {"법": LAW})
    assert sorted(r.label() for r in g.nodes if r.law == LAW) == [
        f"{LAW} 제1조",
        f"{LAW} 제2조",
    ]


def test_depth_is_shortest_with_conformity() -> None:
    src = FakeLaw()
    src.arts[(LAW, "제1조")] = Article(Ref(LAW, "제1조"), "가", "제3조에 따른다.")
    src.arts[(LAW, "제2조")] = Article(Ref(LAW, "제2조"), "나", "제3조를 준용한다.")
    src.arts[(LAW, "제3조")] = Article(Ref(LAW, "제3조"), "다", "제4조에 따른다.")
    src.arts[(LAW, "제4조")] = Article(Ref(LAW, "제4조"), "라", "끝.")
    g = collect(src, start("법 제1조 및 법 제2조"), "20261224", {"법": LAW})
    # 제1조를 거치면 2, 제2조의 준용을 거치면 1이다. 가장 짧은 1을 적는다.
    assert g.depth[Ref(LAW, "제3조")] == 1
    assert g.depth[Ref(LAW, "제4조")] == 2


def test_safety_stop_fails_instead_of_cutting() -> None:
    with pytest.raises(GraphTooLarge):
        collect(FakeLaw(), start("법 제9조제3항"), "20261224", {"법": LAW}, safety=2)


def test_selection_keeps_issue_path_only() -> None:
    src = FakeLaw()
    src.arts[(LAW, "제17조")] = Article(
        Ref(LAW, "제17조"), "노외주차장의 관리", "「건축법」 제5조에 따른다."
    )
    src.arts[("건축법", "제5조")] = Article(
        Ref("건축법", "제5조"), "적용의 완화", "「도시계획법」 제3조에 따른다."
    )
    g = collect(
        src, start("법 제9조제3항과 법 제17조"), "20261224", {"법": LAW}, follow="전부"
    )
    assert Ref("건축법", "제5조") in g.nodes
    s = select(src, g, "20261224")
    # 같은 법의 사슬(제9조 → 제8조의2)과 정의는 들어간다.
    # 다른 법령을 다시 인용한 길은 빠진다.
    assert Ref(LAW, "제8조의2") in s.articles
    assert Ref("도로교통법", "제2조") in s.articles
    assert Ref("건축법", "제5조") not in s.articles
    assert all(e.dst in s.articles or e.dst in s.missing for e in s.path)
    assert Ref("건축법", "제5조") in select(src, g, "20261224", full=True).articles


def test_jurisdiction_card_attaches_scope_article() -> None:
    src = FakeLaw()
    src.arts[("지방자치법", "제13조")] = Article(
        Ref("지방자치법", "제13조"), "지방자치단체의 사무범위", "주민의 복지"
    )
    src.titles = lambda law, as_of: {  # type: ignore[method-assign]
        "조례": "제28조",
        "지방자치단체의 사무범위": "제13조",
    }
    g = collect(src, start("법 제9조"), "20261224", {"법": LAW})
    s = select(src, g, "20261224", (CARDS["소관사무"],))
    assert "소관사무" in s.roles[Ref("지방자치법", "제13조")]


def test_other_law_citation_stops_and_is_recorded() -> None:
    """다른 법령을 다시 인용하는 길은 받지 않고 「여기서 멈춤」으로 남긴다(ADR-0016)."""
    src = FakeLaw()
    src.arts[(LAW, "제17조")] = Article(
        Ref(LAW, "제17조"), "노외주차장의 관리", "「건축법」 제5조에 따른다."
    )
    src.arts[("건축법", "제5조")] = Article(
        Ref("건축법", "제5조"), "적용의 완화", "「도시계획법」 제3조에 따른다."
    )
    text = "법 제9조제3항과 법 제17조, 「건축법」 제5조"
    g = collect(src, start("법 제9조제3항과 법 제17조"), "20261224", {"법": LAW})
    assert Ref("건축법", "제5조") not in g.nodes
    assert ("건축법", "제5조") not in src.calls
    assert [(e.src, e.dst) for e in g.stopped] == [
        (Ref(LAW, "제17조"), Ref("건축법", "제5조"))
    ]
    # 다른 법령이어도 정의 조면 따라간다. 같은 법의 사슬도 따라간다.
    assert Ref("도로교통법", "제2조") in g.nodes
    assert Ref(LAW, "제8조의2") in g.nodes
    s = select(src, g, "20261224")
    assert [e.dst for e in s.stopped] == [Ref("건축법", "제5조")]
    # 조례가 직접 인용한 조문은 다른 법령이어도 받는다.
    g2 = collect(src, start(text), "20261224", {"법": LAW})
    assert Ref("건축법", "제5조") in g2.nodes
    assert [e.dst for e in g2.stopped] == [Ref("도시계획법", "제3조")]


def test_follow_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError):
        collect(FakeLaw(), start("법 제9조"), "20261224", {"법": LAW}, follow="무엇")


def test_other_law_definition_is_a_leaf() -> None:
    """다른 법령의 정의 조는 받되 더 따라가지 않는다(ADR-0016 V1).

    준용은 계속 따라간다.
    """
    src = FakeLaw()
    src.arts[("도로교통법", "제2조")] = Article(
        Ref("도로교통법", "제2조"),
        "정의",
        '22. "긴급자동차"란 제3조에 따른 자동차를 말한다. '
        "「자동차관리법」 제2조에 따른다.",
    )
    src.arts[("도로교통법", "제3조")] = Article(
        Ref("도로교통법", "제3조"), "긴급자동차", "…"
    )
    src.arts[(LAW, "제17조")] = Article(
        Ref(LAW, "제17조"), "노외주차장의 관리", "「건축법」 제5조를 준용한다."
    )
    src.arts[("건축법", "제5조")] = Article(
        Ref("건축법", "제5조"), "적용의 완화", "제6조에 따른다."
    )
    src.arts[("건축법", "제6조")] = Article(Ref("건축법", "제6조"), "적용", "…")
    g = collect(src, start("법 제9조제3항과 법 제17조"), "20261224", {"법": LAW})
    assert Ref("도로교통법", "제2조") in g.nodes
    assert ("도로교통법", "제3조") not in src.calls
    assert sorted(e.dst.label() for e in g.stopped if e.dst) == sorted(
        [Ref("도로교통법", "제3조").label(), Ref("자동차관리법", "제2조").label()]
    )
    # 준용한 다른 법령의 조와 그 법 안의 길은 따라간다.
    assert Ref("건축법", "제6조") in g.nodes


def test_definition_reached_another_way_is_followed() -> None:
    """조례가 정의 조를 직접 인용하면 잎이 아니다. 그 조의 같은 법 링크를 따라간다."""
    src = FakeLaw()
    src.arts[("도로교통법", "제2조")] = Article(
        Ref("도로교통법", "제2조"), "정의", '22. "긴급자동차"란 제3조에 따른 자동차'
    )
    src.arts[("도로교통법", "제3조")] = Article(
        Ref("도로교통법", "제3조"), "긴급자동차", "…"
    )
    g = collect(
        src, start("법 제9조제3항, 「도로교통법」 제2조"), "20261224", {"법": LAW}
    )
    assert Ref("도로교통법", "제3조") in g.nodes
    assert not [e for e in g.stopped if e.src == Ref("도로교통법", "제2조")]
