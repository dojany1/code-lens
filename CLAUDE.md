# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

code-lens is an experiment toward a VS Code extension that helps vibe coders read AI-written code by grouping it into meaning units (accumulate, filter, search, …) and showing it at several abstraction levels (L0 purpose → L4 source). The problem statement, design principles and prior research are in [docs/vision.md](docs/vision.md). It is a draft vision, not a spec: treat its architecture and MVP scope as hypotheses to test with small experiments. The user writes in Korean, and the UI, the generated sentences and the docs are in Korean.

## Commands

uv project created with `--no-package`, so there are no console scripts. Run everything through `uv run`.

```sh
uv run python -m code_lens examples/shop.py          # writes out/shop.json and out/shop.html
uv run pytest                                        # all tests
uv run pytest tests/test_code_lens.py::test_count    # one test
uv run pytest -k search                              # tests matching a name
```

`pyproject.toml` sets `pythonpath = ["."]` for pytest, because the project is not installed as a package.

To check the viewer visually without a browser window, screenshot it with headless Edge. Use a separate `--user-data-dir` so it does not attach to the user's running Edge, and `-Wait` so the file exists before you read it:

```powershell
Start-Process "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe" -Wait -ArgumentList "--headless=new","--disable-gpu","--user-data-dir=<temp dir>","--window-size=1440,860","--virtual-time-budget=3000","--screenshot=<file>.png","file:///C:/Users/User/Desktop/code-lens/out/shop.html#fn=paid_total&level=2"
```

## Architecture

A pipeline of three stages. Each stage only adds to the dict produced by the stage before it, so the JSON output keeps both facts and display text:

1. **[code_lens/analyze.py](code_lens/analyze.py): facts only.** Parses with `ast` and emits a language-neutral dict: each function's params, returns, calls/called_by (only within the same file), `patterns` (each a list of `steps` with roles `init → source → condition → action → result/fallback`, each step with `lines`), and `structure` (an L3 statement tree whose compound nodes hold a uniform `blocks` list). It contains no Korean prose.
2. **[code_lens/describe.py](code_lens/describe.py): Korean text by rule.** Adds `name`, `label`, `note`, `text`, `summary` and the function-level `purpose`. All of these are template sentences marked `source: "rule"`. Supporting another human language means replacing only this file.
3. **[code_lens/render.py](code_lens/render.py) + [code_lens/viewer.html](code_lens/viewer.html): presentation.** The viewer is a single static template with vanilla JS. `render.py` substitutes `__CODE_LENS_TITLE__` and `__CODE_LENS_DATA__`, escaping every `<` in the JSON as `\u003c` so source code containing `</script>` cannot break the page. The viewer only reads `label`/`text`/`lines`/`blocks`/`steps`; it never builds sentences itself.

Invariants the tests enforce, which new code must keep:

- **Provenance.** Every displayed statement carries `source`: `ast` (mechanical fact), `rule` (template sentence), `docstring` (author's claim, unverified) or `ai` (not implemented; `ai_label` is reserved as `null`). Do not present inferred meaning as `ast` or `rule`.
- **Linking.** Every pattern and step has a `lines` range inside its function. The viewer highlights in both directions from these ranges.
- **Code shown as written.** `code()` returns the original source text, attached by `attach_source`, and falls back to `ast.unparse` only for multi-line nodes. Conditions that are built by combining or negating others are assembled as strings in `guard_of`/`negated_guard`/`condition_step`, which add parentheses by operator precedence. Don't build synthetic AST nodes for display.

## Adding a pattern

1. Write the matcher in `analyze.py`: in `loop_patterns` for the `for` form, in `comprehension_patterns` for the one-line form. Prefer false negatives over false positives. For example, search requires the returned value to use the loop variable, and accumulate requires an initialisation before the loop.
2. Add its Korean name, its action label and a sentence branch in `describe.py`.
3. Add a `--<kind>` colour variable in `viewer.html`.
4. Add a positive example to `examples/shop.py`, plus a test. Also add a near-miss case to `test_no_false_patterns`.

Korean particles that follow a code fragment change with how the code ends (을/를, 이/가). Sentence templates therefore put an invariant word after code, such as `` `x` 값을 `` or `` `x`인 ``, instead of a bare particle.
