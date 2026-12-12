"""판정 엔진의 입력과 결과 구조."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

Mode = Literal["violation", "trial"]
Kind = Literal["normal", "deleted", "hidden", "edited"]


class ChatEntry(BaseModel):
    """봇이 넘겨주는 메시지 하나. uid는 문자열로 받는다 (봇의 user_id가 매우 큰 정수라서)."""
    uid: str
    name: str
    text: str | None
    kind: Kind = "normal"
    orig: str | None = None   # 수정된 메시지의 원본
    time: str | None = None   # 표시용 "HH:MM"


class JudgeResult(BaseModel):
    mode: Mode
    n_messages: int
    labels: dict[str, str]            # uid -> "A"
    names: dict[str, str]             # "A" -> 닉네임
    data: dict[str, Any]              # 검증을 거친 엔진 출력
    dropped: list[str] = []           # 검증에서 버린 항목 설명 (디버그용)
    cost_usd: float = 0.0
    prompt_version: int = 0
    config_version: int = 0
    preview: str = ""
    text: str = ""
