"""여러 시나리오를 한 번에 돌리고(suite), 두 결과 묶음을 비교한다(compare).

compare는 결과 JSON을 dict로만 읽는다. 그래서 예전 버전 코드로 만든 결과와도 비교할 수 있다.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from statistics import fmean
from typing import Any

from .config import Config, load_scenario
from .llm import BudgetExceeded, BudgetLedger, make_client
from .report import LEVEL_LABEL, expected_ok
from .runner import run_scenario, save_result


def find_scenarios(directory: Path, only: list[str] | None) -> list[Path]:
    paths = sorted(directory.glob("*.yaml"))
    if only:
        paths = [p for p in paths if p.stem in only or load_scenario(p).id in only]
    return paths


async def run_suite(
    cfg: Config,
    paths: list[Path],
    out_dir: Path,
    mode: str,
    repeat: int,
    mock: bool,
    ledger: BudgetLedger | None,
) -> list[dict[str, Any]]:
    """순서대로 실행한다. 같은 시나리오를 이어서 돌리면 프롬프트 캐시가 맞아 비용이 줄어든다."""
    results: list[dict[str, Any]] = []
    for path in paths:
        scenario = load_scenario(path)
        for k in range(repeat):
            client = make_client(cfg.settings, mock=mock)
            try:
                r = await run_scenario(scenario, cfg, client, mode=mode, ledger=ledger)
            except BudgetExceeded as e:
                print(f"중단: {e}")
                return results
            save_result(r, out_dir)
            results.append(r.model_dump(mode="json"))
            print(f"  {scenario.id} #{k + 1}: " + ", ".join(f"{o.option.id}={LEVEL_LABEL[o.level]}" for o in r.options)
                  + f"  (${r.usage.cost_usd:.4f})")
    return results


# ---------------------------------------------------------------- 비교

def load_runs(path: Path) -> dict[str, list[dict[str, Any]]]:
    """폴더나 파일에서 결과 JSON을 읽어 시나리오 id별로 묶는다."""
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    by_scen: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if "scenario" in d and "options" in d:
            by_scen[d["scenario"]["id"]].append(d)
    return by_scen


def _option_stats(runs: list[dict[str, Any]], oid: str) -> dict[str, Any]:
    levels, fails, uncertain, scores = [], set(), set(), []
    for r in runs:
        for o in r["options"]:
            if o["option"]["id"] != oid:
                continue
            levels.append(o["level"])
            for v in o["gate"]["verdicts"]:
                if v["verdict"] == "fail":
                    fails.add(v["code"])
                elif v["verdict"] == "uncertain":
                    uncertain.add(v["code"])
            if o.get("metrics"):
                scores.append(o["metrics"]["weighted_score"])
    return {
        "levels": levels,
        "fails": sorted(fails),
        "uncertain": sorted(uncertain),
        "score": fmean(scores) if scores else None,
        "score_range": (min(scores), max(scores)) if scores else None,
    }


def _fmt_side(s: dict[str, Any]) -> str:
    lv = "/".join(LEVEL_LABEL.get(x, x) for x in s["levels"]) or "-"
    gate = []
    if s["fails"]:
        gate.append("실패 " + ",".join(s["fails"]))
    if s["uncertain"]:
        gate.append("불확실 " + ",".join(s["uncertain"]))
    score = "-"
    if s["score"] is not None:
        lo, hi = s["score_range"]
        score = f"{s['score']:+.2f}" + (f" ({lo:+.2f}~{hi:+.2f})" if lo != hi else "")
    return f"{lv} | {'; '.join(gate) or '게이트 이상 없음'} | 점수 {score}"


def _relations(runs: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for r in runs:
        for v in r.get("vulnerabilities", []):
            counts[v.get("relation", "?")] += 1
    if not counts or set(counts) == {"?"}:
        return "관계 정보 없음"
    n = len(runs)
    return " / ".join(f"{k} {counts[k] / n:.1f}" for k in ("direct", "indirect", "none") if k in counts)


def _cost(runs: list[dict[str, Any]]) -> float:
    return sum(r.get("usage", {}).get("cost_usd", 0.0) for r in runs)


def compare(a_path: Path, b_path: Path, krw_per_usd: float) -> str:
    A, B = load_runs(a_path), load_runs(b_path)
    L: list[str] = [f"비교: A = {a_path}  /  B = {b_path}", ""]
    total_a = total_b = 0.0
    for sid in sorted(set(A) | set(B)):
        ra, rb = A.get(sid, []), B.get(sid, [])
        any_run = (rb or ra)[0]
        expected = any_run["scenario"].get("expected") or {}
        va = ra[0]["config_versions"] if ra else {}
        vb = rb[0]["config_versions"] if rb else {}
        L.append("=" * 64)
        L.append(f"[{sid}] A {len(ra)}회 (프롬프트 v{va.get('prompts', 1)}) / B {len(rb)}회 (프롬프트 v{vb.get('prompts', 1)})")
        L.append(f"  관계 평균(B): {_relations(rb) if rb else '-'}")
        for o in any_run["scenario"]["options"]:
            oid = o["id"]
            sa, sb = _option_stats(ra, oid), _option_stats(rb, oid)
            exp = expected.get(oid)
            mark = ""
            if exp:
                ok_a = all(expected_ok(exp, x) for x in sa["levels"]) if sa["levels"] else None
                ok_b = all(expected_ok(exp, x) for x in sb["levels"]) if sb["levels"] else None
                fmt = {True: "일치", False: "불일치", None: "-"}
                mark = f"  [기대 {exp}: A {fmt[ok_a]}, B {fmt[ok_b]}]"
            L.append(f"  {oid}: {o['text'][:40]}{'…' if len(o['text']) > 40 else ''}{mark}")
            L.append(f"     A  {_fmt_side(sa)}")
            L.append(f"     B  {_fmt_side(sb)}")
        ca, cb = _cost(ra), _cost(rb)
        total_a += ca
        total_b += cb
        L.append(f"  비용: A ${ca:.4f} / B ${cb:.4f}")
    L.append("=" * 64)
    L.append(f"총비용: A ${total_a:.4f} (약 {total_a * krw_per_usd:,.0f}원) / B ${total_b:.4f} (약 {total_b * krw_per_usd:,.0f}원)")
    return "\n".join(L)
