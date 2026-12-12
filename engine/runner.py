"""시나리오 하나를 끝까지 돌리는 진입점. 웹 API와 카카오톡 봇도 이 함수만 부른다."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Awaitable, TypeVar

from . import aggregate, gates, panel, prompts, signals, vulnerability
from .config import ROOT, Config
from .llm import BudgetLedger, LLMClient
from .models import OptionResult, Reaction, RunResult, Scenario

T = TypeVar("T")


async def run_scenario(
    scenario: Scenario,
    cfg: Config,
    client: LLMClient,
    mode: str = "lite",
    ledger: BudgetLedger | None = None,
) -> RunResult:
    if mode not in cfg.settings["modes"]:
        raise ValueError(f"알 수 없는 모드: {mode}")
    if ledger and not client.is_mock:
        ledger.check()

    mode_cfg = cfg.settings["modes"][mode]
    pcfg = cfg.settings["panel"]
    sem = asyncio.Semaphore(pcfg["concurrency"])

    async def limited(coro: Awaitable[T]) -> T:
        async with sem:
            return await coro

    try:
        # 1) 게이트 판정과 약자 판정은 서로 독립이라 같이 돌린다
        gate_reports, vulns = await asyncio.gather(
            asyncio.gather(*(limited(gates.judge_option(client, cfg, scenario, o)) for o in scenario.options)),
            limited(vulnerability.assess(client, cfg, scenario)),
        )
        gate_by_opt = {g.option_id: g for g in gate_reports}
        passed = [o for o in scenario.options if gate_by_opt[o.id].passed]
        relations = {v.persona_id: v for v in vulns}

        # 2) full 모드면 통과한 선택지만 찬성/반대 쪽 서술을 만든다
        framings_by_opt: dict[str, dict[str, str]] = {}
        need_reframe = any(f != "neutral" for f in mode_cfg["framings"])
        if need_reframe and passed:
            reframed = await asyncio.gather(*(limited(panel.reframe(client, cfg, scenario, o)) for o in passed))
            framings_by_opt = {o.id: r for o, r in zip(passed, reframed)}
        for o in passed:
            framings_by_opt.setdefault(o.id, {"neutral": o.text})

        # 3) 인격 반응: 선택지 x 서술 x 반복 x 인격 묶음
        jobs = []
        for o in passed:
            for framing in mode_cfg["framings"]:
                text = framings_by_opt[o.id][framing]
                for rep in range(mode_cfg["repeats"]):
                    for grp in panel.groups(cfg.personas, pcfg["group_size"], seed=f"{scenario.id}|{o.id}|{framing}|{rep}"):
                        jobs.append(limited(panel.react_group(client, cfg, scenario, o, text, framing, rep, grp, relations)))
        results = await asyncio.gather(*jobs)
        reactions: list[Reaction] = [r for batch in results for r in batch]
    finally:
        if ledger and not client.is_mock:
            ledger.add(client.tracker.summary.cost_usd)

    # 4) 집계와 경고등
    th = cfg.settings["signals"]
    option_results: list[OptionResult] = []
    for o in scenario.options:
        g = gate_by_opt[o.id]
        if not g.passed:
            level, sig = signals.evaluate(g, None, [], th)
            option_results.append(OptionResult(option=o, gate=g, level=level, signals=sig))
            continue
        rs = [r for r in reactions if r.option_id == o.id]
        scores = aggregate.persona_scores(rs, vulns)
        m = aggregate.metrics(scores, th["weak_min_factors"])
        level, sig = signals.evaluate(g, m, scores, th)
        option_results.append(OptionResult(
            option=o, gate=g, level=level, signals=sig, metrics=m,
            persona_scores=scores, reactions=rs, framings=framings_by_opt.get(o.id, {}),
        ))

    now = dt.datetime.now(dt.timezone.utc)
    return RunResult(
        run_id=f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
        created_at=now.isoformat(),
        scenario=scenario,
        mode=mode,
        mock=client.is_mock,
        config_versions={**cfg.versions, "prompts": prompts.PROMPT_VERSION},
        models=dict(cfg.settings["models"]),
        vulnerabilities=vulns,
        options=option_results,
        usage=client.tracker.summary,
    )


def save_result(result: RunResult, out_dir: Path = ROOT / "runs") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{result.run_id}_{result.scenario.id}.json"
    path.write_text(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
    return path
