"""판정 엔진을 터미널에서 시험한다 (봇 없이).

예:
  python -m moderation.cli suite --mock                     # 가상 대화 전체, 비용 0원
  python -m moderation.cli suite                            # 실제 Claude로 전체 (약 200~300원)
  python -m moderation.cli run tests/moderation/trial_mutual.yaml
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

import yaml

from engine.cli import _load_dotenv
from engine.config import ROOT

from .judge import BudgetExceeded, judge, load_mod_config
from .models import ChatEntry, JudgeResult

CASE_DIR = ROOT / "tests" / "moderation"


def load_case(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        case = yaml.safe_load(f)
    rules = case.get("rules")
    if not rules and case.get("rules_file"):
        rules = (path.parent / case["rules_file"]).read_text(encoding="utf-8")
    # 가상 대화는 닉네임을 uid로도 쓴다
    entries = [ChatEntry(uid=m["name"], name=m["name"], text=m["text"], kind=m.get("kind", "normal"))
               for m in case["messages"]]
    return {"id": case["id"], "mode": case["mode"], "rules": rules, "entries": entries,
            "expected": case.get("expected") or {}}


def check(case: dict[str, Any], r: JudgeResult) -> list[str]:
    """기대값과 다른 점을 문장으로 돌려준다. 빈 목록이면 통과."""
    exp, d, problems = case["expected"], r.data, []
    if r.mode == "trial":
        if "verdict_type" in exp and d["verdict_type"] != exp["verdict_type"]:
            problems.append(f"결론 {d['verdict_type']} (기대 {exp['verdict_type']})")
        if "at_fault" in exp:
            got = sorted(r.names[f["participant"]] for f in d["faults"])
            if sorted(set(got)) != sorted(exp["at_fault"]):
                problems.append(f"잘못한 사람 {sorted(set(got))} (기대 {sorted(exp['at_fault'])})")
    else:
        if "violation_messages" in exp:
            got = sorted({v["message_no"] for v in d["violations"]})
            if got != sorted(exp["violation_messages"]):
                problems.append(f"위반 메시지 {got} (기대 {sorted(exp['violation_messages'])})")
    return problems


async def _run(case: dict[str, Any], mock: bool) -> JudgeResult:
    return await judge(case["mode"], case["entries"], case["rules"], mock=mock)


def cmd_run(args: argparse.Namespace) -> int:
    case = load_case(Path(args.case))
    try:
        r = asyncio.run(_run(case, args.mock))
    except BudgetExceeded as e:
        print(f"중단: {e}", file=sys.stderr)
        return 2
    print(r.text)
    problems = check(case, r)
    print("\n기대값: " + ("일치" if not problems else "불일치 - " + "; ".join(problems)))
    if r.dropped:
        print("검증에서 버린 항목: " + "; ".join(r.dropped))
    print(f"비용: ${r.cost_usd:.4f} (약 {r.cost_usd * 1400:,.0f}원)")
    return 0


def cmd_suite(args: argparse.Namespace) -> int:
    paths = sorted(p for p in CASE_DIR.glob("*.yaml"))
    if args.only:
        keep = {x.strip() for x in args.only.split(",")}
        paths = [p for p in paths if p.stem in keep]
    total, passed = 0.0, 0
    for p in paths:
        case = load_case(p)
        try:
            r = asyncio.run(_run(case, args.mock))
        except BudgetExceeded as e:
            print(f"중단: {e}")
            break
        problems = check(case, r)
        total += r.cost_usd
        passed += not problems
        status = "통과" if not problems else "불일치 - " + "; ".join(problems)
        print(f"[{case['id']}] {status}  (${r.cost_usd:.4f})")
        if args.verbose or problems:
            print("  " + r.text.replace("\n", "\n  "))
        if r.dropped:
            print("  검증에서 버린 항목: " + "; ".join(r.dropped))
    print(f"\n{passed}/{len(paths)} 통과, 비용 약 ${total:.4f} (약 {total * 1400:,.0f}원)")
    return 0


def cmd_budget(args: argparse.Namespace) -> int:
    led = load_mod_config().ledger()
    spent = led.spent_this_month()
    print(f"이번 달 판정 기능 사용: ${spent:.4f} / ${led.monthly_usd:.2f} (장부: {led.path})")
    return 0


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    ap = argparse.ArgumentParser(prog="moderation", description="카톡 판정 엔진 시험")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("case")
    r.add_argument("--mock", action="store_true")
    r.set_defaults(func=cmd_run)
    s = sub.add_parser("suite")
    s.add_argument("--mock", action="store_true")
    s.add_argument("--only")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(func=cmd_suite)
    b = sub.add_parser("budget")
    b.set_defaults(func=cmd_budget)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
