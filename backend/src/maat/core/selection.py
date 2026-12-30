"""엔진 2: 조문의 링크로 규범 그래프를 모으고 판정 입력에 넣을 조문을 고른다(#84).

설계는 #84의 설계안과 결정 댓글(사용자 승인, 2026-12-28)을 따른다.

- 모으기(ADR-0008 결정 3, ADR-0016): 조문에 적힌 링크 문구(인용·위임·
  준용·정의)만 간선으로 쓴다. 깊이나 개수로 자르지 않고 길의 종류로
  거른다. 조례가 직접 인용·준용한 조문에서 시작해 같은 법 안의 길과 준용은
  끝까지 따라가고, 다른 법령의 정의 조는 받되 거기서 더 따라가지 않는다(V1).
  다른 법령을 다시 인용해 퍼지는 길은 받지 않고 「여기서 멈춤」으로 남긴다.
  간 조문은 다시 가지 않는다. 깊이는 가장 짧은 깊이를 적는다(준용 간선은
  깊이를 더하지 않는다). 안전 정지(`SAFETY_NODES`)는 경보다. 닿으면 자르지
  않고 `GraphTooLarge`로 실패한다.
  못 가져온 링크는 지우지 않고 `미수집`과 까닭을 남긴다.
- 고르기(ADR-0008 결정 5, #84 2026-12-29 댓글): 판정 입력에는 쟁점에 닿는
  조문과 거기까지 가는 길만 넣는다. 조례가 직접 인용한 조문이 그 칸을
  규율하는 상위법 노드이고, 거기서 더 가는 길은 위임 사슬(같은 법의
  시행령·시행규칙), 준용, 정의 간선만 잇는다. 다른 법령을 다시 인용해
  퍼지는 길은 모은 그래프에만 두고 입력에는 넣지 않는다. 기본 노드(헌법과
  지방자치법의 조례 조항)와 발동한 카드가 늘 붙이는 조문을 더한다. 같은
  조의 다른 항은 조 단위로 받으므로 함께 들어가고, 링크가 닿은 항을 따로
  적는다.
- 같은 입력: 법령 위계, 법령 이름, 조 번호 차례로 늘어놓고 sha256을
  단다. 시간, 난수, 집합 순서에 기대지 않는다. 입력이 커도 자르지 않는다.

조문을 받는 일은 `Articles` 포트가 한다. 이 모듈은 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import hashlib
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Protocol

# 링크 대상의 법령 이름: 「…」, 붙여 쓴 이름(…법, …법률, …법 시행령, …규칙,
# …규정, 두 글자 법전 형법·민법·상법), 줄임말.
_NAME = (
    r"「(?P<q>[^」]{2,60})」"
    r"|(?P<b>(?:형법|민법|상법|[가-힣·ㆍ]{2,40}?(?:법률|법|규정|규칙))(?:\s?시행령|\s?시행규칙)?)"
)
# 장을 거쳐 조를 가리키는 꼴: 「형법 제8장 공무방해에 관한 죄중 제136조」.
_CHAPTER = r"(?:제\s*\d+\s*장(?:의\s*\d+)?[^「」\n.]{0,30}?(?:중|가운데)\s*)?"
_ART = (
    r"제\s*(?P<n>\d+)\s*조(?:\s*의\s*(?P<m>\d+))?"
    r"(?:\s*제\s*(?P<p>\d+)\s*항)?(?:\s*제\s*(?P<h>\d+)\s*호)?"
)
LINK = re.compile(
    rf"(?:(?:{_NAME})\s*(?:\([^)]{{0,40}}\))?\s*{_CHAPTER}|(?P<rel>같은\s*법\s*시행령|같은\s*법\s*시행규칙|같은\s*법|이\s*법|동법|법\s*시행령|법\s*시행규칙|시행령|시행규칙|영|법|규칙)\s*{_CHAPTER})?{_ART}"
)
# 「주차장법」(이하 "법"이라 한다), '혁신도시 … 특별법'(이하 '혁신도시법'이라 한다)
ALIAS = re.compile(
    r"[「‘'\"“](?P<full>[^」’'\"”]{2,80})[」’'\"”]\s*\(\s*이하\s*[‘'\"“「]?(?P<short>[^’'\"”」)]{1,20})[’'\"”」]?\s*(?:이?라|로)\s*한다\s*\)"
)
# 나열의 이음: 「제10조의2, 제17조 및 제19조」, 「제250조부터 제253조까지」,
# 「제253조까지의 죄 또는 그 미수죄, 제287조」, 「제292조(제287조부터 제289조까지의
# 규정에 해당하는 경우로 한정한다)ㆍ제293조」, 「제337조 전단ㆍ제338조」, 「제342조의
# 미수죄, 제347조」.
LIST_GAP = re.compile(
    r"\s*(?:까지|전단|후단|본문|단서)?\s*(?:의\s*(?:죄|미수죄|규정)[^「」()\n]{0,30}?)?\s*\)?\s*"
    r"(?:[,，ㆍ·(]|및|와|과|또는|이나|나|부터)\s*"
)
DELEGATE = re.compile(r"(대통령령|총리령|[가-힣]+부령|조례)(?:으로|로)\s*정")
RANK = {"헌법": 0, "법률": 1, "시행령": 2, "시행규칙": 3, "조례": 4}
# 안전 정지. 닿으면 자르지 않고 실패로 알린다(#84 2026-12-29 댓글).
SAFETY_NODES = 5000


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


class GraphTooLarge(Exception):  # noqa: N818
    """모으기가 안전 정지(SAFETY_NODES)에 닿음. 그래프를 자르지 않고 실패한다."""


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
    depth: dict[Ref, int] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    missing: dict[Ref, str] = field(default_factory=dict)
    open_links: list[Edge] = field(default_factory=list)
    untraced: list[Edge] = field(default_factory=list)
    stopped: list[Edge] = field(default_factory=list)  # 여기서 멈춤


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
    safety: int = SAFETY_NODES,
    follow: str = "경로",
) -> Graph:
    """start(조례 조문 또는 발췌)에서 링크를 따라 그래프를 모은다.

    깊이나 개수로 자르지 않고 길의 종류로 거른다(ADR-0016). follow가
    「경로」(기본)이면 start가 직접 인용·준용한 조문에서 시작해 같은 법
    안의 길(법·시행령·시행규칙, 같은 법의 다른 조)과 준용은 끝까지 따라간다.
    다른 법령의 정의 조는 받되 그 조의 링크는 따라가지 않고 `stopped`에
    남긴다(ADR-0016 V1). 그 조에 다른 길(같은 법의 길, 준용, 조례의 직접
    인용)로도 닿으면 따라간다. 다른 법령을 다시 인용하는 간선은 받지 않고
    `stopped`(여기서 멈춤)에 남긴다. 정의 조인지는 대상 법령의 조 제목
    목록으로 본다.
    「전부」이면 링크를 모두 따라간다(ADR-0008, 비교 측정용).

    max_hops는 측정에만 쓴다. 정수면 그 깊이까지만 받고 더 먼 링크는
    `untraced`(미추적)에 남긴다. 준용 간선은 깊이를 더하지 않는다. 깊이는
    0-1 너비 우선 탐색으로 가장 짧은 값을 적는다.

    Raises:
        GraphTooLarge: 받은 조문이 safety개를 넘으려 할 때. 경보다.
            자르지 않고 실패로 알린다.
    """
    if follow not in ("경로", "전부"):
        raise ValueError(f"follow는 경로 또는 전부: {follow}")
    defs: dict[str, set[str]] = {}

    def is_definition(law: str, no: str) -> bool:
        if law not in defs:
            try:
                table = src.titles(law, as_of)
            except Missing:
                table = {}
            defs[law] = {n for t, n in table.items() if t.replace(" ", "") == "정의"}
        return no in defs[law]

    g = Graph()
    g.nodes[start.ref] = start
    g.depth[start.ref] = 0
    als: dict[Ref, dict[str, str]] = {start.ref: alias}
    queue: deque[tuple[Ref, int]] = deque([(start.ref, 0)])
    seen_edges: set[tuple[Ref, Ref, str, str, str]] = set()
    # V1: 다른 법령의 정의 조로만 닿은 조. 꺼내도 링크를 따라가지 않는다.
    leaf: set[Ref] = set()
    leaf_stops: dict[Ref, list[Edge]] = {}  # 꺼낸 잎 조의 멈춘 링크
    while queue:
        ref, hop = queue.popleft()
        if hop != g.depth.get(ref):
            continue  # 더 짧은 깊이로 이미 다시 넣었다
        node = g.nodes[ref]
        if ref in leaf:
            leaf_stops[ref] = []
        for dst, kind, phrase, para in find_links(node.text, ref.law, als[ref]):
            if dst is None:
                key = (ref, ref, kind, phrase, para)
                if key not in seen_edges:
                    seen_edges.add(key)
                    g.open_links.append(Edge(ref, None, kind, phrase, para))
                continue
            if dst == ref:
                continue  # 조문 머리의 자기 번호
            if ref in leaf:
                leaf_stops[ref].append(Edge(ref, dst, kind, phrase, para))
                continue
            cross_def = False
            crossing = (
                follow == "경로"
                and ref != start.ref
                and kind != "준용"
                and _base_law(dst.law) != _base_law(ref.law)
            )
            if (
                crossing and dst not in g.nodes
            ):  # 다른 길로 이미 받은 조는 간선만 더한다
                if not is_definition(dst.law, dst.no):
                    key = (ref, dst, "멈춤", phrase, para)
                    if key not in seen_edges:
                        seen_edges.add(key)
                        g.stopped.append(Edge(ref, dst, kind, phrase, para))
                    continue
                kind = "정의"
                cross_def = True
            elif dst in leaf and not crossing:
                # 잎으로 받은 정의 조에 다른 길로도 닿았다. 이제 따라간다.
                leaf.discard(dst)
                if leaf_stops.pop(dst, None) is not None:
                    queue.append((dst, g.depth[dst]))
            nxt = hop if kind == "준용" else hop + 1
            edge = Edge(ref, dst, kind, phrase, para)
            key = (ref, dst, kind, phrase, para)
            if max_hops is not None and nxt > max_hops and dst not in g.depth:
                if key not in seen_edges:
                    seen_edges.add(key)
                    g.untraced.append(edge)
                continue
            if key not in seen_edges:
                seen_edges.add(key)
                g.edges.append(edge)
            if dst in g.missing:
                continue
            if dst not in g.nodes:
                if len(g.nodes) >= safety:
                    raise GraphTooLarge(
                        f"안전 정지 {safety}개에 닿음: {start.ref.label()}"
                    )
                try:
                    art = src.article(dst.law, dst.no, as_of)
                except Missing as e:
                    g.missing[dst] = str(e.args[0]) if e.args else "받지 못함"
                    continue
                g.nodes[dst] = art
                if cross_def and follow == "경로":
                    leaf.add(dst)
                # 법 조문 안의 「법」·「영」은 그 법과 그 시행령이다.
                base = _base_law(art.ref.law)
                als[dst] = {"영": base + " 시행령", "규칙": base + " 시행규칙"}
            if nxt < g.depth.get(dst, 1 << 30):
                g.depth[dst] = nxt
                if kind == "준용":
                    queue.appendleft((dst, nxt))
                else:
                    queue.append((dst, nxt))
    for stops in leaf_stops.values():
        for e in stops:
            key = (e.src, e.src if e.dst is None else e.dst, "멈춤", e.phrase, e.para)
            if key not in seen_edges:
                seen_edges.add(key)
                g.stopped.append(e)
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


def issue_paths(graph: Graph, start: Ref) -> tuple[set[Ref], list[Edge]]:
    """쟁점에 닿는 노드와 거기까지 가는 간선.

    조례(start)가 직접 인용·준용한 조문이 쟁점 칸을 규율하는 노드다.
    거기서는 위임 사슬(같은 법의 시행령·시행규칙), 준용, 정의 간선만 잇는다.
    """
    keep = {start}
    path: list[Edge] = []
    out: dict[Ref, list[Edge]] = {}
    for e in graph.edges:
        if e.dst is not None:
            out.setdefault(e.src, []).append(e)
    todo = [start]
    while todo:
        ref = todo.pop(0)
        for e in out.get(ref, []):
            if e.dst is None or e.dst not in graph.nodes:
                if e.src == start or _chain(e):
                    path.append(e)
                continue
            if not (e.src == start or _chain(e)):
                continue
            path.append(e)
            if e.dst not in keep:
                keep.add(e.dst)
                todo.append(e.dst)
    return keep, path


def _chain(e: Edge) -> bool:
    """조례 다음부터 이을 간선: 준용, 정의, 같은 법의 위임 사슬."""
    if e.kind in ("준용", "정의"):
        return True
    return e.dst is not None and _base_law(e.dst.law) == _base_law(e.src.law)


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
# 소관사무 카드는 지방자치법 「지방자치단체의 사무범위」를 늘 붙인다.
# #84 측정의 두 방향에서 모두 나온 조다(사용자 승인 2026-12-29).
# 판마다 조 번호가 달라 제목으로 찾는다.
CARDS = {
    "소관사무": Card("소관사무", (("지방자치법", "지방자치단체의 사무범위"),)),
}


@dataclass
class Selection:
    """판정 입력에 넣을 조문과 그 까닭."""

    articles: dict[Ref, Article]
    roles: dict[Ref, list[str]]
    linked_paras: dict[Ref, list[str]]
    missing: dict[Ref, str]
    open_links: list[Edge]
    path: list[Edge] = field(default_factory=list)
    stopped: list[Edge] = field(default_factory=list)  # 여기서 멈춤(기록용)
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
    src: Articles,
    graph: Graph,
    as_of: str,
    cards: tuple[Card, ...] = (),
    full: bool = False,
) -> Selection:
    """그래프에서 판정 입력을 고른다.

    쟁점 경로(`issue_paths`)의 노드, 기본 노드, cards가 붙이는 조문을 넣는다.
    full이면 모은 노드를 모두 넣는다(측정용).
    """
    arts: dict[Ref, Article] = {}
    roles: dict[Ref, list[str]] = {}
    paras: dict[Ref, list[str]] = {}
    start = next(r for r, d in graph.depth.items() if d == 0)
    if full:
        keep, path = set(graph.nodes), list(graph.edges)
    else:
        keep, path = issue_paths(graph, start)
    on_path = {e.dst for e in path}
    missing = {r: w for r, w in graph.missing.items() if full or r in on_path}
    open_links = [e for e in graph.open_links if full or e.src in keep]
    stopped = [e for e in graph.stopped if full or e.src in keep]

    def add(ref: Ref, art: Article, role: str) -> None:
        arts[ref] = art
        if role not in roles.setdefault(ref, []):
            roles[ref].append(role)

    for ref, art in graph.nodes.items():
        if ref in keep:
            add(ref, art, "조례" if art.kind == "조례" else "링크")
    for e in path:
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
        open_links,
        path,
        stopped,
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
