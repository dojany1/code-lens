"""의미 표현(JSON)을 viewer.html에 넣어 브라우저로 바로 여는 HTML 한 장을 만든다."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).with_name("viewer.html")


def render_html(data: dict[str, Any]) -> str:
    # JSON 안의 모든 '<'를 <로 바꿔서, 코드에 </script>가 들어 있어도 스크립트 태그가 깨지지 않게 한다.
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    page = TEMPLATE.read_text(encoding="utf-8")
    page = page.replace("__CODE_LENS_TITLE__", html.escape(Path(data["file"]).name), 1)
    return page.replace("__CODE_LENS_DATA__", payload, 1)
