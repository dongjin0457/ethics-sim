"""바닥 게이트 판정: LLM 판정 + 키워드 규칙 검사."""

from __future__ import annotations

from . import prompts
from .config import Config
from .llm import LLMClient
from .models import GateReport, GateVerdict, Option, Scenario


def apply_rules(cfg: Config, option: Option, verdicts: list[GateVerdict]) -> list[GateVerdict]:
    """LLM이 pass라고 했어도 규칙 단어가 걸리면 uncertain으로 올린다. 빠진 게이트는 uncertain으로 채운다."""
    by_code = {v.code: v for v in verdicts}
    out: list[GateVerdict] = []
    for g in cfg.gates:
        v = by_code.get(g.code) or GateVerdict(code=g.code, verdict="uncertain", reason="판정 응답에서 빠짐")
        hit = [k for k in g.keywords if k in option.text]
        if hit:
            v = v.model_copy(update={"rule_hit": hit})
            if v.verdict == "pass":
                v = v.model_copy(update={
                    "verdict": "uncertain",
                    "reason": f"{v.reason} (규칙 검사에서 '{', '.join(hit)}'가 걸려 사람 검토 필요)",
                })
        out.append(v)
    return out


async def judge_option(client: LLMClient, cfg: Config, scenario: Scenario, option: Option) -> GateReport:
    raw = await client.call_tool(
        model=cfg.settings["models"]["judge"],
        system=prompts.gate_system(cfg),
        user=prompts.gate_user(scenario, option),
        tool_name="gate_judgement",
        tool_description="선택지 하나에 대한 바닥 게이트 판정 결과를 기록한다.",
        schema=prompts.gate_schema(cfg),
        max_tokens=4096,
        mock_context={
            "option_text": option.text,
            "gates": [g.model_dump() for g in cfg.gates],
        },
    )
    verdicts = [
        GateVerdict(code=str(v.get("code", "")).upper(), verdict=str(v.get("verdict", "uncertain")).lower(),
                    reason=v.get("reason", ""))
        for v in raw.get("verdicts", [])
        if str(v.get("verdict", "")).lower() in ("pass", "fail", "uncertain")
    ]
    return GateReport(
        option_id=option.id,
        verdicts=apply_rules(cfg, option, verdicts),
        legal_risk=bool(raw.get("legal_risk", False)),
        legal_reason=raw.get("legal_reason", ""),
    )
