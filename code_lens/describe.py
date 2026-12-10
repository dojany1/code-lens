"""analyze.py가 만든 사실에 한국어 이름과 문장을 붙인다.

여기서 붙는 문장은 모두 정해진 문장 틀(규칙)에 사실을 끼워 넣은 것이라 source="rule"이다.
사실 자체는 바꾸지 않고 label/text/name 같은 표시용 필드만 더한다.
다른 언어로 설명하려면 이 파일만 바꾸면 된다.
"""

from __future__ import annotations

from typing import Any

Fact = dict[str, Any]

PATTERN_NAMES = {
    "accumulate": "누적",
    "count": "카운팅",
    "filter": "필터",
    "search": "검색",
    "exists": "존재 확인",
}

FORM_NAMES = {
    "for": "for 반복문",
    "sum": "sum() 한 줄",
    "next": "next() 한 줄",
    "any": "any() 한 줄",
    "listcomp": "리스트 컴프리헨션",
}

ACTION_LABELS = {
    "accumulate": "더하기",
    "count": "세기",
    "filter": "모으기",
    "search": "찾으면",
    "exists": "있으면",
}

RESULT_NOUNS = {"accumulate": "합계를", "count": "개수를", "filter": "목록을"}  # 조사까지 포함

STRUCTURE_LABELS = {
    "loop": "반복",
    "while": "반복",
    "if": "판단",
    "try": "시도",
    "with": "자원 사용",
    "match": "판단",
    "return": "반환",
    "raise": "예외 발생",
    "assign": "저장",
    "update": "갱신",
    "call": "호출",
    "break": "멈춤",
    "continue": "건너뜀",
    "pass": "통과",
    "def": "정의",
    "other": "기타",
}

MAX_CODE = 70


def b(text: str | None) -> str:
    """코드 조각을 백틱으로 감싼다. 뷰어가 백틱 안을 코드 글꼴로 보여 준다."""
    if text and len(text) > MAX_CODE:
        text = text[: MAX_CODE - 1] + "…"
    return f"`{text}`"


# ---------------------------------------------------------------- 패턴


def step_label(kind: str, step: Fact) -> str:
    role = step["role"]
    if role == "action":
        if kind == "search" and step.get("returned"):
            return "찾으면 반환"
        return ACTION_LABELS[kind]
    if role == "result":
        return "반환" if step.get("returned") else "결과"
    return {"init": "초기값", "source": "대상", "condition": "선택", "fallback": "없으면"}[role]


def step_note(step: Fact) -> str | None:
    if step["role"] == "source":
        return f"각 {b(step['item'])}"
    if step["role"] == "action" and step.get("into"):
        return f"→ {b(step['into'])}"
    return None


def pattern_sentence(p: Fact) -> str:
    s = {step["role"]: step for step in p["steps"]}
    src, cond, act, res, fb = (s.get(r) for r in ("source", "condition", "action", "result", "fallback"))
    each = f"{b(src['code'])}의 각 {b(src['item'])}"
    kind = p["kind"]

    if kind == "accumulate":
        where = f"{each} 중 {b(cond['code'])}인 것에 대해" if cond else f"{each}에 대해"
        into = f"{b(act['into'])}에 더함" if act.get("into") else "모두 더함"
        text = f"{where} {b(act['code'])} 값을 {into}"
    elif kind == "count":
        text = f"{each} 중 {b(cond['code'])}인 것의 개수를 셈" if cond else f"{b(src['code'])}의 항목 개수를 셈"
    elif kind == "filter":
        text = f"{each} 중 {b(cond['code'])}인 것만 골라"
        if act.get("transformed"):
            text += f" {b(act['code'])} 값을"
        text += f" {b(act['into'])} 목록에 모음" if act.get("into") else " 새 목록으로 만듦"
    elif kind == "search":
        text = f"{each} 중 {b(cond['code'])}인 첫 번째 것을 찾음" if cond else f"{b(src['code'])}의 첫 번째 항목을 찾음"
        if act.get("returned") or (res and res.get("returned") and res.get("code") is None):
            text += f" → {b(act['code'])} 값을 돌려줌"
        elif act.get("into"):
            text += f" → {b(act['code'])} 값을 {b(act['into'])}에 담고 반복을 멈춤"
        elif res and res.get("code"):
            text += f" → {b(act['code'])} 값을 {b(res['code'])}에 저장"
        if fb:
            text += f" (없으면 {b(fb['code'])})"
        elif s.get("init"):
            text += f" (없으면 초기값 {b(s['init']['code'])} 그대로)"
        return text
    else:  # exists
        text = f"{each} 중 {b(cond['code'])}인 것이 하나라도 있는지 확인"
        if fb:
            text += f" (없으면 {b(fb['code'])})"
        elif res and res.get("returned"):
            text += " → 참/거짓을 돌려줌"
        return text

    if res and res.get("returned"):
        text += f" → {RESULT_NOUNS[kind]} 돌려줌"
    return text


def describe_pattern(p: Fact) -> None:
    p["name"] = PATTERN_NAMES[p["kind"]]
    p["form_label"] = FORM_NAMES[p["form"]]
    for step in p["steps"]:
        step["label"] = step_label(p["kind"], step)
        if note := step_note(step):
            step["note"] = note
    p["summary"] = {"text": pattern_sentence(p), "source": "rule"}


def is_final(p: Fact) -> bool:
    """패턴의 결과가 함수의 반환값으로 나가는가."""
    return any(s.get("returned") for s in p["steps"])


# ---------------------------------------------------------------- 실행 구조


def block_label(parent_type: str, block: Fact) -> str | None:
    kind = block["kind"]
    if kind == "body":
        return None
    if kind == "then":
        return "참이면"
    if kind == "else":
        return {"if": "아니면", "try": "예외가 없으면"}.get(parent_type, "끝까지 반복하면")
    if kind == "try":
        return "시도"
    if kind == "except":
        return f"예외 {b(block['detail'])} 발생 시" if block.get("detail") else "예외 발생 시"
    if kind == "finally":
        return "마지막에 항상"
    if kind == "case":
        return f"{b(block['detail'])}인 경우"
    return None


def node_text(n: Fact) -> str:
    t = n["type"]
    if t == "loop":
        return f"{b(n['iter'])}의 각 {b(n['item'])}"
    if t == "while":
        return f"{b(n['test'])}인 동안"
    if t == "if":
        return f"{b(n['test'])}인가?"
    if t == "try":
        return "예외가 날 수 있는 구간"
    if t == "with":
        return b(n["items"])
    if t == "match":
        return f"{b(n['subject'])} 값에 따라"
    if t in ("return", "raise"):
        return b(n["value"]) if n.get("value") else ("값 없이 끝냄" if t == "return" else "예외를 다시 던짐")
    if t == "break":
        return "반복을 멈춤"
    if t == "continue":
        return "다음 항목으로 넘어감"
    if t == "pass":
        return "아무것도 하지 않음"
    if t == "def":
        return b(n["name"])
    return b(n.get("code"))


def describe_node(n: Fact) -> None:
    n["label"] = STRUCTURE_LABELS[n["type"]]
    n["text"] = node_text(n)
    for block in n.get("blocks", []):
        block["label"] = block_label(n["type"], block)
        for child in block["nodes"]:
            describe_node(child)


# ---------------------------------------------------------------- 함수와 파일


def describe_function(fn: Fact) -> None:
    for p in fn["patterns"]:
        describe_pattern(p)
    for node in fn["structure"]:
        describe_node(node)

    purpose: list[Fact] = []
    if fn["docstring"]:
        purpose.append({"text": fn["docstring"].strip().splitlines()[0], "source": "docstring"})
    main = [p for p in fn["patterns"] if is_final(p)] or fn["patterns"]
    for p in main:
        purpose.append({"text": p["summary"]["text"], "source": "rule", "lines": p["lines"]})
    fn["purpose"] = purpose


def describe(data: Fact) -> Fact:
    """analyze_source/analyze_file 결과에 표시용 필드를 붙여 그대로 돌려준다."""
    for fn in data["functions"]:
        describe_function(fn)
    return data
