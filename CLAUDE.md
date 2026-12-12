# CLAUDE.md

이 저장소에서 Claude Code가 지킬 작업 규칙.

## 프로젝트

윤리 판단 시뮬레이터. 바닥 게이트 → 약자 판정 → 인격 패널 → 집계·경고등.
설계 문서: 윤리 판단 시뮬레이터 제안서 (Claude Docs, "웹 MVP 설계" 탭 포함).

## 역할 분담

- 사람(저장소 주인) = 명세와 결정. 게이트, 약자 요인, 문턱 값, 모드 같은 판단 기준은 사람이 정한다.
- Claude Code = 구현. 판단 기준을 바꾸는 변경은 제안만 하고 직접 바꾸지 않는다.

## 구조 규칙

- `engine/`은 화면을 모른다. 웹(`api/`, `web/`)과 봇(`bots/`)은 `engine.runner.run_scenario()`만 부른다.
- 모델 이름, 가격, 문턱 값은 `config/settings.*.yaml`에만 둔다. 코드에 숫자를 박지 않는다.
- 판단 기준(`config/`)을 바꾸면 그 설정 파일의 버전을 올린다.
- 프롬프트(`engine/prompts.py`)를 바꾸면 `PROMPT_VERSION`을 올리고 파일 머리말에 변경 내용을 한 줄 적은 뒤, `python -m engine.cli prompts tests/scenarios/game_macro.yaml --out docs/prompts.md`로 문서를 다시 만든다.
- 순수 계산(`aggregate.py`, `signals.py`)은 LLM 없이 테스트한다.

## 확인 방법

- 모든 변경 후 `pytest -q`
- 파이프라인 확인은 `python -m engine.cli run tests/scenarios/game_macro.yaml --mock` (비용 0원)
- 검증 세트 전체는 `python -m engine.cli suite --mock`, 실제 실행 결과 비교는 `python -m engine.cli compare <이전 폴더> <이후 폴더>`
- 실제 API 실행은 사람이 요청할 때만. 월 예산은 7 USD(약 1만 원)

## 하지 말 것

- `.env`, `runs/`, `data/`를 커밋하지 않는다.
- 외부 데이터셋 파일을 저장소에 넣지 않는다 (다운로드 스크립트로만 받는다).
- 사용자 입력에 든 개인정보를 로그나 결과 파일에 그대로 남기지 않는다.

## 카톡 판정 엔진 (moderation/)

- 카카오톡 봇(kakao-community-bot-prod 저장소의 bots/judge.py)이 `moderation.judge.judge_sync()`만 부른다. moderation/은 카톡을 모른다.
- 프롬프트를 바꾸면 `moderation/prompts.py`의 MOD_PROMPT_VERSION을 올린다. 판단 기준(`config/moderation.*.yaml`)은 사람이 정한다.
- 확인: `python -m moderation.cli suite --mock`

## 마일스톤

M1 엔진 코어(완료) → M2 FastAPI + SQLite → M3 React(Vite) 화면 → M4 동의·익명 저장·버전 비교 → M5 VPS 배포 → M6 카카오톡 봇 → M7 실제 분포 반영
