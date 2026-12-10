"""명령줄 실행: uv run python -m code_lens examples/shop.py"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .analyze import analyze_file
from .describe import describe
from .render import render_html


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_lens",
        description="파이썬 파일을 의미 단위로 분석해 JSON과 HTML 뷰어를 만든다.",
    )
    parser.add_argument("files", nargs="+", type=Path, help="분석할 .py 파일")
    parser.add_argument("-o", "--out", type=Path, default=Path("out"), help="결과를 저장할 폴더 (기본: out)")
    args = parser.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for path in args.files:
        try:
            data = describe(analyze_file(path))
        except SyntaxError as e:
            print(f"{path}: 문법 오류로 분석하지 못했습니다 ({e.lineno}번째 줄: {e.msg})")
            failed += 1
            continue
        except OSError as e:
            print(f"{path}: 파일을 읽지 못했습니다 ({e.strerror})")
            failed += 1
            continue
        json_path = args.out / f"{path.stem}.json"
        html_path = args.out / f"{path.stem}.html"
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        html_path.write_text(render_html(data), encoding="utf-8")
        patterns = sum(len(f["patterns"]) for f in data["functions"])
        print(f"{path}: 함수 {len(data['functions'])}개, 의미 패턴 {patterns}개 → {html_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
