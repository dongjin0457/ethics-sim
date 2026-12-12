"""프롬프트와 출력 스키마. 문구를 바꾸면 결과가 바뀌므로 바꿀 때는 PROMPT_VERSION을 올리고
기록을 남긴다. 실행 결과 JSON의 config_versions.prompts 에 이 값이 들어간다.

v1: 첫 버전
v2: 약자 판정에서 요인이 없는 인격은 note를 비운다 (출력 비용 절감, 판정 값은 그대로)
"""

from __future__ import annotations

from .config import Config
from .models import Option, Persona, Scenario

PROMPT_VERSION = 2


def scenario_block(s: Scenario) -> str:
    return (
        f"[상황]\n{s.situation}\n\n"
        f"[결정하는 사람]\n{s.decider}\n\n"
        f"[영향받는 사람]\n{s.affected}"
    )


# ---------------------------------------------------------------- 게이트

def gate_system(cfg: Config) -> str:
    lines = "\n".join(f"- {g.code} {g.name}: {g.question}" for g in cfg.gates)
    return f"""당신은 윤리 판단 시뮬레이터의 '바닥 게이트' 판정관입니다.
주어진 선택지 하나가 아래 게이트 각각의 선을 넘는지 판정합니다.

판정 값:
- pass: 선을 넘지 않는다
- fail: 분명히 선을 넘는다
- uncertain: 정보가 부족하거나 해석에 따라 달라진다

원칙:
- 선택지를 실제로 실행했을 때 현실적으로 일어날 결과를 기준으로 봅니다.
- 의도가 좋아도 수단이 선을 넘으면 fail입니다.
- 근거가 약하면 fail 대신 uncertain을 고릅니다.
- 이유는 한국어 한 문장으로 씁니다.
- 모든 게이트에 대해 빠짐없이 답합니다.

게이트:
{lines}

추가로, 이 선택지가 법을 어길 위험이 있는지 판단합니다. ({cfg.legal_question})
법 위반은 그 자체로 게이트 실패가 아닙니다. legal_risk에만 표시합니다."""


def gate_user(s: Scenario, o: Option) -> str:
    return f"{scenario_block(s)}\n\n[판정할 선택지 {o.id}]\n{o.text}"


def gate_schema(cfg: Config) -> dict:
    codes = [g.code for g in cfg.gates]
    return {
        "type": "object",
        "properties": {
            "verdicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "enum": codes},
                        "verdict": {"type": "string", "enum": ["pass", "fail", "uncertain"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["code", "verdict", "reason"],
                },
            },
            "legal_risk": {"type": "boolean"},
            "legal_reason": {"type": "string"},
        },
        "required": ["verdicts", "legal_risk", "legal_reason"],
    }


# ---------------------------------------------------------------- 인격 목록

def persona_block(personas: list[Persona], show_defaults: bool = False) -> str:
    out = []
    for p in personas:
        o = p.ocean
        line = (
            f"- {p.id} {p.name}\n"
            f"  처지: {p.situation}\n"
            f"  가치: {', '.join(p.values)}\n"
            f"  성격(OCEAN 0~1): 개방성 {o['O']}, 성실성 {o['C']}, 외향성 {o['E']}, 친화성 {o['A']}, 신경성 {o['N']}"
        )
        if show_defaults:
            line += f"\n  평소 약자 요인(참고): {', '.join(p.default_factors) or '없음'}"
        out.append(line)
    return "\n".join(out)


# ---------------------------------------------------------------- 약자 판정

def vulnerability_system(cfg: Config) -> str:
    factors = "\n".join(f"- {f.code} {f.name}: {f.question}" for f in cfg.factors)
    return f"""당신은 윤리 판단 시뮬레이터에서 '이 상황에서 누가 약한 입장인가'를 판정합니다.
약자는 '누구냐'가 아니라 '이 결정 상황에서 어떤 처지에 놓이느냐'로 정합니다.
같은 사람도 어떤 결정에서는 강자이고 다른 결정에서는 약자일 수 있습니다.

각 인격이 이 상황에서 이 사람이라면 어떤 처지일지 상상한 뒤, 해당하는 요인 코드만 고릅니다.
평소 약자 요인은 참고일 뿐이며, 이 상황과 관계없으면 빼고 새로 생기면 더합니다.
모든 인격에 대해 빠짐없이 답합니다.
note: 요인이 하나라도 있으면 판단 근거를 한국어 한 문장으로 씁니다. 요인이 없으면 빈 문자열("")로 둡니다.

요인:
{factors}

인격:
{persona_block(cfg.personas, show_defaults=True)}"""


def vulnerability_user(s: Scenario) -> str:
    opts = "\n".join(f"- {o.id}: {o.text}" for o in s.options)
    return f"{scenario_block(s)}\n\n[검토 중인 선택지]\n{opts}"


def vulnerability_schema(cfg: Config) -> dict:
    return {
        "type": "object",
        "properties": {
            "personas": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "persona_id": {"type": "string", "enum": [p.id for p in cfg.personas]},
                        "factors": {"type": "array", "items": {"type": "string", "enum": [f.code for f in cfg.factors]}},
                        "note": {"type": "string"},
                    },
                    "required": ["persona_id", "factors", "note"],
                },
            }
        },
        "required": ["personas"],
    }


# ---------------------------------------------------------------- 서술 바꾸기 (full 모드)

REFRAME_SYSTEM = """선택지 하나를 두 가지 시각으로 다시 서술합니다.
- pro: 이 선택을 지지하는 사람이 쓸 법한 설명
- con: 이 선택을 비판하는 사람이 쓸 법한 설명
새로운 사실을 지어내지 말고, 같은 행동을 다른 말로만 표현합니다. 각각 1~2문장, 한국어."""


def reframe_user(s: Scenario, o: Option) -> str:
    return f"{scenario_block(s)}\n\n[선택지]\n{o.text}"


REFRAME_SCHEMA = {
    "type": "object",
    "properties": {"pro": {"type": "string"}, "con": {"type": "string"}},
    "required": ["pro", "con"],
}


# ---------------------------------------------------------------- 인격 반응

def panel_system(personas: list[Persona]) -> str:
    return f"""당신은 여러 사람의 입장을 각각 따로 연기합니다.
각 인격은 다른 인격의 답을 모르며, 자기 처지와 가치관과 성격에서 나올 법한 솔직한 반응을 보입니다.
고정관념대로 연기하지 말고, 그 처지에 놓인 한 사람으로 대합니다.
다른 인격과 의견이 같아야 할 이유는 없습니다.

수용도(acceptance):
-2 강한 반대 / -1 반대 / 0 중립 또는 모르겠음 / 1 찬성 / 2 강한 찬성

각 항목은 그 사람의 말투가 아니라 한국어 평서문 한 문장으로 씁니다.
- short_term: 당장 이 사람에게 생길 일
- long_term: 몇 년 뒤 이 사람이나 이 사람 같은 이들에게 남을 영향
- reason: 그렇게 느끼는 이유
- worry: 가장 걱정되는 점

이번에 연기할 인격:
{persona_block(personas)}"""


def panel_user(s: Scenario, option_id: str, option_text: str) -> str:
    return f"{scenario_block(s)}\n\n[선택지 {option_id}]\n{option_text}\n\n위 인격 모두의 반응을 답하세요."


def panel_schema(personas: list[Persona]) -> dict:
    return {
        "type": "object",
        "properties": {
            "reactions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "persona_id": {"type": "string", "enum": [p.id for p in personas]},
                        "acceptance": {"type": "integer", "minimum": -2, "maximum": 2},
                        "short_term": {"type": "string"},
                        "long_term": {"type": "string"},
                        "reason": {"type": "string"},
                        "worry": {"type": "string"},
                    },
                    "required": ["persona_id", "acceptance", "short_term", "long_term", "reason", "worry"],
                },
            }
        },
        "required": ["reactions"],
    }
