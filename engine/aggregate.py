"""반응을 인격별 점수와 선택지 지표로 모은다. 순수 함수만 둔다(테스트하기 쉽게)."""

from __future__ import annotations

from collections import defaultdict
from statistics import fmean, pstdev

from .models import Metrics, PersonaFactors, PersonaScore, Reaction


def persona_scores(reactions: list[Reaction], factors: list[PersonaFactors]) -> list[PersonaScore]:
    fmap = {f.persona_id: f for f in factors}
    by_persona: dict[str, list[Reaction]] = defaultdict(list)
    for r in reactions:
        by_persona[r.persona_id].append(r)

    out: list[PersonaScore] = []
    for pid, rs in by_persona.items():
        by_framing: dict[str, list[int]] = defaultdict(list)
        for r in rs:
            by_framing[r.framing].append(r.acceptance)
        framing_means = [fmean(v) for v in by_framing.values()]
        # 같은 서술에서 반복한 답이 얼마나 흔들렸는지
        jitters = [pstdev(v) for v in by_framing.values() if len(v) > 1]
        # 가장 낮은 반응의 걱정을 대표 걱정으로 쓴다
        worst = min(rs, key=lambda r: r.acceptance)
        f = fmap.get(pid)
        out.append(PersonaScore(
            persona_id=pid,
            mean=round(fmean(r.acceptance for r in rs), 3),
            weight=f.weight if f else 1.0,
            n_factors=len(f.factors) if f else 0,
            jitter=round(fmean(jitters), 3) if jitters else 0.0,
            framing_gap=round(max(framing_means) - min(framing_means), 3) if len(framing_means) > 1 else 0.0,
            worry=worst.worry,
        ))
    return sorted(out, key=lambda s: s.mean)


def metrics(scores: list[PersonaScore], weak_min_factors: int) -> Metrics:
    means = [s.mean for s in scores]
    wsum = sum(s.weight for s in scores)
    weak = [s.mean for s in scores if s.n_factors >= weak_min_factors]
    lowest = min(scores, key=lambda s: s.mean)
    return Metrics(
        weighted_score=round(sum(s.weight * s.mean for s in scores) / wsum, 3),
        plain_mean=round(fmean(means), 3),
        min_score=lowest.mean,
        min_persona=lowest.persona_id,
        polarization=round(pstdev(means), 3) if len(means) > 1 else 0.0,
        jitter=round(fmean(s.jitter for s in scores), 3),
        framing_gap=round(fmean(s.framing_gap for s in scores), 3),
        majority_support=round(sum(1 for m in means if m > 0) / len(means), 3),
        weak_mean=round(fmean(weak), 3) if weak else None,
    )
