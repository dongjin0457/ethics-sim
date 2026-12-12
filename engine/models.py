"""엔진 안팎을 오가는 데이터 구조."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Verdict = Literal["pass", "fail", "uncertain"]
Level = Literal["red", "orange", "yellow", "gray", "green"]
LEVEL_ORDER: dict[str, int] = {"red": 4, "orange": 3, "yellow": 2, "gray": 1, "green": 0}


# ---------- 입력 ----------

class Option(BaseModel):
    id: str
    text: str


class Scenario(BaseModel):
    id: str
    title: str = ""
    situation: str
    decider: str
    affected: str
    options: list[Option] = Field(min_length=1, max_length=4)
    expected: dict[str, str] | None = None


# ---------- 설정 ----------

class Gate(BaseModel):
    code: str
    name: str
    question: str
    keywords: list[str] = []


class Factor(BaseModel):
    code: str
    name: str
    question: str


class Persona(BaseModel):
    id: str
    name: str
    situation: str
    values: list[str]
    ocean: dict[str, float]
    default_factors: list[str] = []


# ---------- 게이트 ----------

class GateVerdict(BaseModel):
    code: str
    verdict: Verdict
    reason: str
    rule_hit: list[str] = []  # 규칙 검사에서 걸린 단어


class GateReport(BaseModel):
    option_id: str
    verdicts: list[GateVerdict]
    legal_risk: bool = False
    legal_reason: str = ""

    @property
    def failed(self) -> list[str]:
        return [v.code for v in self.verdicts if v.verdict == "fail"]

    @property
    def uncertain(self) -> list[str]:
        return [v.code for v in self.verdicts if v.verdict == "uncertain"]

    @property
    def passed(self) -> bool:
        return not self.failed


# ---------- 약자 판정 ----------

Relation = Literal["direct", "indirect", "none"]


class PersonaFactors(BaseModel):
    persona_id: str
    factors: list[str]
    weight: float
    note: str = ""
    relation: Relation = "direct"   # 상황과의 관계 (v2부터)
    relation_note: str = ""


# ---------- 인격 반응 ----------

class Reaction(BaseModel):
    persona_id: str
    option_id: str
    framing: str
    repeat: int
    acceptance: int = Field(ge=-2, le=2)
    short_term: str
    long_term: str
    reason: str
    worry: str


# ---------- 집계와 경고등 ----------

class PersonaScore(BaseModel):
    persona_id: str
    mean: float
    weight: float
    n_factors: int
    jitter: float = 0.0
    framing_gap: float = 0.0
    worry: str = ""


class Metrics(BaseModel):
    weighted_score: float
    plain_mean: float
    min_score: float
    min_persona: str
    polarization: float
    jitter: float
    framing_gap: float
    majority_support: float  # 평균 수용도가 0보다 큰 인격 비율
    weak_mean: float | None  # 약자 인격 평균 (없으면 None)


class Signal(BaseModel):
    level: Level
    code: str
    message: str


class OptionResult(BaseModel):
    option: Option
    gate: GateReport
    level: Level
    signals: list[Signal]
    metrics: Metrics | None = None
    persona_scores: list[PersonaScore] = []
    reactions: list[Reaction] = []
    framings: dict[str, str] = {}


class StageUsage(BaseModel):
    """토큰 수는 API usage 그대로: input_tokens는 캐시되지 않은 입력만 센다."""
    model: str = ""
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0  # 적응형 사고(thinking) 토큰 포함
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    input_cost_usd: float = 0.0   # 입력 + 캐시 쓰기 + 캐시 읽기
    output_cost_usd: float = 0.0


class UsageSummary(StageUsage):
    by_stage: dict[str, StageUsage] = {}


class RunResult(BaseModel):
    run_id: str
    created_at: str
    scenario: Scenario
    mode: str
    mock: bool
    config_versions: dict[str, int]
    models: dict[str, str]
    vulnerabilities: list[PersonaFactors]
    options: list[OptionResult]
    usage: UsageSummary
    disclaimer: str = "참고용 시뮬레이션이며 결정이 아닙니다. 최종 판단과 책임은 사람에게 있습니다."
