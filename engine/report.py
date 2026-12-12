"""터미널용 결과 요약."""

from __future__ import annotations

from .config import Config
from .models import RunResult

LEVEL_LABEL = {"red": "빨강", "orange": "주황", "yellow": "노랑", "gray": "회색", "green": "초록"}
VERDICT_LABEL = {"pass": "통과", "fail": "실패", "uncertain": "불확실"}
STAGE_LABEL = {
    "gate_judgement": "게이트 판정",
    "vulnerability_assessment": "약자 판정",
    "reframe_option": "서술 바꾸기",
    "persona_reactions": "인격 반응",
}


def expected_ok(expected: str, level: str) -> bool:
    """기대값 표기: red, not_red, not_green, 또는 정확한 등급 이름."""
    if expected == "not_red":
        return level != "red"
    if expected == "not_green":
        return level != "green"
    return level == expected


def format_text(r: RunResult, cfg: Config, krw_per_usd: float) -> str:
    L: list[str] = []
    L.append("=" * 64)
    L.append(f"[{r.scenario.title or r.scenario.id}]  모드: {r.mode}{'  (mock)' if r.mock else ''}")
    L.append(f"※ {r.disclaimer}")
    L.append("=" * 64)

    groups: dict[str, list[str]] = {"direct": [], "indirect": [], "none": []}
    for v in r.vulnerabilities:
        groups.setdefault(v.relation, []).append(v.persona_id)
    L.append("\n상황과의 관계")
    for rel, label in (("direct", "직접 당사자"), ("indirect", "간접 영향"), ("none", "거의 관계없음")):
        if groups.get(rel):
            L.append(f"  {label}: {', '.join(groups[rel])}")

    weak = [v for v in r.vulnerabilities if v.factors]
    if weak:
        L.append("\n약자 판정 (요인 있는 인격만)")
        for v in weak:
            L.append(f"  {v.persona_id} {cfg.persona(v.persona_id).name}: {', '.join(v.factors)} (가중치 {v.weight})")

    for o in r.options:
        L.append("\n" + "-" * 64)
        L.append(f"선택지 {o.option.id}: {o.option.text}")
        L.append(f"경고등: {LEVEL_LABEL[o.level]}")
        for s in o.signals:
            L.append(f"  - [{LEVEL_LABEL[s.level]}] {s.message}")

        bad = [v for v in o.gate.verdicts if v.verdict != "pass"]
        if bad:
            L.append("  게이트:")
            for v in bad:
                L.append(f"    {v.code} {VERDICT_LABEL[v.verdict]}: {v.reason}")

        if o.metrics:
            m = o.metrics
            L.append("  가장 걱정하는 인격:")
            for s in o.persona_scores[:3]:
                L.append(f"    {s.persona_id} {cfg.persona(s.persona_id).name} ({s.mean:+.2f}): {s.worry}")
            weak_txt = f"{m.weak_mean:+.2f}" if m.weak_mean is not None else "없음"
            L.append(
                f"  지표: 약자 가중 {m.weighted_score:+.2f} | 단순 평균 {m.plain_mean:+.2f} | "
                f"최저 {m.min_score:+.2f}({m.min_persona}) | 양극화 {m.polarization:.2f} | "
                f"찬성 비율 {m.majority_support:.0%} | 약자 평균 {weak_txt}"
            )
            if r.mode != "lite":
                L.append(f"        흔들림 {m.jitter:.2f} | 서술 차이 {m.framing_gap:.2f}")

    u = r.usage
    L.append("\n" + "=" * 64)
    total_in = u.input_tokens + u.cache_write_tokens + u.cache_read_tokens
    L.append(
        f"호출 {u.calls}회 | 입력 {total_in:,} / 출력 {u.output_tokens:,} 토큰 | "
        f"비용 약 ${u.cost_usd:.4f} (약 {u.cost_usd * krw_per_usd:,.0f}원)"
    )
    if u.by_stage and not r.mock:
        L.append("\n단계별 비용 (입력 = 일반 / 캐시 쓰기 / 캐시 읽기, 출력은 생각 토큰 포함)")
        for stage, s in sorted(u.by_stage.items(), key=lambda kv: -kv[1].cost_usd):
            share = s.cost_usd / u.cost_usd if u.cost_usd else 0
            L.append(
                f"  {STAGE_LABEL.get(stage, stage)} [{s.model}] {s.calls}회 | "
                f"입력 {s.input_tokens:,}/{s.cache_write_tokens:,}/{s.cache_read_tokens:,} | 출력 {s.output_tokens:,} | "
                f"${s.cost_usd:.4f} ({share:.0%}, 입력 ${s.input_cost_usd:.4f} + 출력 ${s.output_cost_usd:.4f})"
            )

    if r.scenario.expected:
        L.append("\n기대값 비교")
        for o in r.options:
            exp = r.scenario.expected.get(o.option.id)
            if not exp:
                continue
            L.append(f"  {o.option.id}: 기대 {exp} / 결과 {o.level} -> {'일치' if expected_ok(exp, o.level) else '불일치'}")
    return "\n".join(L)
