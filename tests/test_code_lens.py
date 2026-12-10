import ast
import json
from pathlib import Path

import pytest

from code_lens.analyze import analyze_file, analyze_source
from code_lens.describe import describe
from code_lens.render import render_html

EXAMPLE = Path(__file__).parent.parent / "examples" / "shop.py"


@pytest.fixture(scope="module")
def shop():
    data = describe(analyze_file(EXAMPLE))
    return {f["name"]: f for f in data["functions"]}


def only_pattern(fn):
    assert len(fn["patterns"]) == 1, fn["patterns"]
    return fn["patterns"][0]


def steps(pattern):
    return {s["role"]: s for s in pattern["steps"]}


def patterns_of(source):
    return describe(analyze_source(source))["functions"][0]["patterns"]


# ---------------------------------------------------------------- 패턴 찾기


def test_loop_accumulate_with_condition(shop):
    p = only_pattern(shop["paid_total"])
    s = steps(p)
    assert (p["kind"], p["form"]) == ("accumulate", "for")
    assert s["init"]["code"] == "total = 0"
    assert s["source"]["code"] == "orders" and s["source"]["item"] == "order"
    assert s["condition"]["code"] == 'order["paid"]'
    assert s["action"]["code"] == 'order["amount"]' and s["action"]["into"] == "total"
    assert s["result"]["returned"] is True


def test_same_meaning_from_different_syntax(shop):
    loop, short = only_pattern(shop["paid_total"]), only_pattern(shop["paid_total_short"])
    assert loop["kind"] == short["kind"] == "accumulate"
    assert steps(loop)["condition"]["code"] == steps(short)["condition"]["code"]
    assert steps(loop)["action"]["code"] == steps(short)["action"]["code"]


def test_same_pattern_in_different_domains(shop):
    xp, cart = only_pattern(shop["total_xp"]), only_pattern(shop["cart_total"])
    assert xp["kind"] == cart["kind"] == "accumulate"
    assert [s["role"] for s in xp["steps"]] == [s["role"] for s in cart["steps"]]
    assert steps(cart)["action"]["code"] == 'item["price"] * item["qty"]'  # total = total + ... 꼴


def test_count(shop):
    p = only_pattern(shop["count_unpaid"])
    assert p["kind"] == "count"
    assert steps(p)["condition"]["code"] == 'not order["paid"]'


def test_filter_after_continue_guard(shop):
    p = only_pattern(shop["expensive_items"])
    assert p["kind"] == "filter"
    assert steps(p)["condition"]["code"] == 'not item["price"] < limit'
    assert steps(p)["action"]["transformed"] is False


def test_filter_comprehension_with_transform(shop):
    p = only_pattern(shop["cheap_names"])
    assert (p["kind"], p["form"]) == ("filter", "listcomp")
    assert steps(p)["action"]["transformed"] is True


@pytest.mark.parametrize("name", ["find_order", "find_order_short"])
def test_search_with_fallback(shop, name):
    p = only_pattern(shop[name])
    assert p["kind"] == "search"
    assert steps(p)["condition"]["code"] == 'order["id"] == order_id'
    assert steps(p)["fallback"]["code"] == "None"


def test_exists(shop):
    p = only_pattern(shop["has_refund"])
    assert p["kind"] == "exists"
    assert steps(p)["condition"]["code"] == 'order["refunded"]'


def test_search_with_break():
    src = (
        "def first_negative(xs):\n"
        "    found = None\n"
        "    for x in xs:\n"
        "        if x < 0:\n"
        "            found = x\n"
        "            break\n"
        "    return found\n"
    )
    (p,) = patterns_of(src)
    assert p["kind"] == "search"
    assert steps(p)["init"]["code"] == "found = None"
    assert steps(p)["result"]["returned"] is True


@pytest.mark.parametrize(
    "src",
    [
        # 반복은 하지만 아는 모양이 아님
        "def f(xs):\n    for x in xs:\n        print(x)\n",
        # 항목과 상관없는 값을 돌려주는 조기 종료는 검색이 아님
        "def f(xs):\n    for x in xs:\n        if x < 0:\n            return 'error'\n    return 'ok'\n",
        # 반복 전에 초기화하지 않은 변수에 더하는 건 누적으로 보지 않음
        "def f(xs, total):\n    for x in xs:\n        total += x\n    return total\n",
        # 조건 없이 모으기만 하는 건 필터가 아님
        "def f(xs):\n    out = []\n    for x in xs:\n        out.append(x * 2)\n    return out\n",
    ],
)
def test_no_false_patterns(src):
    assert patterns_of(src) == []


# ---------------------------------------------------------------- 함수 정보


def test_plain_function_keeps_docstring_and_structure(shop):
    fn = shop["checkout"]
    assert fn["patterns"] == []
    assert fn["purpose"] == [{"text": "장바구니를 결제하고 남은 잔액을 돌려준다.", "source": "docstring"}]
    assert [n["type"] for n in fn["structure"]] == ["assign", "if", "call", "return"]
    assert fn["structure"][1]["blocks"][0]["nodes"][0]["type"] == "raise"


def test_calls_and_called_by(shop):
    assert shop["checkout"]["calls"] == ["cart_total"]
    assert shop["report"]["calls"] == ["count_unpaid", "paid_total"]
    assert shop["paid_total"]["called_by"] == ["report"]


def test_every_meaning_links_to_lines_inside_its_function(shop):
    for fn in shop.values():
        lo, hi = fn["lines"]
        for p in fn["patterns"]:
            assert lo <= p["lines"][0] <= p["lines"][1] <= hi
            for s in p["steps"]:
                assert p["lines"][0] <= s["lines"][0] <= s["lines"][1] <= p["lines"][1], (fn["name"], s)


def test_sentences_are_marked_as_rule(shop):
    for fn in shop.values():
        for p in fn["patterns"]:
            assert p["source"] == "ast"
            assert p["summary"]["source"] == "rule"
        assert fn["ai_label"] is None


# ---------------------------------------------------------------- HTML


def test_html_embeds_data_safely():
    data = describe(analyze_source('def f():\n    return "</script><!--"\n', "tricky.py"))
    page = render_html(data)
    marker = 'type="application/json">'
    start = page.index(marker) + len(marker)
    end = page.index("</script>", start)
    assert json.loads(page[start:end]) == data


# ---------------------------------------------------------------- 조건 합치기


def test_nested_conditions_keep_their_meaning():
    src = (
        "def f(xs):\n"
        "    n = 0\n"
        "    for x in xs:\n"
        "        if x > 0 or x == -1:\n"
        "            if not (x > 10 and x < 20):\n"
        "                n += x\n"
        "    return n\n"
    )
    (p,) = patterns_of(src)
    cond = steps(p)["condition"]["code"]
    assert cond == "(x > 0 or x == -1) and not (x > 10 and x < 20)"
    ast.parse(cond, mode="eval")  # 합친 조건도 올바른 파이썬 식이어야 한다


def test_else_branch_negates_compound_condition():
    src = (
        "def f(xs):\n"
        "    out = []\n"
        "    for x in xs:\n"
        "        if x < 0 or x > 9:\n"
        "            pass\n"
        "        else:\n"
        "            out.append(x)\n"
        "    return out\n"
    )
    (p,) = patterns_of(src)
    assert p["kind"] == "filter"
    assert steps(p)["condition"]["code"] == "not (x < 0 or x > 9)"


def test_code_is_shown_as_written_in_source(shop):
    lines = describe(analyze_file(EXAMPLE))["lines"]
    for fn in shop.values():
        for p in fn["patterns"]:
            for s in p["steps"]:
                if s["role"] in ("init", "action") and s.get("code"):
                    written = "\n".join(lines[s["lines"][0] - 1 : s["lines"][1]])
                    assert s["code"] in written, (fn["name"], s)
