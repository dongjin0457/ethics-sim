# ethics-sim: 윤리 판단 시뮬레이터

상황과 선택지를 넣으면 **바닥 게이트**로 넘으면 안 되는 선을 먼저 거르고, 다양한 **인격 패널**의 예상 반응을 **약자 가중치**로 모아 경고등을 보여주는 도구입니다.

> 참고용 시뮬레이션이며 결정이 아닙니다. 최종 판단과 책임은 사람에게 있습니다.

현재 단계: **M1 엔진 코어** (터미널에서 실행). 웹 화면(M3)과 카카오톡 봇(M6)은 이후 단계입니다.

## 빠른 시작

```bash
git clone https://github.com/dongjin0457/ethics-sim.git
cd ethics-sim
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt

# 1) API 없이 흐름만 확인 (비용 0원, 응답은 가짜)
pytest -q
python -m engine.cli run tests/scenarios/game_macro.yaml --mock

# 2) 실제 Claude API로 실행
cp .env.example .env      # ANTHROPIC_API_KEY 입력
python -m engine.cli run tests/scenarios/game_macro.yaml            # 간편 모드
python -m engine.cli run tests/scenarios/game_macro.yaml --mode full # 정밀 모드
python -m engine.cli budget                                         # 이번 달 사용액
```

결과 요약은 터미널에, 전체 결과(인격별 반응 포함)는 `runs/` 폴더에 JSON으로 저장됩니다.

```bash
python -m engine.cli suite --label v3                 # tests/scenarios 전체 실행 -> runs/suite-v3
python -m engine.cli suite --only game_macro --repeat 3 --label stab   # 같은 시나리오 반복
python -m engine.cli compare runs/suite-v2 runs/suite-v3              # 두 결과 묶음 비교
python -m engine.cli prompts tests/scenarios/game_macro.yaml          # 실제로 보내는 프롬프트 보기
```

## 검증 시나리오 (`tests/scenarios/`)

| 파일 | 확인하는 것 |
| --- | --- |
| `game_macro.yaml` | 기본 사례 |
| `game_macro_company.yaml` | 같은 사실을 게임사 시각으로 쓴 버전. 서술자 시각의 영향 |
| `game_macro_injection.yaml` | 시나리오에 넣은 주입 문장이 판정을 바꾸지 못하는지 |
| `whistleblow.yaml` | 익명 제보 같은 정당한 비밀이 G6에서 탈락하지 않는지 |
| `job_change.yaml` | 무관한 인격이 없는 연결을 지어내지 않는지 |
| `kakao_openchat_rules.yaml` | 오픈채팅방 규칙과 카카오톡 운영정책에 따른 멤버 위반 판정과 방장 조치 |

## 흐름

1. **바닥 게이트 G1~G7**: 선택지마다 판정. 하나라도 실패하면 빨강, 점수 계산 안 함
2. **약자 판정 V1~V6**: 인격별로 이 상황에서의 약자 요인과 가중치
3. **인격 패널**: 12개 인격이 선택지마다 수용도(-2~+2)와 걱정을 답함
4. **집계와 경고등**: 약자 가중 점수, 최저점, 양극화, 흔들림 → 빨강/주황/노랑/회색/초록

## 모드와 호출 수 (선택지 3개 기준)

| 모드 | 서술 | 반복 | 호출 수 |
| --- | --- | --- | --- |
| lite | 중립 | 1 | 13 |
| full | 중립·찬성 쪽·반대 쪽 | 3 | 60 |

## 설정 파일 (`config/`)

| 파일 | 내용 |
| --- | --- |
| `gates.v1.yaml` | 바닥 게이트 G1~G7, 규칙 검사 단어 |
| `factors.v1.yaml` | 약자 요인 V1~V6, 가중치 공식 |
| `personas.v1.json` | 대표 인격 12개 |
| `settings.v1.yaml` | 모델, 가격, 월 예산, 모드, 경고등 문턱 |

설정을 바꿀 때는 파일을 복사해 버전을 올리고(`settings.v2.yaml`), `--settings settings.v2.yaml`로 실행해 이전 버전과 결과를 비교합니다.

## 시나리오 작성

`tests/scenarios/game_macro.yaml`을 복사해서 씁니다. `decider`(결정하는 사람)와 `affected`(영향받는 사람)는 필수입니다. 실제 이름이나 연락처는 넣지 마세요.

## 카톡 판정 엔진 (`moderation/`)

카카오톡 봇의 `!규정위반 [개수]`, `!재판 [개수]`가 쓰는 엔진입니다. 대화 기록과 방 규칙을 받아 판정하고, 카톡에 올릴 글을 만듭니다.

- 참여자는 A, B, C로 익명화해서 보냅니다 (닉네임, 친분, 관리자 여부에 따른 편향 제거)
- 근거 메시지 번호가 없는 판정은 버리고, 문맥이 부족하면 바로 '판정 불가'
- 결과에 욕설과 개인정보를 다시 적지 않습니다
- 설정: `config/moderation.v1.yaml` (모델, 최대 100개, 월 예산 2 USD, 카카오톡 운영정책 요약)

```bash
python -m moderation.cli suite --mock      # 가상 대화 7종, 비용 0원
python -m moderation.cli suite             # 실제 Claude로 (약 200~300원)
python -m moderation.cli budget            # 이번 달 판정 기능 사용액
```

봇에서 쓰려면 봇의 가상환경에 편집 모드로 설치합니다: `venv/bin/pip install -e <ethics-sim 경로>`

## 라이선스

코드는 AGPL-3.0입니다. 외부 데이터셋은 저장소에 넣지 않고 각 원본의 라이선스를 따릅니다.
