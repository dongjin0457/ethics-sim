"""지금 실제로 Claude에 보내는 프롬프트를 시나리오 하나 기준으로 펼쳐 보여준다 (API 호출 없음)."""

from __future__ import annotations

from typing import Any

from . import panel, prompts
from .config import Config
from .models import Scenario


def _fields(schema: dict[str, Any], indent: int = 0) -> list[str]:
    """스키마를 사람이 읽을 수 있는 필드 목록으로 줄인다."""
    out: list[str] = []
    pad = "  " * indent
    for name, prop in schema.get("properties", {}).items():
        t = prop.get("type", "")
        extra = ""
        if "enum" in prop:
            extra = f" ({', '.join(map(str, prop['enum']))} 중 하나)"
        elif "minimum" in prop or "maximum" in prop:
            extra = f" ({prop.get('minimum')}~{prop.get('maximum')})"
        if t == "array":
            item = prop["items"]
            if item.get("type") == "object":
                out.append(f"{pad}- {name}: 목록, 항목마다")
                out += _fields(item, indent + 1)
            else:
                inner = f" ({', '.join(item['enum'])} 중)" if "enum" in item else ""
                out.append(f"{pad}- {name}: {item.get('type')} 목록{inner}")
        else:
            out.append(f"{pad}- {name}: {t}{extra}")
    return out


def _block(title: str, model: str, calls: str, system: str, user: str, schema: dict) -> str:
    return "\n".join([
        f"## {title}",
        "",
        f"- 모델: `{model}`",
        f"- 호출: {calls}",
        "",
        "### system (캐시 대상)",
        "",
        "```text",
        system,
        "```",
        "",
        "### user",
        "",
        "```text",
        user,
        "```",
        "",
        "### 응답 형식 (구조화 출력)",
        "",
        *_fields(schema),
        "",
    ])


def render_markdown(cfg: Config, s: Scenario) -> str:
    m = cfg.settings["models"]
    o = s.options[0]
    group = panel.groups(cfg.personas, cfg.settings["panel"]["group_size"], seed=f"{s.id}|{o.id}|neutral|0")[0]
    parts = [
        f"# 현재 프롬프트 (PROMPT_VERSION {prompts.PROMPT_VERSION})",
        "",
        f"시나리오 `{s.id}` 기준으로 펼친 실제 전송 내용입니다. "
        f"`python -m engine.cli prompts <시나리오>`로 다시 만들 수 있습니다.",
        "선택지별로 달라지는 부분은 첫 선택지(A)를 예로 보여줍니다.",
        "",
        _block("1. 게이트 판정", m["judge"], "선택지마다 1회",
               prompts.gate_system(cfg), prompts.gate_user(s, o), prompts.gate_schema(cfg)),
        _block("2. 약자 판정", m["judge"], "시나리오마다 1회",
               prompts.vulnerability_system(cfg), prompts.vulnerability_user(s), prompts.vulnerability_schema(cfg)),
        _block("3. 서술 바꾸기 (full 모드만)", m["panel"], "통과한 선택지마다 1회",
               prompts.REFRAME_SYSTEM, prompts.reframe_user(s, o), prompts.REFRAME_SCHEMA),
        _block("4. 인격 반응", m["panel"],
               "통과한 선택지 x 서술 x 반복 x 인격 묶음(4명씩 3묶음). 아래는 첫 묶음 예시",
               prompts.panel_system(group), prompts.panel_user(s, o.id, o.text), prompts.panel_schema(group)),
    ]
    return "\n".join(parts)
