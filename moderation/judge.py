"""판정 엔진 본체: 익명화 → Claude 호출 → 검증 → 카톡용 글 만들기.

봇은 judge_sync()만 부른다. 같은 프로세스 안에서 한 번에 하나씩 부르는 것을 전제로 한다.
"""

from __future__ import annotations

import asyncio
import os
import re
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.config import ROOT, load_config
from engine.llm import BudgetExceeded, BudgetLedger, make_client

from . import prompts
from .models import ChatEntry, JudgeResult, Mode

CONFIG_PATH = ROOT / "config" / "moderation.v1.yaml"
SEVERITIES = ("경미", "일반", "중대")
CONFIDENCES = ("낮음", "중간", "높음")
DISCLAIMER = "AI 참고 의견 · 최종 판단은 관리자"

__all__ = ["BudgetExceeded", "ModConfig", "load_mod_config", "anonymize", "judge", "judge_sync"]


@dataclass
class ModConfig:
    raw: dict[str, Any]
    pricing_settings: dict[str, Any]

    @property
    def version(self) -> int:
        return int(self.raw["version"])

    @property
    def max_messages(self) -> int:
        return int(self.raw["max_messages"])

    def ledger(self) -> BudgetLedger:
        b = self.raw["budget"]
        path = os.environ.get("ETHICS_SIM_MOD_LEDGER") or str(ROOT / b["ledger_path"])
        return BudgetLedger(Path(path), float(b["monthly_usd"]))


def load_mod_config(path: Path = CONFIG_PATH) -> ModConfig:
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return ModConfig(raw=raw, pricing_settings=load_config().settings)


# ---------------------------------------------------------------- 익명화

def _label_for(i: int) -> str:
    letters = string.ascii_uppercase
    return letters[i] if i < 26 else f"{letters[i % 26]}{i // 26 + 1}"


def _entry_text(e: ChatEntry, clip: int) -> str:
    def c(s: str | None) -> str:
        s = (s or "").replace("\n", " ").strip()
        return s if len(s) <= clip else s[:clip] + "…"

    if e.text is None:
        body = "(원본 복원 실패)"
    else:
        body = c(e.text)
    if e.kind == "deleted":
        return f"(삭제됨) {body}"
    if e.kind == "hidden":
        return f"(가려짐) {body}"
    if e.kind == "edited":
        return f"(수정됨, 원본: {c(e.orig) if e.orig is not None else '복원 실패'}) {body}"
    return body


def anonymize(entries: list[ChatEntry], clip: int = 300):
    """처음 등장한 순서대로 A, B, C를 붙이고, 본문 안의 닉네임도 라벨로 바꾼다.
    반환: (번호·라벨·본문 목록, uid→라벨, 라벨→닉네임)"""
    labels: dict[str, str] = {}
    names: dict[str, str] = {}
    for e in entries:
        if e.uid not in labels:
            lab = _label_for(len(labels))
            labels[e.uid] = lab
            names[lab] = e.name
    # 긴 닉네임부터 바꿔야 '민트'가 '민트초코'를 먼저 망가뜨리지 않는다. 2글자 미만은 오탐이 많아 건너뛴다.
    swaps = sorted(((n, f"참여자 {lab}") for lab, n in names.items() if n and len(n) >= 2),
                   key=lambda x: -len(x[0]))
    lines: list[tuple[int, str, str]] = []
    for i, e in enumerate(entries, start=1):
        text = _entry_text(e, clip)
        for name, repl in swaps:
            text = text.replace(name, repl)
        lines.append((i, labels[e.uid], text))
    return lines, labels, names


# ---------------------------------------------------------------- 검증

def _pick(value: Any, allowed: tuple[str, ...], default: str) -> str:
    v = str(value or "").strip()
    return v if v in allowed else default


def validate_violation(raw: dict[str, Any], n: int, labels: set[str]) -> tuple[dict[str, Any], list[str]]:
    dropped: list[str] = []
    out = []
    for v in raw.get("violations", []):
        no = v.get("message_no")
        if not isinstance(no, int) or not 1 <= no <= n:
            dropped.append(f"범위 밖 메시지 번호 {no}")
            continue
        p = str(v.get("participant", "")).upper()
        if p not in labels:
            dropped.append(f"모르는 참여자 {p}")
            continue
        out.append({
            "message_no": no, "participant": p, "reason": str(v.get("reason", "")).strip(),
            "rule_ref": str(v.get("rule_ref", "")).strip() or "대화 예의",
            "severity": _pick(v.get("severity"), SEVERITIES, "일반"),
            "action": str(v.get("action", "")).strip() or "관리자 판단",
        })
    out.sort(key=lambda x: x["message_no"])
    return {
        "violations": out,
        "summary": str(raw.get("summary", "")).strip(),
        "confidence": _pick(raw.get("confidence"), CONFIDENCES, "중간"),
    }, dropped


def validate_trial(raw: dict[str, Any], n: int, labels: set[str]) -> tuple[dict[str, Any], list[str]]:
    dropped: list[str] = []
    verdict = _pick(raw.get("verdict_type"), tuple(prompts.VERDICTS), "판정 불가")
    sufficient = bool(raw.get("context_sufficient", False))
    reason = str(raw.get("insufficient_reason", "")).strip()

    faults = []
    for f in raw.get("faults", []):
        p = str(f.get("participant", "")).upper()
        ev = sorted({x for x in f.get("evidence", []) if isinstance(x, int) and 1 <= x <= n})
        if p not in labels:
            dropped.append(f"모르는 참여자 {p}")
            continue
        if not ev:
            dropped.append(f"근거 번호 없는 잘못 ({p}: {f.get('act', '')})")
            continue
        faults.append({"participant": p, "act": str(f.get("act", "")).strip(), "evidence": ev,
                       "rule_ref": str(f.get("rule_ref", "")).strip() or "대화 예의"})

    timeline = [
        {"message_no": t["message_no"], "event": str(t.get("event", "")).strip()}
        for t in raw.get("timeline", [])
        if isinstance(t.get("message_no"), int) and 1 <= t["message_no"] <= n
    ]

    if not sufficient or verdict == "판정 불가":
        verdict = "판정 불가"
        reason = reason or "대화만으로 판단하기 어렵습니다."
        faults, timeline = [], []
    elif verdict in ("일방 책임", "쌍방 책임") and not faults:
        dropped.append("근거 있는 잘못이 하나도 없어 판정 불가로 바꿈")
        verdict, reason, timeline = "판정 불가", "근거 메시지로 뒷받침되는 잘못을 찾지 못했습니다.", []

    resp: list[dict[str, Any]] = []
    if verdict in ("일방 책임", "쌍방 책임"):
        at_fault = {f["participant"] for f in faults}
        for r in raw.get("responsibility", []):
            p = str(r.get("participant", "")).upper()
            pct = r.get("percent")
            if p in at_fault and isinstance(pct, int) and pct > 0:
                resp.append({"participant": p, "percent": pct})
        total = sum(r["percent"] for r in resp)
        if resp and total != 100:
            # 합이 100이 되게 비율을 맞추고, 반올림 오차는 가장 큰 쪽에 몰아준다
            for r in resp:
                r["percent"] = round(r["percent"] * 100 / total)
            resp.sort(key=lambda r: -r["percent"])
            resp[0]["percent"] += 100 - sum(r["percent"] for r in resp)
        resp.sort(key=lambda r: -r["percent"])

    return {
        "verdict_type": verdict,
        "insufficient_reason": reason if verdict == "판정 불가" else "",
        "issue": str(raw.get("issue", "")).strip() if verdict != "판정 불가" else "",
        "timeline": timeline,
        "faults": faults,
        "responsibility": resp,
        "mediation": str(raw.get("mediation", "")).strip() if verdict in ("쌍방 책임", "오해") else "",
        "action": str(raw.get("action", "")).strip() if verdict != "판정 불가" else "",
        "confidence": _pick(raw.get("confidence"), CONFIDENCES, "중간"),
    }, dropped


# ---------------------------------------------------------------- 카톡용 글

# "참여자 A" 꼴, 또는 모델이 "참여자"를 빼먹고 쓴 맨 라벨("A가", "B님", "A와 B").
# 맨 라벨은 앞뒤에 영문·숫자가 붙지 않은 대문자만 잡고("K-개인정보" 같은 정책 코드 제외), 실제 라벨 목록에 있을 때만 바꾼다.
# 한 번의 치환으로 처리해서 바꾼 닉네임 속 글자를 다시 바꾸지 않는다.
_LABEL_RE = re.compile(r"참여자\s?([A-Z]\d*)(?![A-Za-z0-9])|(?<![A-Za-z0-9])([A-Z]\d*)(?![A-Za-z0-9\-])")


def _named(text: str, names: dict[str, str]) -> str:
    def sub(m: re.Match) -> str:
        lab = m.group(1) or m.group(2)
        return names.get(lab, m.group(0))
    return _LABEL_RE.sub(sub, text or "")


def _who(label: str, names: dict[str, str]) -> str:
    return names.get(label, label)


def format_violation(d: dict[str, Any], names: dict[str, str], n: int, first_name: str) -> tuple[str, str]:
    vs = d["violations"]
    head = [f"⚖️ 규정위반 판정 ({DISCLAIMER})", f"범위: {first_name}님 메시지부터 {n}개"]
    head.append(f"결과: 위반 {len(vs)}건" if vs else "결과: 위반 없음")
    lines = list(head)
    for v in vs:
        lines.append(f"• #{v['message_no']} {_who(v['participant'], names)} — {v['rule_ref']} ({v['severity']})")
        lines.append(f"   {_named(v['reason'], names)}")
        lines.append(f"   권장: {_named(v['action'], names)}")
    if d["summary"]:
        lines.append(f"요약: {_named(d['summary'], names)}")
    lines.append(f"확신도: {d['confidence']} · 읽은 대화 {n}개")
    return "\n".join(head), "\n".join(lines)


def format_trial(d: dict[str, Any], names: dict[str, str], n: int, first_name: str) -> tuple[str, str]:
    head = [f"⚖️ 재판 결과 ({DISCLAIMER})", f"범위: {first_name}님 메시지부터 {n}개"]
    if d["verdict_type"] == "판정 불가":
        conclusion = "결론: 판정 불가"
        lines = head + [conclusion, f"이유: {_named(d['insufficient_reason'], names)}",
                        "범위를 다시 지정해 주세요. 대화를 추가로 가져오지는 않습니다.",
                        f"확신도: {d['confidence']} · 읽은 대화 {n}개"]
        return "\n".join(head + [conclusion]), "\n".join(lines)

    ratio = ""
    if d["responsibility"]:
        ratio = " (" + " : ".join(f"{_who(r['participant'], names)} {r['percent']}" for r in d["responsibility"]) + ")"
    conclusion = f"결론: {d['verdict_type']}{ratio}"
    lines = head + [f"쟁점: {_named(d['issue'], names)}", conclusion]
    if d["faults"]:
        lines.append("잘못:")
        for f in d["faults"]:
            ev = ", ".join(f"#{x}" for x in f["evidence"])
            lines.append(f"• {_who(f['participant'], names)}: {_named(f['act'], names)} [{ev}] ({f['rule_ref']})")
    if d["timeline"]:
        lines.append("흐름:")
        for t in d["timeline"]:
            lines.append(f"  #{t['message_no']} {_named(t['event'], names)}")
    if d["mediation"]:
        lines.append(f"중재안: {_named(d['mediation'], names)}")
    if d["action"]:
        lines.append(f"권장 조치: {_named(d['action'], names)}")
    lines.append(f"확신도: {d['confidence']} · 읽은 대화 {n}개")
    return "\n".join(head + [conclusion]), "\n".join(lines)


# ---------------------------------------------------------------- 실행

async def judge(
    mode: Mode,
    entries: list[ChatEntry],
    rules: str | None,
    mock: bool = False,
    cfg: ModConfig | None = None,
    use_ledger: bool = True,
) -> JudgeResult:
    cfg = cfg or load_mod_config()
    if not entries:
        raise ValueError("판정할 메시지가 없습니다.")
    entries = entries[: cfg.max_messages]
    ledger = cfg.ledger() if use_ledger and not mock else None
    if ledger:
        ledger.check()

    rules_text = (rules or "").strip() or cfg.raw["default_room_rules"]
    policy = cfg.raw["kakao_policy"]
    lines, labels, names = anonymize(entries, cfg.raw["max_chars_per_message"])
    n = len(lines)
    label_list = sorted(names)

    client = make_client(cfg.pricing_settings, mock=mock)
    mock_ctx = {"lines": lines, "labels": label_list}
    try:
        if mode == "violation":
            raw = await client.call_tool(
                model=cfg.raw["model"], system=prompts.violation_system(rules_text, policy),
                user=prompts.violation_user(lines), tool_name="rule_violation",
                tool_description="규정 위반 판정", schema=prompts.violation_schema(n, label_list),
                max_tokens=cfg.raw["max_tokens"]["violation"], mock_context=mock_ctx,
            )
            data, dropped = validate_violation(raw, n, set(label_list))
        else:
            raw = await client.call_tool(
                model=cfg.raw["model"], system=prompts.trial_system(rules_text, policy),
                user=prompts.trial_user(lines), tool_name="dispute_trial",
                tool_description="분쟁 판결", schema=prompts.trial_schema(n, label_list),
                max_tokens=cfg.raw["max_tokens"]["trial"], mock_context=mock_ctx,
            )
            data, dropped = validate_trial(raw, n, set(label_list))
    finally:
        if ledger:
            ledger.add(client.tracker.summary.cost_usd)

    first_name = entries[0].name
    fmt = format_violation if mode == "violation" else format_trial
    preview, text = fmt(data, names, n, first_name)
    return JudgeResult(
        mode=mode, n_messages=n, labels=labels, names=names, data=data, dropped=dropped,
        cost_usd=client.tracker.summary.cost_usd, prompt_version=prompts.MOD_PROMPT_VERSION,
        config_version=cfg.version, preview=preview, text=text,
    )


def judge_sync(mode: Mode, entries: list[dict[str, Any]] | list[ChatEntry], rules: str | None, **kw) -> JudgeResult:
    """봇(동기 코드)에서 부르는 입구. 봇의 작업 스레드 안에서 호출한다."""
    es = [e if isinstance(e, ChatEntry) else ChatEntry(**e) for e in entries]
    return asyncio.run(judge(mode, es, rules, **kw))
