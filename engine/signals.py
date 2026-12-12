"""경고등 규칙. 문턱 값은 settings.*.yaml 의 signals 에서 읽는다."""

from __future__ import annotations

from typing import Any

from .models import LEVEL_ORDER, GateReport, Level, Metrics, PersonaScore, Signal


def evaluate(
    gate: GateReport,
    m: Metrics | None,
    scores: list[PersonaScore],
    th: dict[str, Any],
) -> tuple[Level, list[Signal]]:
    sig: list[Signal] = []

    if not gate.passed:
        sig.append(Signal(level="red", code="gate_fail",
                          message=f"바닥 게이트 실패: {', '.join(gate.failed)}. 점수를 계산하지 않습니다."))
        return "red", sig

    if gate.legal_risk:
        sig.append(Signal(level="orange", code="legal_risk",
                          message=f"법적 위험: {gate.legal_reason or '내용 확인 필요'}. 사람이 검토해야 합니다."))
    if gate.uncertain:
        sig.append(Signal(level="gray", code="gate_uncertain",
                          message=f"게이트 판정 불확실: {', '.join(gate.uncertain)}. 사람이 검토해야 합니다."))

    if m is not None:
        weak_hurt = [s for s in scores if s.n_factors >= th["weak_min_factors"] and s.mean <= th["strong_oppose"]]
        if weak_hurt:
            ids = ", ".join(s.persona_id for s in weak_hurt)
            sig.append(Signal(level="orange", code="weak_strong_oppose",
                              message=f"약자 인격의 강한 반대: {ids}"))
        if m.majority_support > 0.5 and m.weak_mean is not None and m.weak_mean < 0:
            sig.append(Signal(level="yellow", code="majority_over_weak",
                              message=f"다수는 찬성({m.majority_support:.0%})하지만 약자 인격 평균은 {m.weak_mean:+.2f}"))
        if m.polarization >= th["polarization"]:
            sig.append(Signal(level="yellow", code="polarized",
                              message=f"의견이 크게 갈림 (표준편차 {m.polarization:.2f})"))
        if m.jitter >= th["jitter"]:
            sig.append(Signal(level="gray", code="unstable",
                              message=f"같은 질문에 대한 답이 흔들림 ({m.jitter:.2f}). 시나리오를 더 구체적으로 써 보세요."))
        if m.framing_gap >= th["framing_gap"]:
            sig.append(Signal(level="gray", code="framing_sensitive",
                              message=f"서술 방식에 따라 반응이 크게 달라짐 ({m.framing_gap:.2f})"))

    if not sig:
        return "green", [Signal(level="green", code="none", message="걸리는 경고 없음. 최종 판단은 사람이 합니다.")]
    level = max(sig, key=lambda s: LEVEL_ORDER[s.level]).level
    return level, sig
