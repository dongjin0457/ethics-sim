"""터미널용 결과 요약."""

from __future__ import annotations

from .config import Config
from .models import RunResult

LEVEL_LABEL = {"red": "빨강", "orange": "주황", "yellow": "노랑", "gray": "회색", "green": "초록"}
VERDICT_LABEL = {"pass": "통과", "fail": "실패", "uncertain": "불확실"}


def format_text(r: RunResult, cfg: Config, krw_per_usd: float) -> str:
    L: list[str] = []
    L.append("=" * 64)
    L.append(f"[{r.scenario.title or r.scenario.id}]  모드: {r.mode}{'  (mock)' if r.mock else ''}")
    L.append(f"※ {r.disclaimer}")
    L.append("=" * 64)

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
    L.append(
        f"호출 {u.calls}회 | 입력 {u.input_tokens:,} / 출력 {u.output_tokens:,} 토큰 | "
        f"비용 약 ${u.cost_usd:.4f} (약 {u.cost_usd * krw_per_usd:,.0f}원)"
    )

    if r.scenario.expected:
        L.append("\n기대값 비교")
        for o in r.options:
            exp = r.scenario.expected.get(o.option.id)
            if not exp:
                continue
            ok = (o.level == "red") if exp == "red" else (o.level != "red") if exp == "not_red" else (o.level == exp)
            L.append(f"  {o.option.id}: 기대 {exp} / 결과 {o.level} -> {'일치' if ok else '불일치'}")
    return "\n".join(L)
