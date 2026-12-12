"""인격 패널 반응 생성."""

from __future__ import annotations

import random

from . import prompts
from .config import Config
from .llm import LLMClient
from .models import Option, Persona, PersonaFactors, Reaction, Scenario


def groups(personas: list[Persona], size: int, seed: str) -> list[list[Persona]]:
    """호출마다 인격 순서를 섞어 묶는다. 같은 seed면 같은 묶음(재현 가능)."""
    ps = list(personas)
    random.Random(seed).shuffle(ps)
    return [ps[i:i + size] for i in range(0, len(ps), size)]


async def reframe(client: LLMClient, cfg: Config, scenario: Scenario, option: Option) -> dict[str, str]:
    raw = await client.call_tool(
        model=cfg.settings["models"]["panel"],
        system=prompts.REFRAME_SYSTEM,
        user=prompts.reframe_user(scenario, option),
        tool_name="reframe_option",
        tool_description="선택지를 지지하는 쪽과 비판하는 쪽 서술로 다시 쓴다.",
        schema=prompts.REFRAME_SCHEMA,
        max_tokens=1500,
        mock_context={"option_text": option.text},
    )
    return {"neutral": option.text, "pro": raw["pro"], "con": raw["con"]}


async def react_group(
    client: LLMClient,
    cfg: Config,
    scenario: Scenario,
    option: Option,
    option_text: str,
    framing: str,
    repeat: int,
    personas: list[Persona],
    relations: dict[str, PersonaFactors] | None = None,
) -> list[Reaction]:
    """인격 묶음 하나의 반응. 빠진 인격이 있으면 그 인격만 다시 묻는다."""
    max_retries = cfg.settings["panel"]["max_retries"]
    pending = list(personas)
    got: dict[str, Reaction] = {}
    for _ in range(max_retries + 1):
        if not pending:
            break
        raw = await client.call_tool(
            model=cfg.settings["models"]["panel"],
            system=prompts.panel_system(pending, relations),
            user=prompts.panel_user(scenario, option.id, option_text),
            tool_name="persona_reactions",
            tool_description="각 인격의 반응을 기록한다.",
            schema=prompts.panel_schema(pending),
            max_tokens=1000 * len(pending) + 500,
            mock_context={
                "personas": [p.model_dump() for p in pending],
                "relations": {k: v.relation for k, v in (relations or {}).items()},
                "option_id": option.id,
                "framing": framing,
                "repeat": repeat,
            },
        )
        wanted = {p.id for p in pending}
        for r in raw.get("reactions", []):
            pid = str(r.get("persona_id", "")).upper()
            # 구조화 출력은 숫자 범위를 강제하지 못하므로 -2~2로 자른다
            try:
                acc = max(-2, min(2, int(r.get("acceptance", 0))))
            except (TypeError, ValueError):
                continue
            r = {**r, "persona_id": pid, "acceptance": acc}
            if pid in wanted and pid not in got:
                try:
                    got[pid] = Reaction(option_id=option.id, framing=framing, repeat=repeat, **r)
                except Exception:
                    continue  # 형식이 틀린 응답은 버리고 다시 묻는다
        pending = [p for p in pending if p.id not in got]
    if pending:
        raise RuntimeError(f"인격 반응을 받지 못했습니다: {[p.id for p in pending]}")
    return list(got.values())
