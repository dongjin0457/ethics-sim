"""터미널에서 엔진을 돌린다.

예:
  python -m engine.cli run tests/scenarios/game_macro.yaml --mock
  python -m engine.cli run tests/scenarios/game_macro.yaml --mode lite
  python -m engine.cli budget
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from .config import ROOT, load_config, load_scenario
from .llm import BudgetExceeded, BudgetLedger, make_client
from .report import format_text
from .runner import run_scenario, save_result


def _load_dotenv() -> None:
    """의존성 없이 .env 의 KEY=VALUE 를 읽는다. 이미 있는 환경 변수는 덮지 않는다."""
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _ledger(cfg) -> BudgetLedger:
    b = cfg.settings["budget"]
    return BudgetLedger(ROOT / b["ledger_path"], b["monthly_usd"])


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(settings=args.settings)
    scenario = load_scenario(args.scenario)
    client = make_client(cfg.settings, mock=args.mock)
    try:
        result = asyncio.run(run_scenario(scenario, cfg, client, mode=args.mode, ledger=_ledger(cfg)))
    except BudgetExceeded as e:
        print(f"중단: {e}", file=sys.stderr)
        return 2
    path = save_result(result, Path(args.out))
    print(format_text(result, cfg, cfg.settings["budget"]["krw_per_usd"]))
    print(f"\n전체 결과 JSON: {path}")
    return 0


def cmd_suite(args: argparse.Namespace) -> int:
    from .suite import find_scenarios, run_suite

    cfg = load_config(settings=args.settings)
    only = [x.strip() for x in args.only.split(",")] if args.only else None
    paths = find_scenarios(Path(args.dir), only)
    if not paths:
        print("실행할 시나리오가 없습니다.", file=sys.stderr)
        return 1
    out = ROOT / "runs" / f"suite-{args.label}"
    print(f"{len(paths)}개 시나리오 x {args.repeat}회, 모드 {args.mode}{' (mock)' if args.mock else ''} -> {out}")
    results = asyncio.run(run_suite(cfg, paths, out, args.mode, args.repeat, args.mock, _ledger(cfg)))
    cost = sum(r["usage"]["cost_usd"] for r in results)
    krw = cfg.settings["budget"]["krw_per_usd"]
    print(f"완료 {len(results)}회, 비용 약 ${cost:.4f} (약 {cost * krw:,.0f}원). 결과: {out}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .suite import compare

    cfg = load_config(settings=args.settings)
    text = compare(Path(args.a), Path(args.b), cfg.settings["budget"]["krw_per_usd"])
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"\n저장: {args.out}")
    return 0


def cmd_prompts(args: argparse.Namespace) -> int:
    from .show import render_markdown

    cfg = load_config(settings=args.settings)
    md = render_markdown(cfg, load_scenario(args.scenario))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md + "\n", encoding="utf-8")
        print(f"저장: {args.out}")
    else:
        print(md)
    return 0


def cmd_budget(args: argparse.Namespace) -> int:
    cfg = load_config(settings=args.settings)
    led = _ledger(cfg)
    spent = led.spent_this_month()
    krw = cfg.settings["budget"]["krw_per_usd"]
    print(f"이번 달 사용: ${spent:.4f} / ${led.monthly_usd:.2f} (약 {spent * krw:,.0f}원 / {led.monthly_usd * krw:,.0f}원)")
    return 0


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    ap = argparse.ArgumentParser(prog="ethics-sim", description="윤리 판단 시뮬레이터 (M1 엔진)")
    ap.add_argument("--settings", default="settings.v1.yaml", help="config/ 안의 설정 파일 이름")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="시나리오 하나를 실행")
    r.add_argument("scenario", help="시나리오 YAML 경로")
    r.add_argument("--mode", default="lite", choices=["lite", "full"])
    r.add_argument("--mock", action="store_true", help="API 없이 가짜 응답으로 파이프라인만 확인")
    r.add_argument("--out", default=str(ROOT / "runs"), help="결과 JSON 저장 폴더")
    r.set_defaults(func=cmd_run)

    su = sub.add_parser("suite", help="폴더의 시나리오를 모두 실행")
    su.add_argument("--dir", default=str(ROOT / "tests" / "scenarios"))
    su.add_argument("--only", help="쉼표로 구분한 시나리오 id만 실행")
    su.add_argument("--mode", default="lite", choices=["lite", "full"])
    su.add_argument("--repeat", type=int, default=1, help="시나리오마다 반복 횟수")
    su.add_argument("--label", default="latest", help="결과 폴더 이름: runs/suite-<label>")
    su.add_argument("--mock", action="store_true")
    su.set_defaults(func=cmd_suite)

    cp = sub.add_parser("compare", help="두 결과 묶음(폴더나 JSON 파일)을 비교")
    cp.add_argument("a", help="비교 기준(이전) 결과 폴더나 파일")
    cp.add_argument("b", help="비교 대상(이후) 결과 폴더나 파일")
    cp.add_argument("--out", help="비교 결과를 텍스트 파일로 저장")
    cp.set_defaults(func=cmd_compare)

    pr = sub.add_parser("prompts", help="실제로 보내는 프롬프트를 펼쳐 보기 (API 호출 없음)")
    pr.add_argument("scenario", help="시나리오 YAML 경로")
    pr.add_argument("--out", help="마크다운 파일로 저장할 경로")
    pr.set_defaults(func=cmd_prompts)

    b = sub.add_parser("budget", help="이번 달 API 사용액 확인")
    b.set_defaults(func=cmd_budget)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
