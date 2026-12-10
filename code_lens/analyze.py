"""파이썬 소스를 ast로 분석해 '사실'만 담은 의미 표현(JSON으로 바꿀 수 있는 dict)을 만든다.

여기서 만드는 값은 모두 코드 구조에서 기계적으로 확인한 것이다(source="ast").
사람이 읽는 이름과 문장은 describe.py가 따로 붙인다.

찾는 의미 패턴
- accumulate(누적): total = 0 / for ...: total += x,  sum(x for ...)
- count(카운팅):    count = 0 / for ...: count += 1, sum(1 for ...)
- filter(필터):     result = [] / for ...: if 조건: result.append(x),  [x for ... if 조건]
- search(검색):     for ...: if 조건: return x,  next((x for ... if 조건), 기본값)
- exists(존재 확인): for ...: if 조건: return True,  any(조건 for ...)
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SCHEMA = "code-lens/0.1"

Fact = dict[str, Any]
# (조건 코드, 조건이 적힌 줄 범위, 다른 조건과 and로 이을 때 괄호가 필요한가)
Guard = tuple[str, list[int], bool]

_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_LOOPS = (ast.For, ast.AsyncFor, ast.While)
_LOOSE = (ast.BoolOp, ast.IfExp, ast.Lambda, ast.NamedExpr)  # not/and보다 약하게 묶이는 식


# ---------------------------------------------------------------- 작은 도구


def split_lines(text: str) -> list[str]:
    """파이썬이 줄 번호를 세는 방식(\\n, \\r\\n, \\r)대로 나눈다."""
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def attach_source(tree: ast.AST, lines: list[str]) -> None:
    """한 줄짜리 노드마다 원본에 적힌 글자 그대로를 붙여 둔다. code()가 이걸 먼저 쓴다."""
    encoded = [line.encode("utf-8") for line in lines]
    for node in ast.walk(tree):
        line, end = getattr(node, "lineno", None), getattr(node, "end_lineno", None)
        if line is not None and line == end and getattr(node, "end_col_offset", None) is not None:
            node._source_text = encoded[line - 1][node.col_offset:node.end_col_offset].decode("utf-8")


def span(*nodes: ast.AST) -> list[int]:
    """노드들이 차지하는 [시작 줄, 끝 줄]."""
    return [min(n.lineno for n in nodes), max(n.end_lineno or n.lineno for n in nodes)]


def code(node: ast.AST) -> str:
    """원본에 적힌 그대로의 코드. 여러 줄에 걸친 노드는 ast.unparse로 한 줄로 만든다."""
    text = getattr(node, "_source_text", None)
    return text if text is not None else ast.unparse(node)


def guard_of(test: ast.expr) -> Guard:
    loose = isinstance(test, _LOOSE) and not (isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And))
    return code(test), span(test), loose


def negated_guard(test: ast.expr) -> Guard:
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        text, _, loose = guard_of(test.operand)
        return text, span(test), loose
    inner = code(test)
    return (f"not ({inner})" if isinstance(test, _LOOSE) else f"not {inner}"), span(test), False


def is_one(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and not isinstance(node.value, bool) and node.value == 1


def is_true(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def is_empty_list(node: ast.expr) -> bool:
    if isinstance(node, ast.List):
        return not node.elts
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "list"
        and not node.args
    )


def names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def assigned_name(stmt: ast.stmt) -> tuple[str, ast.expr] | None:
    """`이름 = 값` 꼴이면 (이름, 값)."""
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        return stmt.targets[0].id, stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
        return stmt.target.id, stmt.value
    return None


def added(stmt: ast.stmt) -> tuple[str, ast.expr] | None:
    """`이름 += 값` 또는 `이름 = 이름 + 값` 꼴이면 (이름, 더하는 값)."""
    if isinstance(stmt, ast.AugAssign) and isinstance(stmt.op, ast.Add) and isinstance(stmt.target, ast.Name):
        return stmt.target.id, stmt.value
    pair = assigned_name(stmt)
    if pair:
        name, value = pair
        if (
            isinstance(value, ast.BinOp)
            and isinstance(value.op, ast.Add)
            and isinstance(value.left, ast.Name)
            and value.left.id == name
        ):
            return name, value.right
    return None


def appended(stmt: ast.stmt) -> tuple[str, ast.expr] | None:
    """`이름.append(값)` 꼴이면 (이름, 값)."""
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        func = stmt.value.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "append"
            and isinstance(func.value, ast.Name)
            and len(stmt.value.args) == 1
        ):
            return func.value.id, stmt.value.args[0]
    return None


def child_blocks(stmt: ast.stmt) -> Iterator[list[ast.stmt]]:
    """문장 안에 든 문장 목록들(본문, else, except 등). 안쪽 함수·클래스 정의 안으로는 들어가지 않는다."""
    if isinstance(stmt, _SCOPES):
        return
    for name in ("body", "orelse", "finalbody"):
        block = getattr(stmt, name, None)
        if isinstance(block, list) and block:
            yield block
    for handler in getattr(stmt, "handlers", []):
        yield handler.body
    for case in getattr(stmt, "cases", []):
        yield case.body


def all_blocks(block: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    yield block
    for stmt in block:
        for sub in child_blocks(stmt):
            yield from all_blocks(sub)


# ---------------------------------------------------------------- 패턴 사실 만들기


def make_pattern(kind: str, form: str, steps: list[Fact | None], around: list[int]) -> Fact:
    steps = [s for s in steps if s]
    starts = [around[0], *(s["lines"][0] for s in steps)]
    ends = [around[1], *(s["lines"][1] for s in steps)]
    return {
        "kind": kind,
        "form": form,
        "source": "ast",
        "lines": [min(starts), max(ends)],
        "steps": steps,
    }


def init_step(stmt: ast.stmt | None) -> Fact | None:
    if stmt is None:
        return None
    return {"role": "init", "code": code(stmt), "lines": span(stmt)}


def source_step(iterable: ast.expr, item: ast.expr) -> Fact:
    return {"role": "source", "code": code(iterable), "item": code(item), "lines": span(iterable)}


def condition_step(guards: list[Guard]) -> Fact | None:
    if not guards:
        return None
    if len(guards) == 1:
        text = guards[0][0]
    else:
        text = " and ".join(f"({t})" if loose else t for t, _, loose in guards)
    lines = [min(g[1][0] for g in guards), max(g[1][1] for g in guards)]
    return {"role": "condition", "code": text, "lines": lines}


def result_step(name: str, returned: dict[str, ast.Return]) -> Fact | None:
    """반복이 끝난 뒤 그 이름을 반환하면 결과 단계를 만든다."""
    ret = returned.get(name)
    if ret is None:
        return None
    return {"role": "result", "code": name, "returned": True, "lines": span(ret)}


# ---------------------------------------------------------------- for 반복문 패턴


def loop_effects(block: list[ast.stmt], guards: list[Guard], out: list) -> None:
    """반복문 본문을 훑어 (문장, 그 문장을 감싼 조건들, 문장이 든 블록)을 모은다.

    `if 조건: continue` 뒤에 오는 문장에는 `not 조건`을 조건으로 붙인다.
    안쪽 반복문은 따로 분석하므로 들어가지 않는다.
    """
    guards = list(guards)
    for stmt in block:
        if isinstance(stmt, ast.If):
            if len(stmt.body) == 1 and isinstance(stmt.body[0], ast.Continue) and not stmt.orelse:
                guards.append(negated_guard(stmt.test))
                continue
            loop_effects(stmt.body, [*guards, guard_of(stmt.test)], out)
            if stmt.orelse:
                loop_effects(stmt.orelse, [*guards, negated_guard(stmt.test)], out)
        elif not isinstance(stmt, (*_LOOPS, *_SCOPES)):
            out.append((stmt, guards, block))


def loop_patterns(
    loop: ast.For,
    before: list[ast.stmt],
    after: list[ast.stmt],
    returned: dict[str, ast.Return],
) -> list[Fact]:
    inits: dict[str, ast.stmt] = {}
    for stmt in before:
        pair = assigned_name(stmt)
        if pair:
            inits[pair[0]] = stmt

    item_names = names_in(loop.target)
    source = source_step(loop.iter, loop.target)
    around = span(loop)
    effects: list = []
    loop_effects(loop.body, [], effects)

    patterns = []
    for stmt, guards, block in effects:
        condition = condition_step(guards)

        if (pair := added(stmt)) and pair[0] in inits:
            name, value = pair
            action = {"role": "action", "code": code(value), "into": name, "lines": span(stmt)}
            patterns.append(make_pattern(
                "count" if is_one(value) else "accumulate", "for",
                [init_step(inits[name]), source, condition, action, result_step(name, returned)],
                around,
            ))

        elif (pair := appended(stmt)) and pair[0] in inits and condition:
            name, value = pair
            if not is_empty_list(assigned_name(inits[name])[1]):
                continue
            action = {
                "role": "action", "code": code(value), "into": name,
                "transformed": code(value) != code(loop.target), "lines": span(stmt),
            }
            patterns.append(make_pattern(
                "filter", "for",
                [init_step(inits[name]), source, condition, action, result_step(name, returned)],
                around,
            ))

        elif isinstance(stmt, ast.Return) and stmt.value is not None and condition:
            # 조건에 맞는 항목을 만나면 바로 돌려준다 → 검색 / 존재 확인
            if is_true(stmt.value):
                kind = "exists"
            elif names_in(stmt.value) & item_names:
                kind = "search"
            else:
                continue  # 'error' 같은 상관없는 값을 돌려주는 조기 종료는 검색이 아니다
            fallback = None
            if after and isinstance(after[0], ast.Return):
                value = after[0].value
                fallback = {"role": "fallback", "code": code(value) if value else "None", "lines": span(after[0])}
            action = {"role": "action", "code": code(stmt.value), "into": None, "returned": True, "lines": span(stmt)}
            patterns.append(make_pattern(kind, "for", [source, condition, action, fallback], around))

        elif (pair := assigned_name(stmt)) and condition and any(isinstance(s, ast.Break) for s in block):
            # 찾으면 변수에 담고 break → 검색 / 존재 확인
            name, value = pair
            if is_true(value):
                kind = "exists"
            elif names_in(value) & item_names:
                kind = "search"
            else:
                continue
            action = {"role": "action", "code": code(value), "into": name, "lines": span(stmt)}
            patterns.append(make_pattern(
                kind, "for",
                [init_step(inits.get(name)), source, condition, action, result_step(name, returned)],
                around,
            ))

    return patterns


# ---------------------------------------------------------------- 한 줄짜리 패턴


def context_step(node: ast.AST, parents: dict[ast.AST, ast.AST], returned: dict[str, ast.Return]) -> Fact | None:
    """식이 바로 반환되거나 변수에 저장되면 결과 단계를 만든다."""
    parent = parents.get(node)
    if isinstance(parent, ast.Return):
        return {"role": "result", "code": None, "returned": True, "lines": span(parent)}
    if isinstance(parent, (ast.Assign, ast.AnnAssign)):
        pair = assigned_name(parent)
        if pair:
            return {"role": "result", "code": pair[0], "returned": pair[0] in returned, "lines": span(parent)}
    return None


def comprehension_patterns(fn: ast.AST, returned: dict[str, ast.Return]) -> list[Fact]:
    parents = {child: parent for parent in ast.walk(fn) for child in ast.iter_child_nodes(parent)}
    patterns: list[Fact] = []
    used: set[ast.AST] = set()

    for call in ast.walk(fn):
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in ("sum", "next", "any")
            and call.args
            and isinstance(call.args[0], (ast.GeneratorExp, ast.ListComp))
            and len(call.args[0].generators) == 1
        ):
            continue
        comp = call.args[0]
        gen = comp.generators[0]
        used.add(comp)
        source = source_step(gen.iter, gen.target)
        guards = [guard_of(c) for c in gen.ifs]
        result = context_step(call, parents, returned)
        name = call.func.id

        if name == "sum":
            action = {"role": "action", "code": code(comp.elt), "into": None, "lines": span(comp.elt)}
            kind = "count" if is_one(comp.elt) else "accumulate"
            steps = [source, condition_step(guards), action, result]
        elif name == "next":
            action = {"role": "action", "code": code(comp.elt), "into": None, "lines": span(comp.elt)}
            fallback = None
            if len(call.args) > 1:
                fallback = {"role": "fallback", "code": code(call.args[1]), "lines": span(call.args[1])}
            kind = "search"
            steps = [source, condition_step(guards), action, result, fallback]
        else:  # any(조건 for x in xs)
            kind = "exists"
            steps = [source, condition_step([*guards, guard_of(comp.elt)]), result]
        patterns.append(make_pattern(kind, name, steps, span(call)))

    for node in ast.walk(fn):
        if isinstance(node, ast.ListComp) and node not in used and len(node.generators) == 1:
            gen = node.generators[0]
            if not gen.ifs:
                continue  # 조건 없이 모양만 바꾸는 건 '변환' 패턴(아직 안 다룸)
            action = {
                "role": "action", "code": code(node.elt), "into": None,
                "transformed": code(node.elt) != code(gen.target), "lines": span(node.elt),
            }
            patterns.append(make_pattern(
                "filter", "listcomp",
                [source_step(gen.iter, gen.target), condition_step([guard_of(c) for c in gen.ifs]),
                 action, context_step(node, parents, returned)],
                span(node),
            ))
    return patterns


# ---------------------------------------------------------------- 실행 구조 (L3)


def block_fact(kind: str, stmts: list[ast.stmt], detail: str | None = None) -> Fact:
    fact: Fact = {"kind": kind, "lines": span(*stmts), "nodes": structure(stmts)}
    if detail is not None:
        fact["detail"] = detail
    return fact


def is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def structure(block: list[ast.stmt]) -> list[Fact]:
    return [structure_node(s) for i, s in enumerate(block) if not (i == 0 and is_docstring(s))]


def structure_node(stmt: ast.stmt) -> Fact:
    node: Fact = {"type": "other", "lines": span(stmt)}
    blocks: list[Fact] = []
    match stmt:
        case ast.For() | ast.AsyncFor():
            node.update(type="loop", iter=code(stmt.iter), item=code(stmt.target))
            blocks.append(block_fact("body", stmt.body))
            if stmt.orelse:
                blocks.append(block_fact("else", stmt.orelse))
        case ast.While():
            node.update(type="while", test=code(stmt.test))
            blocks.append(block_fact("body", stmt.body))
            if stmt.orelse:
                blocks.append(block_fact("else", stmt.orelse))
        case ast.If():
            node.update(type="if", test=code(stmt.test))
            blocks.append(block_fact("then", stmt.body))
            if stmt.orelse:
                blocks.append(block_fact("else", stmt.orelse))
        case ast.Try() | ast.TryStar():
            node.update(type="try")
            blocks.append(block_fact("try", stmt.body))
            for h in stmt.handlers:
                blocks.append(block_fact("except", h.body, code(h.type) if h.type else None))
            if stmt.orelse:
                blocks.append(block_fact("else", stmt.orelse))
            if stmt.finalbody:
                blocks.append(block_fact("finally", stmt.finalbody))
        case ast.With() | ast.AsyncWith():
            node.update(type="with", items=", ".join(code(i) for i in stmt.items))
            blocks.append(block_fact("body", stmt.body))
        case ast.Match():
            node.update(type="match", subject=code(stmt.subject))
            for case in stmt.cases:
                label = code(case.pattern) + (f" if {code(case.guard)}" if case.guard else "")
                blocks.append(block_fact("case", case.body, label))
        case ast.Return():
            node.update(type="return", value=code(stmt.value) if stmt.value else None)
        case ast.Raise():
            node.update(type="raise", value=code(stmt.exc) if stmt.exc else None)
        case ast.Assign() | ast.AnnAssign():
            node.update(type="assign", code=code(stmt))
        case ast.AugAssign():
            node.update(type="update", code=code(stmt))
        case ast.Expr(value=ast.Call()):
            node.update(type="call", code=code(stmt.value))
        case ast.Break():
            node.update(type="break")
        case ast.Continue():
            node.update(type="continue")
        case ast.Pass():
            node.update(type="pass")
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            node.update(type="def", name=stmt.name)
        case _:
            node.update(code=code(stmt))
    if blocks:
        node["blocks"] = blocks
    return node


# ---------------------------------------------------------------- 함수와 파일


def params_of(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    a = fn.args
    names = [p.arg for p in (*a.posonlyargs, *a.args)]
    if a.vararg:
        names.append("*" + a.vararg.arg)
    names += [p.arg for p in a.kwonlyargs]
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    return names


def calls_of(fn: ast.AST, class_name: str | None, known: set[str]) -> list[str]:
    called = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in known:
            called.add(func.id)
        elif (
            class_name
            and isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in ("self", "cls")
            and f"{class_name}.{func.attr}" in known
        ):
            called.add(f"{class_name}.{func.attr}")
    return sorted(called)


def analyze_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str, class_name: str | None, known: set[str]
) -> Fact:
    returns = sorted((n for n in ast.walk(fn) if isinstance(n, ast.Return)), key=lambda n: n.lineno)
    returned: dict[str, ast.Return] = {}
    for ret in returns:
        if isinstance(ret.value, ast.Name):
            returned.setdefault(ret.value.id, ret)

    patterns: list[Fact] = []
    for block in all_blocks(fn.body):
        for i, stmt in enumerate(block):
            if isinstance(stmt, ast.For):
                patterns += loop_patterns(stmt, block[:i], block[i + 1:], returned)
    patterns += comprehension_patterns(fn, returned)
    patterns.sort(key=lambda p: (p["lines"][0], p["lines"][1]))

    return {
        "name": name,
        "kind": "method" if class_name else "function",
        "params": params_of(fn),
        "lines": span(fn),
        "docstring": ast.get_docstring(fn),
        "returns": [{"code": code(r.value) if r.value else None, "lines": span(r)} for r in returns],
        "calls": calls_of(fn, class_name, known),
        "patterns": [{"id": f"p{i}", **p} for i, p in enumerate(patterns, 1)],
        "structure": structure(fn.body),
        "ai_label": None,  # AI 추론 자리. 아직 연결하지 않았다.
    }


def analyze_source(text: str, filename: str = "<memory>") -> Fact:
    tree = ast.parse(text, filename=filename)
    lines = split_lines(text)
    attach_source(tree, lines)
    defs: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, str | None]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.append((node, node.name, None))
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defs.append((item, f"{node.name}.{item.name}", node.name))

    known = {name for _, name, _ in defs}
    functions = [analyze_function(fn, name, cls, known) for fn, name, cls in defs]
    by_name = {f["name"]: f for f in functions}
    for f in functions:
        f["called_by"] = []
    for f in functions:
        for callee in f["calls"]:
            by_name[callee]["called_by"].append(f["name"])

    return {
        "schema": SCHEMA,
        "language": "python",
        "file": filename,
        "lines": lines,
        "functions": functions,
    }


def analyze_file(path: Path) -> Fact:
    return analyze_source(path.read_text(encoding="utf-8"), path.as_posix())
