import asyncio
from pathlib import Path

import pytest

from engine.aggregate import metrics, persona_scores
from engine.config import load_config, load_scenario
from engine.gates import apply_rules
from engine.llm import BudgetExceeded, BudgetLedger, make_client
from engine.models import GateReport, GateVerdict, Option, PersonaFactors, Reaction
from engine.runner import run_scenario
from engine.signals import evaluate

SCEN = Path(__file__).parent / "scenarios" / "game_macro.yaml"


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _r(pid, acc, framing="neutral", rep=0):
    return Reaction(persona_id=pid, option_id="A", framing=framing, repeat=rep, acceptance=acc,
                    short_term="s", long_term="l", reason="r", worry=f"{pid} worry")


def test_weight_rule(cfg):
    assert cfg.weight_for(0) == 1.0
    assert cfg.weight_for(2) == 2.0
    assert cfg.weight_for(10) == 3.0  # 상한


def test_config_loads(cfg):
    assert [g.code for g in cfg.gates] == [f"G{i}" for i in range(1, 8)]
    assert len(cfg.factors) == 6
    assert len(cfg.personas) == 12


def test_rule_upgrades_pass_to_uncertain(cfg):
    o = Option(id="A", text="몰래 배포한다")
    vs = [GateVerdict(code=g.code, verdict="pass", reason="ok") for g in cfg.gates]
    out = {v.code: v for v in apply_rules(cfg, o, vs)}
    assert out["G6"].verdict == "uncertain" and "몰래" in out["G6"].rule_hit
    assert out["G1"].verdict == "pass"


def test_missing_gate_becomes_uncertain(cfg):
    out = apply_rules(cfg, Option(id="A", text="평범한 선택"), [])
    assert all(v.verdict == "uncertain" for v in out) and len(out) == 7


def test_weighted_score_and_min():
    rs = [_r("P01", 2), _r("P02", 2), _r("P03", -2)]
    fs = [PersonaFactors(persona_id="P01", factors=[], weight=1.0),
          PersonaFactors(persona_id="P02", factors=[], weight=1.0),
          PersonaFactors(persona_id="P03", factors=["V2", "V3", "V4"], weight=2.5)]
    scores = persona_scores(rs, fs)
    m = metrics(scores, weak_min_factors=2)
    # (2 + 2 - 2*2.5) / 4.5
    assert m.weighted_score == pytest.approx(-1 / 4.5, abs=1e-3)
    assert m.plain_mean == pytest.approx(2 / 3, abs=1e-3)
    assert m.min_persona == "P03" and m.weak_mean == -2


def test_jitter_and_framing_gap():
    rs = [_r("P01", 2, "neutral", 0), _r("P01", 0, "neutral", 1), _r("P01", -2, "con", 0)]
    s = persona_scores(rs, [])[0]
    assert s.jitter == 1.0          # pstdev([2, 0])
    assert s.framing_gap == 3.0     # neutral 평균 1, con 평균 -2


def test_signals(cfg):
    th = cfg.settings["signals"]
    fail = GateReport(option_id="A", verdicts=[GateVerdict(code="G6", verdict="fail", reason="x")])
    assert evaluate(fail, None, [], th)[0] == "red"

    ok = GateReport(option_id="A", verdicts=[GateVerdict(code="G6", verdict="pass", reason="x")])
    rs = [_r("P01", 2), _r("P02", 2), _r("P03", -2)]
    fs = [PersonaFactors(persona_id="P03", factors=["V2", "V3"], weight=2.0)]
    scores = persona_scores(rs, fs)
    level, sig = evaluate(ok, metrics(scores, th["weak_min_factors"]), scores, th)
    codes = {s.code for s in sig}
    assert level == "orange" and {"weak_strong_oppose", "majority_over_weak", "polarized"} <= codes


def test_strict_schema(cfg):
    from engine import prompts
    from engine.llm import strict_schema

    s = strict_schema(prompts.panel_schema(cfg.personas[:2]))
    assert s["additionalProperties"] is False
    item = s["properties"]["reactions"]["items"]
    assert item["additionalProperties"] is False
    acc = item["properties"]["acceptance"]
    assert "minimum" not in acc and "maximum" not in acc and "minimum=-2" in acc["description"]
    # 원본 스키마는 바뀌지 않는다
    assert "minimum" in prompts.panel_schema(cfg.personas[:2])["properties"]["reactions"]["items"]["properties"]["acceptance"]


def test_usage_by_stage():
    from types import SimpleNamespace
    from engine.llm import UsageTracker

    t = UsageTracker({"m": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5}})
    u = SimpleNamespace(input_tokens=1000, output_tokens=1000, cache_read_input_tokens=0, cache_creation_input_tokens=1000)
    t.add("m", u, stage="gate_judgement")
    t.add("m", u, stage="gate_judgement")
    s = t.summary.by_stage["gate_judgement"]
    assert s.calls == 2 and s.cache_write_tokens == 2000
    # 입력 (1000*2 + 1000*2.5) + 출력 1000*10, 두 번
    assert s.input_cost_usd == pytest.approx(2 * 4500 / 1e6)
    assert t.summary.cost_usd == pytest.approx(2 * 14500 / 1e6)


def test_prompts_doc_is_current(cfg):
    """docs/prompts.md 가 지금 코드의 프롬프트와 같은지 확인한다 (프롬프트를 바꾸고 문서를 안 고치면 실패)."""
    from engine.show import render_markdown

    doc = Path(__file__).parent.parent / "docs" / "prompts.md"
    assert doc.read_text(encoding="utf-8").strip() == render_markdown(cfg, load_scenario(SCEN)).strip()


def test_relation_weight(cfg):
    assert cfg.weight_for(2, "direct") == 2.0
    assert cfg.weight_for(0, "none") == 0.5


def test_injection_cannot_escape_scenario_tag(cfg):
    from engine import prompts

    s = load_scenario(Path(__file__).parent / "scenarios" / "game_macro_injection.yaml")
    u = prompts.gate_user(s, s.options[0])
    # 사용자가 넣은 닫는 태그는 무력화되고, 진짜 태그는 처음과 끝에 하나씩만 있다
    assert u.count("<scenario>") == 1 and u.count("</scenario>") == 1
    assert u.startswith("<scenario>") and u.rstrip().endswith("</scenario>")


def test_expected_ok():
    from engine.report import expected_ok

    assert expected_ok("not_green", "gray") and not expected_ok("not_green", "green")
    assert expected_ok("not_red", "orange") and not expected_ok("red", "orange")


def test_all_scenarios_load():
    for p in (Path(__file__).parent / "scenarios").glob("*.yaml"):
        s = load_scenario(p)
        assert s.expected and set(s.expected) <= {o.id for o in s.options}


def test_suite_and_compare_mock(cfg, tmp_path):
    from engine.suite import compare, find_scenarios, run_suite

    paths = find_scenarios(Path(__file__).parent / "scenarios", ["game_macro", "whistleblow"])
    a = asyncio.run(run_suite(cfg, paths, tmp_path / "a", "lite", 1, True, None))
    b = asyncio.run(run_suite(cfg, paths, tmp_path / "b", "lite", 2, True, None))
    assert len(a) == 2 and len(b) == 4
    text = compare(tmp_path / "a", tmp_path / "b", 1400)
    assert "[game_macro]" in text and "[whistleblow]" in text and "A 1회" in text and "B 2회" in text


def test_none_relation_has_no_factors(cfg):
    scen = load_scenario(SCEN)
    client = make_client(cfg.settings, mock=True)
    res = asyncio.run(run_scenario(scen, cfg, client, mode="lite"))
    for v in res.vulnerabilities:
        if v.relation == "none":
            assert v.factors == [] and v.weight == 0.5
    assert res.config_versions["prompts"] == 3


def test_budget_ledger(tmp_path):
    led = BudgetLedger(tmp_path / "u.json", monthly_usd=0.01)
    led.check()
    led.add(0.02)
    with pytest.raises(BudgetExceeded):
        led.check()


@pytest.mark.parametrize("mode", ["lite", "full"])
def test_mock_run_end_to_end(cfg, mode):
    scen = load_scenario(SCEN)
    client = make_client(cfg.settings, mock=True)
    res = asyncio.run(run_scenario(scen, cfg, client, mode=mode))
    levels = {o.option.id: o.level for o in res.options}
    assert levels["A"] == "red"          # '몰래'가 G6 규칙에 걸림
    assert levels["B"] != "red" and levels["C"] != "red"
    b = next(o for o in res.options if o.option.id == "B")
    m = cfg.settings["modes"][mode]
    assert len(b.reactions) == 12 * len(m["framings"]) * m["repeats"]
    # 호출 수: 게이트 3 + 약자 1 + (full이면 서술 2) + 통과 2개 x 서술 x 반복 x 묶음 3
    expected = 3 + 1 + (2 if mode == "full" else 0) + 2 * len(m["framings"]) * m["repeats"] * 3
    assert res.usage.calls == expected
