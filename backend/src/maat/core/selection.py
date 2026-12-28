"""엔진 2: 조문의 링크로 규범 그래프를 모으고 판정 입력에 넣을 조문을 고른다(#84).

설계는 #84의 설계안과 결정 댓글(사용자 승인, 2026-12-28)을 따른다.

- 모으기: 조문에 적힌 링크 문구(인용·위임·준용·정의)만 간선으로
  쓴다. 닿은 조문을 기준일 문안으로 받아 그 안의 링크를 다시 따라간다.
  간 조문은 다시 가지 않는다. 깊이는 max_hops로 정한다(None이면 제한
  없음). 못 가져온 링크는 지우지 않고 `미수집`과 까닭을 남긴다.
- 고르기: 조례 조문, 링크로 닿은 조문 전부, 기본 노드(헌법과
  지방자치법의 조례 조항), 카드가 늘 붙이는 조문. 같은 조의 다른 항은
  조 단위로 받으므로 함께 들어가고, 링크가 닿은 항을 따로 적는다.
  쟁점 칸(#40)으로 더 좁히는 일은 아직 하지 않는다.
- 같은 입력: 법령 위계, 법령 이름, 조 번호 차례로 늘어놓고 sha256을
  단다. 시간, 난수, 집합 순서에 기대지 않는다. 입력이 커도 자르지 않는다.

조문을 받는 일은 `Articles` 포트가 한다. 이 모듈은 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Protocol

# 링크 대상의 법령 이름: 「…」, 붙여 쓴 이름(…법, …법률, …법 시행령, …규칙,
# …규정), 줄임말.
_NAME = (
    r"「(?P<q>[^」]{2,60})」"
    r"|(?P<b>[가-힣·ㆍ]{2,40}?(?:법률|법|규정|규칙)(?:\s?시행령|\s?시행규칙)?)"
)
_ART = (
    r"제\s*(?P<n>\d+)\s*조(?:\s*의\s*(?P<m>\d+))?"
    r"(?:\s*제\s*(?P<p>\d+)\s*항)?(?:\s*제\s*(?P<h>\d+)\s*호)?"
)
LINK = re.compile(
    rf"(?:(?:{_NAME})\s*(?:\([^)]{{0,40}}\))?\s*|(?P<rel>같은\s*법\s*시행령|같은\s*법\s*시행규칙|같은\s*법|이\s*법|동법|법\s*시행령|법\s*시행규칙|시행령|시행규칙|영|법|규칙)\s*)?{_ART}"
)
# 「주차장법」(이하 "법"이라 한다), '혁신도시 … 특별법'(이하 '혁신도시법'이라 한다)
ALIAS = re.compile(
    r"[「‘'\"“](?P<full>[^」’'\"”]{2,80})[」’'\"”]\s*\(\s*이하\s*[‘'\"“「]?(?P<short>[^’'\"”」)]{1,20})[’'\"”」]?\s*(?:이?라|로)\s*한다\s*\)"
)
LIST_GAP = re.compile(r"\s*(?:[,，ㆍ·]|및|와|과|또는|이나|나)\s*")
DELEGATE = re.compile(r"(대통령령|총리령|[가-힣]+부령|조례)(?:으로|로)\s*정")
RANK = {"헌법": 0, "법률": 1, "시행령": 2, "시행규칙": 3, "조례": 4}
MAX_NODES = 200


class Articles(Protocol):
    """조문을 기준일 문안으로 주는 출처."""

    def article(self, law: str, no: str, as_of: str) -> Article:
        """법령 law의 조 no를 기준일 as_of의 시행본으로 준다.

        Raises:
            Missing: 받지 못했을 때. 까닭을 담는다.
        """
        ...

    def titles(self, law: str, as_of: str) -> dict[str, str]:
        """기준일 시행본의 {조 제목: 조 번호}."""
        ...


class Missing(Exception):  # noqa: N818
    """조문을 받지 못함.

    args[0]이 까닭이다(조문 찾지 못함, 법령 이름 특정 안 됨, 시행 전, 받지 못함).
    """


@dataclass(frozen=True, order=True)
class Ref:
    """조 단위의 조문 자리."""

    law: str
    no: str

    def label(self) -> str:
        """「법령 제N조」."""
        return f"{self.law} {self.no}"


@dataclass(frozen=True)
class Article:
    """받은 조문 하나(조 단위)."""

    ref: Ref
    title: str
    text: str
    kind: str = "법률"  # 헌법·법률·시행령·시행규칙·조례
    version: str = ""  # 시행일자 등
    names: tuple[str, ...] = ()  # 같은 법령의 다른 이름(당시 이름 등)


@dataclass(frozen=True)
class Edge:
    """링크 하나. dst가 None이면 대상 조가 특정되지 않은 링크(하위법령 위임 등)다."""

    src: Ref
    dst: Ref | None
    kind: str  # 인용·위임·준용·정의
    phrase: str
    para: str = ""  # 「제3항」처럼 링크가 닿은 항·호


@dataclass
class Graph:
    """모은 그래프."""

    nodes: dict[Ref, Article] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    missing: dict[Ref, str] = field(default_factory=dict)
    open_links: list[Edge] = field(default_factory=list)
    untraced: list[Edge] = field(default_factory=list)


def kind_of(law: str) -> str:
    """법령 이름으로 위계를 어림한다."""
    s = law.replace(" ", "")
    if s == "대한민국헌법" or s == "헌법":
        return "헌법"
    if s.endswith("시행규칙") or s.endswith("규칙"):
        return "시행규칙"
    if s.endswith("시행령") or s.endswith("령") or s.endswith("규정"):
        return "시행령"
    if "조례" in s:
        return "조례"
    return "법률"


def number(no: str) -> tuple[int, int]:
    """「제8조의2」를 (8, 2)로. 차례를 정하는 데 쓴다."""
    m = re.match(r"제(\d+)조(?:의(\d+))?", no)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (10**6, 0)


def aliases(text: str) -> dict[str, str]:
    """글 안에서 정의한 줄임말 {줄임말: 법령 이름}."""
    out: dict[str, str] = {}
    for m in ALIAS.finditer(text):
        full, short = m.group("full").strip(), m.group("short").strip()
        if re.search(r"(법률|법|령|규칙|규정)$", full):
            out[short] = full
    return out


def _base_law(law: str) -> str:
    return re.sub(r"\s*(시행령|시행규칙)$", "", law)


def find_links(
    text: str, here: str, alias: dict[str, str]
) -> list[tuple[Ref | None, str, str, str]]:
    """글에서 링크를 찾는다.

    Returns:
        [(대상 조, 종류, 문구, 항·호)]. 대상이 없는 위임은 대상 조가 None이다.

    Args:
        text: 조문(또는 조례안 발췌) 글.
        here: 이 글이 속한 법령. 이름 없이 「제N조」만 쓰면 이 법령의 조다.
            조례이면 「법」은 alias로 푼다.
        alias: 줄임말. 「법」「영」「규칙」과 글에서 정의한 줄임말.
    """
    out: list[tuple[Ref | None, str, str, str]] = []
    last = ""
    prev_law, prev_end = "", -1
    for m in LINK.finditer(text):
        name = (m.group("q") or m.group("b") or "").strip()
        rel = re.sub(r"\s", "", m.group("rel") or "")
        if name:
            law = alias.get(name, name)
        elif rel in ("같은법", "동법"):
            law = last or here
        elif rel in ("같은법시행령", "같은법시행규칙"):
            law = _base_law(last or here) + " " + rel[3:]
        elif rel == "이법":
            law = here
        elif rel in (
            "법",
            "영",
            "규칙",
            "법시행령",
            "법시행규칙",
            "시행령",
            "시행규칙",
        ):
            if rel in alias:
                law = alias[rel]
            elif rel in ("시행령", "시행규칙"):
                law = _base_law(last or here) + " " + rel
            elif rel in ("법시행령", "법시행규칙") and "법" in alias:
                law = alias["법"] + " " + rel[1:]
            else:
                law = ""
        elif prev_law and LIST_GAP.fullmatch(text[prev_end : m.start()]):
            # 나열은 앞 법령을 잇는다:
            # 「법 제10조의2제1항, 제17조제2항 및 제19조의3제2항」
            law = prev_law
        else:
            law = here
        prev_law, prev_end = law, m.end()
        no = f"제{m.group('n')}조" + (f"의{m.group('m')}" if m.group("m") else "")
        para = (f"제{m.group('p')}항" if m.group("p") else "") + (
            f"제{m.group('h')}호" if m.group("h") else ""
        )
        tail = text[m.end() : m.end() + 40]
        kind = "준용" if re.match(r"[^.。]{0,30}준용", tail) else "인용"
        if not law:
            out.append((None, "이름 특정 안 됨", m.group(0), para))
            continue
        if kind_of(law) == "조례" and law == here:
            continue  # 조례 안의 다른 조는 따라가지 않는다
        last = law if name or rel in ("같은법", "동법", "이법") else last
        out.append((Ref(law.strip(), no), kind, m.group(0).strip(), para))
    for m in DELEGATE.finditer(text):
        if m.group(1) != "조례":
            out.append((None, "위임", m.group(0), ""))
    return out


def collect(
    src: Articles,
    start: Article,
    as_of: str,
    alias: dict[str, str],
    max_hops: int | None = None,
) -> Graph:
    """start(조례 조문 또는 발췌)에서 링크를 따라 그래프를 모은다.

    max_hops가 None이면 깊이 제한이 없다(설계안). 정수면 시작에서 그
    홉까지만 받고, 더 먼 링크는 받지 않고 `untraced`(미추적)에 남긴다.
    준용 간선은 홉으로 세지 않는다(시범 2판 규칙). 어느 쪽이든
    MAX_NODES에서 멈추고 남은 것은 미수집으로 둔다.
    """
    g = Graph()
    g.nodes[start.ref] = start
    queue: list[tuple[Article, dict[str, str], int]] = [(start, alias, 0)]
    while queue:
        node, al, hop = queue.pop(0)
        here = node.ref.law
        for dst, kind, phrase, para in find_links(node.text, here, al):
            if dst is None:
                g.open_links.append(Edge(node.ref, None, kind, phrase, para))
                continue
            edge = Edge(node.ref, dst, kind, phrase, para)
            nxt = hop if kind == "준용" else hop + 1
            if dst in g.nodes or dst in g.missing:
                g.edges.append(edge)
                continue
            if max_hops is not None and nxt > max_hops:
                g.untraced.append(edge)
                continue
            g.edges.append(edge)
            if len(g.nodes) >= MAX_NODES:
                g.missing[dst] = f"노드 상한 {MAX_NODES}"
                continue
            try:
                art = src.article(dst.law, dst.no, as_of)
            except Missing as e:
                g.missing[dst] = str(e.args[0]) if e.args else "받지 못함"
                continue
            g.nodes[dst] = art
            # 법 조문 안의 「법」·「영」은 그 법과 그 시행령이다.
            base = _base_law(art.ref.law)
            queue.append(
                (art, {"영": base + " 시행령", "규칙": base + " 시행규칙"}, nxt)
            )
    # 정의: 「정의」 조로 닿은 간선은 용어 뜻으로 본다.
    g.edges = [
        Edge(e.src, e.dst, "정의", e.phrase, e.para)
        if e.dst in g.nodes
        and g.nodes[e.dst].title.replace(" ", "") == "정의"
        and e.kind == "인용"
        else e
        for e in g.edges
    ]
    return g


@dataclass(frozen=True)
class Card:
    """검사 카드가 늘 붙이는 조문: (법령, 조 제목).

    조 번호는 기준일 판의 제목으로 찾는다.
    """

    name: str
    attach: tuple[tuple[str, str], ...]


# 기본 노드(설계안 1-3): 헌법과 지방자치법의 조례 조항. 지방자치법은 판마다
# 조 번호가 달라(제15조 → 제22조 → 제28조) 제목 「조례」로 찾는다.
BASE = Card("기본", (("대한민국헌법", "117"), ("지방자치법", "조례")))


@dataclass
class Selection:
    """판정 입력에 넣을 조문과 그 까닭."""

    articles: dict[Ref, Article]
    roles: dict[Ref, list[str]]
    linked_paras: dict[Ref, list[str]]
    missing: dict[Ref, str]
    open_links: list[Edge]
    text: str = ""
    sha256: str = ""


def resolve(src: Articles, card: Card, as_of: str) -> list[tuple[Ref | None, str]]:
    """카드의 (법령, 제목)을 기준일 판의 조로 푼다. 헌법은 조 번호를 그대로 쓴다."""
    out: list[tuple[Ref | None, str]] = []
    for law, title in card.attach:
        if title.isdigit():
            out.append((Ref(law, f"제{title}조"), ""))
            continue
        try:
            table = src.titles(law, as_of)
        except Missing as e:
            out.append(
                (None, f"{law} 「{title}」: {e.args[0] if e.args else '받지 못함'}")
            )
            continue
        hits = sorted(
            (
                no
                for t, no in table.items()
                if t.replace(" ", "") == title.replace(" ", "")
            ),
            key=number,
        )
        out.append(
            (Ref(law, hits[0]), "")
            if hits
            else (None, f"{law} 「{title}」: 제목 찾지 못함")
        )
    return out


def select(
    src: Articles, graph: Graph, as_of: str, cards: tuple[Card, ...] = ()
) -> Selection:
    """그래프에서 판정 입력을 고른다.

    시작 노드, 링크로 닿은 노드, 기본 노드, 카드 조문을 넣는다.
    """
    arts: dict[Ref, Article] = {}
    roles: dict[Ref, list[str]] = {}
    paras: dict[Ref, list[str]] = {}
    missing = dict(graph.missing)

    def add(ref: Ref, art: Article, role: str) -> None:
        arts[ref] = art
        if role not in roles.setdefault(ref, []):
            roles[ref].append(role)

    for ref, art in graph.nodes.items():
        add(ref, art, "조례" if art.kind == "조례" else "링크")
    for e in graph.edges:
        if e.dst in arts:
            if e.kind == "정의":
                add(e.dst, arts[e.dst], "용어 뜻")
            if e.para and e.para not in paras.setdefault(e.dst, []):
                paras[e.dst].append(e.para)
    for card in (BASE, *cards):
        for ref, why in resolve(src, card, as_of):
            if ref is None:
                missing[Ref(card.name, why)] = why
                continue
            if ref not in arts:
                try:
                    arts[ref] = src.article(ref.law, ref.no, as_of)
                except Missing as e:
                    missing[ref] = str(e.args[0]) if e.args else "받지 못함"
                    continue
            add(ref, arts[ref], card.name)
    sel = Selection(
        arts,
        roles,
        {k: sorted(v) for k, v in paras.items()},
        missing,
        list(graph.open_links),
    )
    sel.text = render(sel)
    sel.sha256 = hashlib.sha256(sel.text.encode()).hexdigest()
    return sel


def order(ref: Ref, art: Article) -> tuple[int, str, tuple[int, int]]:
    """늘어놓는 차례: 위계, 법령 이름, 조 번호."""
    return (RANK.get(art.kind, 9), ref.law, number(ref.no))


def render(sel: Selection) -> str:
    """판정 입력 글. 늘 같은 차례로 쓴다."""
    parts = []
    for ref, art in sorted(sel.articles.items(), key=lambda x: order(*x)):
        roles = "·".join(sel.roles.get(ref, []))
        paras = sel.linked_paras.get(ref)
        note = (
            f" [{roles}"
            + (f"; 링크가 닿은 곳 {', '.join(paras)}" if paras else "")
            + "]"
        )
        head = (
            f"### {ref.label()}"
            + (f" ({art.title})" if art.title else "")
            + (f" 시행 {art.version}" if art.version else "")
        )
        parts.append(head + note + "\n" + art.text.strip())
    if sel.missing:
        parts.append(
            "### 미수집\n"
            + "\n".join(
                f"- {r.label()}: {why}" for r, why in sorted(sel.missing.items())
            )
        )
    if sel.open_links:
        parts.append(
            "### 대상이 특정되지 않은 링크\n"
            + "\n".join(
                f"- {e.src.label()}: {e.kind} 「{e.phrase}」" for e in sel.open_links
            )
        )
    return "\n\n".join(parts) + "\n"
