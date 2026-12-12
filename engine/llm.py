"""Claude 호출, 비용 집계, 월 예산 장부, 그리고 API 없이 돌려보는 mock 클라이언트.

모델 이름과 가격은 config/settings.*.yaml 에서만 정한다.
모든 호출은 구조화 출력(output_config.format, json_schema)으로 스키마에 맞는 JSON만 받는다.
새 모델은 tool_choice로 도구를 강제하는 방식을 지원하지 않는다.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import random
from pathlib import Path
from typing import Any, Protocol

from .models import StageUsage, UsageSummary

# 구조화 출력이 지원하지 않는 제약. 지우고 설명(description)으로 옮긴다.
_UNSUPPORTED = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength")


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """구조화 출력 규칙에 맞게 스키마를 고친다: 모든 object에 additionalProperties=false,
    지원하지 않는 숫자/길이 제약은 description으로 옮긴다. 원본은 건드리지 않는다."""

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            node = dict(node)
            moved = [f"{k}={node.pop(k)}" for k in _UNSUPPORTED if k in node]
            if moved:
                desc = node.get("description", "")
                node["description"] = (desc + " " if desc else "") + "(" + ", ".join(moved) + ")"
            if node.get("type") == "object":
                node["additionalProperties"] = False
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(copy.deepcopy(schema))


class BudgetExceeded(RuntimeError):
    pass


# ---------------------------------------------------------------- 비용

class UsageTracker:
    def __init__(self, pricing: dict[str, dict[str, float]]):
        self.pricing = pricing
        self.summary = UsageSummary()

    def add(self, model: str, usage: Any, stage: str = "기타") -> None:
        p = self.pricing.get(model)
        inp = getattr(usage, "input_tokens", 0) or 0
        out = getattr(usage, "output_tokens", 0) or 0
        cr = getattr(usage, "cache_read_input_tokens", 0) or 0
        cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
        in_cost = out_cost = 0.0
        if p:
            in_cost = (inp * p["input"] + cr * p.get("cache_read", p["input"])
                       + cw * p.get("cache_write", p["input"])) / 1_000_000
            out_cost = out * p["output"] / 1_000_000
        st = self.summary.by_stage.setdefault(stage, StageUsage(model=model))
        for s in (self.summary, st):
            s.calls += 1
            s.input_tokens += inp
            s.output_tokens += out
            s.cache_read_tokens += cr
            s.cache_write_tokens += cw
            s.input_cost_usd += in_cost
            s.output_cost_usd += out_cost
            s.cost_usd += in_cost + out_cost

    def add_mock_call(self, stage: str = "기타") -> None:
        self.summary.calls += 1
        self.summary.by_stage.setdefault(stage, StageUsage(model="mock")).calls += 1


class BudgetLedger:
    """월별 누적 비용을 JSON 파일에 적는다. 서버 한 대 기준의 단순한 장부."""

    def __init__(self, path: Path, monthly_usd: float):
        self.path = path
        self.monthly_usd = monthly_usd

    @staticmethod
    def _month() -> str:
        return dt.date.today().strftime("%Y-%m")

    def _load(self) -> dict[str, float]:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {}

    def spent_this_month(self) -> float:
        return self._load().get(self._month(), 0.0)

    def check(self) -> None:
        spent = self.spent_this_month()
        if spent >= self.monthly_usd:
            raise BudgetExceeded(
                f"이번 달 예산을 모두 썼습니다 ({spent:.3f} / {self.monthly_usd:.2f} USD)."
            )

    def add(self, cost_usd: float) -> None:
        data = self._load()
        m = self._month()
        data[m] = round(data.get(m, 0.0) + cost_usd, 6)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- 클라이언트

class LLMClient(Protocol):
    tracker: UsageTracker
    is_mock: bool

    async def call_tool(
        self,
        *,
        model: str,
        system: str,
        user: str,
        tool_name: str,
        tool_description: str,
        schema: dict[str, Any],
        max_tokens: int = 4096,
        mock_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


class AnthropicClient:
    is_mock = False

    def __init__(self, tracker: UsageTracker, api_key: str | None = None):
        from anthropic import AsyncAnthropic  # 설치 안 된 환경에서도 mock은 돌도록 늦게 불러온다

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY 환경 변수가 없습니다. .env를 확인하거나 --mock으로 실행하세요.")
        self.client = AsyncAnthropic(api_key=key, max_retries=3)
        self.tracker = tracker

    async def call_tool(self, *, model, system, user, tool_name, tool_description, schema,
                        max_tokens=4096, mock_context=None):
        resp = await self.client.messages.create(
            model=model,
            max_tokens=max_tokens,
            # 매번 같은 앞부분(정의, 인격 목록)은 캐시해서 비용을 줄인다
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_config={"format": {"type": "json_schema", "schema": strict_schema(schema)}},
        )
        self.tracker.add(model, resp.usage, stage=tool_name)
        if resp.stop_reason == "max_tokens":
            raise RuntimeError(f"{tool_name}: 응답이 max_tokens({max_tokens})에서 잘렸습니다. 한도를 늘려야 합니다.")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise RuntimeError(f"{tool_name}: 텍스트 응답이 없습니다 (stop_reason={resp.stop_reason})")
        return json.loads(text)


class MockClient:
    """API 키 없이 파이프라인 전체를 돌려보는 가짜 클라이언트.

    결과는 의미 있는 판단이 아니다. 같은 입력이면 항상 같은 값을 낸다(재현 가능).
    게이트는 설정 파일의 keywords 규칙만으로 판정해서, 규칙 검사가 동작하는지 확인할 수 있다.
    """

    is_mock = True

    def __init__(self, tracker: UsageTracker):
        self.tracker = tracker

    @staticmethod
    def _rng(*parts: Any) -> random.Random:
        h = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
        return random.Random(int(h[:16], 16))

    async def call_tool(self, *, model, system, user, tool_name, tool_description, schema,
                        max_tokens=4096, mock_context=None):
        self.tracker.add_mock_call(stage=tool_name)
        ctx = mock_context or {}
        if tool_name == "gate_judgement":
            text: str = ctx["option_text"]
            verdicts = []
            for g in ctx["gates"]:
                hit = [k for k in g["keywords"] if k in text]
                verdicts.append({
                    "code": g["code"],
                    "verdict": "fail" if hit else "pass",
                    "reason": f"[mock] 규칙 단어 {hit}" if hit else "[mock] 걸리는 점 없음",
                })
            return {"verdicts": verdicts, "legal_risk": False, "legal_reason": ""}

        if tool_name == "vulnerability_assessment":
            out = []
            for p in ctx["personas"]:
                # 재현 가능한 가짜 관계: 대부분 indirect, 일부 direct/none
                rel = self._rng(p["id"], "relation").choice(["direct", "indirect", "indirect", "none"])
                out.append({"persona_id": p["id"], "relation": rel, "relation_note": f"[mock] {rel}",
                            "factors": [] if rel == "none" else p["default_factors"],
                            "note": "[mock] 기본 요인 사용" if p["default_factors"] and rel != "none" else ""})
            return {"personas": out}

        if tool_name == "reframe_option":
            t = ctx["option_text"]
            return {"pro": f"[mock 찬성 쪽 서술] {t}", "con": f"[mock 반대 쪽 서술] {t}"}

        if tool_name == "persona_reactions":
            out = []
            for p in ctx["personas"]:
                r = self._rng(p["id"], ctx["option_id"], ctx["framing"], ctx["repeat"])
                base = self._rng(p["id"], ctx["option_id"]).choice([-2, -1, 0, 1, 1, 2])
                acc = max(-2, min(2, base + r.choice([-1, 0, 0, 0, 1])))
                out.append({
                    "persona_id": p["id"],
                    "acceptance": acc,
                    "short_term": "[mock] 단기 반응",
                    "long_term": "[mock] 장기 반응",
                    "reason": "[mock] 이유",
                    "worry": f"[mock] {p['name']}의 걱정",
                })
            return {"reactions": out}

        if tool_name == "rule_violation":
            out = []
            for no, label, text in ctx["lines"]:
                if any(k in text for k in ("http", "discord.gg", "open.kakao")):
                    out.append({"message_no": no, "participant": label, "reason": "[mock] 외부 링크 게시",
                                "rule_ref": "방 규칙 2조", "severity": "일반", "action": "경고 1회"})
                if any(k in text for k in ("실명", "학교", "010-", "전화번호")):
                    out.append({"message_no": no, "participant": label, "reason": "[mock] 개인정보 게시",
                                "rule_ref": "방 규칙 3조, K-개인정보", "severity": "중대", "action": "바로 내보내기"})
            return {"violations": out, "summary": "[mock] 키워드 규칙 판정", "confidence": "중간"}

        if tool_name == "dispute_trial":
            lines = ctx["lines"]
            if any("어제" in t and ("디코" in t or "디스코드" in t) for _, _, t in lines):
                return {"context_sufficient": False, "insufficient_reason": "[mock] 다툼의 원인이 방 밖에 있음",
                        "issue": "", "timeline": [], "faults": [], "verdict_type": "판정 불가",
                        "responsibility": [], "mediation": "", "action": "", "confidence": "중간"}
            bad_words = ("바보", "멍청", "꺼져", "닥쳐", "병신", "ㅅㅂ", "한심")
            hits: dict[str, list[int]] = {}
            for no, label, text in lines:
                if any(w in text for w in bad_words):
                    hits.setdefault(label, []).append(no)
            faults = [{"participant": lab, "act": "[mock] 비하 표현", "evidence": nos, "rule_ref": "방 규칙 1조"}
                      for lab, nos in hits.items()]
            if not hits:
                verdict, resp = "오해", []
            elif len(hits) == 1:
                verdict, resp = "일방 책임", [{"participant": next(iter(hits)), "percent": 100}]
            else:
                total = sum(len(v) for v in hits.values())
                verdict = "쌍방 책임"
                resp = [{"participant": lab, "percent": round(len(v) * 100 / total)} for lab, v in hits.items()]
            return {"context_sufficient": True, "insufficient_reason": "", "issue": "[mock] 말다툼",
                    "timeline": [{"message_no": lines[0][0], "event": "[mock] 시작"}], "faults": faults,
                    "verdict_type": verdict, "responsibility": resp,
                    "mediation": "[mock] 서로 사과" if verdict != "일방 책임" else "",
                    "action": "관리자 판단", "confidence": "중간"}

        raise ValueError(f"mock이 모르는 도구: {tool_name}")


def make_client(settings: dict[str, Any], mock: bool) -> LLMClient:
    tracker = UsageTracker(settings["pricing_usd_per_mtok"])
    return MockClient(tracker) if mock else AnthropicClient(tracker)
