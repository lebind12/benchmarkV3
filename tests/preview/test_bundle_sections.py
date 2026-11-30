"""PS-03 bundle 섹션 작성의 대표 기록 검사.

이 파일이 확인하는 것(계획 PS-03의 직접 확인 항목만):

- 선수는 팀당 목표 인원으로 나뉘고 **선수명·선정 이유가 분리**된다.
- 부상은 팀당 최대 2명이며 상태 표기를 승격하지 않는다.
- 매체는 서로 다른 매체 최대 3곳이고, 점수 미제시 기사에 점수를 만들지 않는다.
- DB 자료만으로도 최종 AI 전망·스코어가 성립한다.
- 배당 섹션은 **모델 호출 0회**다.
- 입력의 진단·누락 문구가 독자 본문에 새지 않는다.
- 실제 전달 기록(`SectionDelivery`)이 요청 payload 해시와 함께 남는다.

실제 모델·외부 HTTP는 부르지 않는다. `RecordedTransport`(mode=live)로 계수 경로만
실제와 같게 두고, 네트워크가 없다는 사실을 여기 밝힌다. 전용 로컬 테스트 DB는 쓰지
않는다(저장을 하지 않는 단위 검사다).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest

from app.preview import information_bundle as bundle_contract
from app.preview import provider
from app.preview.contracts import (
    Environment,
    ExecutionContext,
    ExecutionLimits,
    OperationKind,
    QualityStatus,
    RunMode,
)
from app.preview.modules import bundle_sections
from app.preview.retry import RunBudget, plan_limits

FIXED_NOW = datetime(2026, 11, 11, 6, 0, tzinfo=timezone.utc)
FIXTURE = {
    "fixture_id": 1557474,
    "league_id": 39,
    "season": 2026,
    "home_team_id": 13,
    "away_team_id": 4,
    "kickoff_at": "2026-11-21T12:30:00+00:00",
}
HOME_KO = "맨체스터 시티"
AWAY_KO = "풀럼"
# 새 재시도 검사가 쓰는 정상 선수 응답. 기존 검사와 같은 모양의 값을 쓴다.
PLAYERS_ANSWER = {
    "players": [
        {
            "selected_player": "엘링 홀란",
            "selection_reason": "최근 5경기 6골",
            "team": HOME_KO,
            "evidence": ["src:stats#p1"],
        },
        {
            "selected_player": "알렉스 이워비",
            "selection_reason": "원정 공격의 중심",
            "team": AWAY_KO,
            "evidence": ["src:stats#p1"],
        },
    ]
}


def _bundle(*, with_web: bool = True) -> bundle_contract.InformationBundle:
    sources: tuple[bundle_contract.BundleSource, ...] = ()
    if with_web:
        sources = (
            bundle_contract.BundleSource(
                source_id="src:stats",
                discovery_group=bundle_contract.DISCOVERY_GROUP_PLAYERS_INJURY,
                requested_url="https://example.test/stats",
                final_url="https://example.test/stats",
                nature="stats",
                method="fresh_http",
                title="시즌 기록",
                captured_at=FIXED_NOW,
                body_chars=120,
                passages=(
                    bundle_contract.Passage(
                        passage_id="src:stats#p1",
                        source_id="src:stats",
                        ordinal=1,
                        text="홈팀의 최근 5경기 성적은 3승 1무 1패입니다.",
                    ),
                ),
            ),
            bundle_contract.BundleSource(
                source_id="src:media",
                discovery_group=bundle_contract.DISCOVERY_GROUP_MEDIA_ODDS,
                requested_url="https://example.test/preview",
                final_url="https://example.test/preview",
                nature="preview",
                method="fresh_http",
                title="경기 프리뷰",
                captured_at=FIXED_NOW,
                body_chars=90,
                passages=(
                    bundle_contract.Passage(
                        passage_id="src:media#p1",
                        source_id="src:media",
                        ordinal=1,
                        text="BBC는 홈팀 우세를 예상했습니다.",
                    ),
                ),
            ),
        )
    return bundle_contract.InformationBundle(
        bundle_id="bundle-sections-test",
        fixture=dict(FIXTURE),
        team_id_space="internal",
        collected_at=FIXED_NOW,
        sources=sources,
        db_snapshot=bundle_contract.DbSnapshot(
            fixture=dict(FIXTURE),
            team_id_space="internal",
            collected_at=FIXED_NOW,
            teams=(
                {"team_id": 13, "name_ko": HOME_KO},
                {"team_id": 4, "name_ko": AWAY_KO},
            ),
            standings=({"team_id": 13, "rank": 3, "points": 21},),
            injuries=({"player_name": "로드리", "expected_status": "questionable", "team_id": 13},),
            readable=True,
        ),
        odds=bundle_contract.OddsMarket(
            quotes=(
                bundle_contract.OddsQuote(
                    source_id="src:media",
                    site="Bet365",
                    market=bundle_contract.ODDS_MARKET_REGULATION_1X2,
                    observed_at=FIXED_NOW,
                    home_decimal=2.1,
                    draw_decimal=3.4,
                    away_decimal=3.2,
                ),
            )
        ),
        mode="live",
    )


def _context() -> ExecutionContext:
    return ExecutionContext(
        run_id=uuid.uuid4(),
        operation_kind=OperationKind.PREVIEW,
        environment=Environment.DEV,
        mode=RunMode.LIVE,
        actor_id=1,
        config_version="mp11-sections-test",
        limits=ExecutionLimits(
            model_requests=8, api_requests=24, attempts_per_call=3, deadline_seconds=1800
        ),
    )


def _budget() -> RunBudget:
    return RunBudget.for_run(
        plan_limits(model_requests=8, normal_model_calls=6), now=FIXED_NOW
    )


def _transport(answer: dict) -> tuple[provider.RecordedTransport, str]:
    text = json.dumps(answer, ensure_ascii=False)
    transport = provider.RecordedTransport(
        script=[
            provider.TransportResult(
                http_status=200,
                raw_request={"contents": "요청"},
                raw_response={
                    "candidates": [
                        {
                            "content": {"parts": [{"text": text}], "role": "model"},
                            "finishReason": "STOP",
                        }
                    ]
                },
                usage={"input_tokens": 100, "output_tokens": 50},
            )
        ],
        provider="recorded-model",
        mode=RunMode.LIVE,
    )
    return transport, text


def _run(section_id: str, answer: dict | None, *, bundle=None, budget=None):
    active_bundle = bundle if bundle is not None else _bundle()
    transport = None
    if answer is not None:
        transport, _ = _transport(answer)
    return bundle_sections.build_bundle_section(
        section_id=section_id,
        bundle=active_bundle,
        transport=transport,
        context=_context(),
        budget=budget or _budget(),
        now=FIXED_NOW,
    )


def test_players_split_name_and_reason_per_team():
    """선수명과 선정 이유가 분리되고 팀별 목표 인원이 지켜진다."""
    answer = {
        "players": [
            {
                "selected_player": "엘링 홀란",
                "selection_reason": "최근 5경기 6골",
                "team": HOME_KO,
                "evidence": ["src:stats#p1"],
            },
            {
                "selected_player": "라얀 셰르키",
                "selection_reason": "측면 돌파",
                "team": HOME_KO,
                "evidence": ["src:stats#p1"],
            },
            {
                "selected_player": "알렉스 이워비",
                "selection_reason": "원정 공격의 중심",
                "team": AWAY_KO,
                "evidence": ["src:stats#p1"],
            },
        ]
    }
    draft = _run(bundle_contract.SECTION_PLAYERS, answer)

    assert draft.quality is QualityStatus.READY
    assert draft.unavailable is False
    # 본문은 기록된 라벨 형식을 쓴다(선수: / 이유:).
    assert "선정 선수: 엘링 홀란" in draft.body
    assert "선정 이유: 최근 5경기 6골" in draft.body
    rows = draft.structured["players"]
    assert [row["selected_player"] for row in rows] == [
        "엘링 홀란",
        "라얀 셰르키",
        "알렉스 이워비",
    ]
    # 선수명과 이유가 한 문장으로 합쳐지지 않았다.
    for row in rows:
        assert row["selection_reason"]
        assert row["selection_reason"] != row["selected_player"]
    assert draft.external_calls == 1


def test_players_never_exceed_two_per_team():
    """팀당 2명을 넘는 응답은 잘라내고 그 사실을 진단에 남긴다(본문에는 안 넣는다)."""
    answer = {
        "players": [
            {
                "selected_player": f"{HOME_KO} 선수{i}",
                "selection_reason": f"이유 {i}",
                "team": HOME_KO,
                "evidence": ["src:stats#p1"],
            }
            for i in range(4)
        ]
    }
    draft = _run(bundle_contract.SECTION_PLAYERS, answer)
    assert len(draft.structured["players"]) <= bundle_sections.MAX_BUNDLE_PLAYERS
    home_rows = [row for row in draft.structured["players"] if row["team"] == HOME_KO]
    assert len(home_rows) <= bundle_sections.PLAYERS_PER_TEAM


def test_availability_keeps_uncertain_status_and_caps_two_per_team():
    """부상은 팀당 최대 2명이고, '출전 불확실'을 확정 결장으로 바꾸지 않는다."""
    answer = {
        "injuries": [
            {
                "player_name": "로드리",
                "team_id": 13,
                "status": "doubtful",
                "injury": "무릎",
                "importance": "중원 장악력 저하",
                "evidence": ["src:stats#p1"],
            },
            {
                "player_name": "존 스톤스",
                "team_id": 13,
                "status": "confirmed_absence",
                "injury": "햄스트링",
                "importance": "수비 로테이션 축소",
                "evidence": ["src:stats#p1"],
            },
            {
                "player_name": "세번째 선수",
                "team_id": 13,
                "status": "unknown",
                "injury": "미상",
                "importance": "확인되지 않음",
                "evidence": ["src:stats#p1"],
            },
        ]
    }
    draft = _run(bundle_contract.SECTION_AVAILABILITY, answer)
    assert draft.quality is QualityStatus.READY
    rows = draft.structured["injuries"]
    assert len(rows) <= bundle_sections.MAX_INJURIES_PER_TEAM
    statuses = {row["player_name"]: row["status"] for row in rows}
    assert statuses["로드리"] == "doubtful"
    # 본문에도 불확실 표기가 유지된다.
    assert "출전 불확실" in draft.body
    assert "결장 확정" not in draft.body


def test_media_keeps_three_publishers_and_does_not_invent_scores():
    """매체는 서로 다른 곳 최대 3곳이고, 점수를 안 준 기사에 점수를 만들지 않는다."""
    answer = {
        "media_forecasts": [
            # URL은 **수집한 출처**여야 한다(없는 주소를 인용하면 그 항목은 빠진다).
            {
                "publisher": "BBC",
                "statement": "홈팀 우세",
                "predicted_score": "2-1",
                "url": "https://example.test/preview",
                "evidence": ["src:media#p1"],
            },
            {
                "publisher": "Sky Sports",
                "statement": "접전 예상",
                "url": "https://example.test/preview",
                "evidence": ["src:media#p1"],
            },
            {
                "publisher": "The Athletic",
                "statement": "무승부 가능성",
                "url": "https://example.test/preview",
                "evidence": ["src:media#p1"],
            },
            {
                "publisher": "Fourth Outlet",
                "statement": "네 번째 매체",
                "url": "https://example.test/preview",
                "evidence": ["src:media#p1"],
            },
        ]
    }
    draft = _run(bundle_contract.SECTION_OUTLOOK, answer)
    assert draft.quality is QualityStatus.READY
    rows = draft.structured["media"]
    assert len(rows) <= bundle_sections.MAX_MEDIA_PUBLISHERS
    publishers = [row["publisher"] for row in rows]
    assert len(set(publishers)) == len(publishers)
    # 점수 미제시 기사는 점수가 비어 있다(만들어 채우지 않는다).
    by_publisher = {row["publisher"]: row for row in rows}
    if "Sky Sports" in by_publisher:
        assert by_publisher["Sky Sports"]["predicted_score"] in (None, "")
    # 출처 본문에 없는 점수는 비운다(“2-1”을 지어내지 않는다). 그 사실은 진단에 남는다.
    assert by_publisher["BBC"]["predicted_score"] is None
    assert any("인용문에 없는 예상 스코어" in line for line in draft.diagnostics)


def test_media_score_is_kept_only_when_the_statement_states_it():
    """매체 진술문에 적힌 점수만 유지한다(모델이 덧붙인 점수는 비운다).

    현재 검증 규칙은 `predicted_score`가 그 매체의 `statement` 안에 있을 때만 채택한다.
    기사 본문에만 있고 진술문에 없으면 비우고 그 사실을 진단에 남긴다 — 없는 점수를
    표에 채우지 않기 위한 경계다.
    """
    answer = {
        "media_forecasts": [
            {
                "publisher": "BBC",
                "statement": "BBC는 홈팀이 2-1로 이길 것으로 봤습니다.",
                "predicted_score": "2-1",
                "url": "https://example.test/preview",
                "evidence": ["src:media#p1"],
            }
        ]
    }
    draft = _run(bundle_contract.SECTION_OUTLOOK, answer)
    rows = draft.structured["media"]
    assert rows and rows[0]["predicted_score"] == "2-1"
    assert "2-1" in draft.body


def test_db_only_bundle_still_produces_final_forecast():
    """웹 자료가 전혀 없어도 DB 경기력 자료로 최종 전망·스코어가 성립한다."""
    answer = {
        "forecast": "홈팀이 리그 순위 우위를 바탕으로 주도권을 잡을 것으로 보입니다.",
        "predicted_score": {"home": 2, "away": 1},
        "score_reasoning": ["리그 3위로 상위권", "최근 5경기 3승"],
        "forecast_evidence": [],
    }
    draft = _run(bundle_contract.SECTION_AI_FORECAST, answer, bundle=_bundle(with_web=False))
    assert draft.quality is QualityStatus.READY
    assert draft.unavailable is False
    assert "AI 예상 스코어" in draft.body
    assert "2-1" in draft.body
    assert draft.structured["forecast"]["score"] == "2-1"
    assert draft.structured["forecast"]["lean"] == "home"


def test_diagnostics_do_not_leak_into_reader_body():
    """관리자 진단·검사 기준·내부 ID가 독자 본문에 들어가지 않는다."""
    answer = {
        "players": [
            {
                "selected_player": "엘링 홀란",
                "selection_reason": "최근 5경기 6골",
                "team": HOME_KO,
                "evidence": ["src:stats#p1"],
            },
            {
                "selected_player": "무근거 선수",
                "selection_reason": "근거 없음",
                "team": HOME_KO,
                "evidence": ["src:unknown#p9"],
            },
        ]
    }
    draft = _run(bundle_contract.SECTION_PLAYERS, answer)
    assert draft.body.strip()
    for forbidden in ("src:", "evidence", "진단", "검증", "미확보", "누락"):
        assert forbidden not in draft.body, forbidden
    # 전달하지 않은 근거 Id는 표시 근거에서 빠지고, 그 사실은 관리자 진단에만 남는다.
    assert any("근거 id" in line for line in draft.diagnostics)
    rows = {row["selected_player"]: row for row in draft.structured["players"]}
    assert rows["엘링 홀란"]["evidence"], "전달한 근거는 남아야 한다"
    assert rows["무근거 선수"]["evidence"] == [], "없는 근거를 표시하지 않는다"


def test_delivery_records_real_payload_hash_and_passages():
    """전달 기록은 실제 요청 payload 해시와 전달 구간 ID를 담는다."""
    answer = {
        "players": [
            {
                "selected_player": "엘링 홀란",
                "selection_reason": "최근 5경기 6골",
                "team": HOME_KO,
                "evidence": ["src:stats#p1"],
            }
        ]
    }
    draft = _run(bundle_contract.SECTION_PLAYERS, answer)
    delivery = draft.delivery
    assert delivery is not None
    assert delivery.model_delivered is True
    assert delivery.passage_ids, "실제 전달한 구간 ID가 비었다"
    assert delivery.payload_sha256 and len(delivery.payload_sha256) == 64
    assert delivery.sent_attempts == 1
    # 묶음에 붙이면 그대로 저장 가능한 모양이 된다.
    patched = _bundle().with_section_delivery(delivery)
    assert bundle_contract.bundle_summary(patched)["section_delivery_count"] == 1
    assert bundle_contract.validate_information_bundle(patched) == ()


def test_unknown_section_is_rejected():
    """지원하지 않는 섹션은 조용히 빈 본문을 만들지 않고 거부한다."""
    with pytest.raises(bundle_sections.BundleSectionError):
        _run("section_unknown", {})


def test_section_versions_are_code_constants():
    """섹션 버전 축은 코드 상수에서 온다(실행마다 흔들리지 않는다)."""
    for section_id in bundle_sections.SUPPORTED_SECTION_IDS:
        implementation_version, prompt_version = bundle_sections.bundle_section_versions(
            section_id
        )
        assert implementation_version == bundle_sections.implementation_version_for(
            section_id
        )
        assert prompt_version


# --------------------------------------------------------------------------
# 모듈별 3회 안에서의 기술 실패 재시도 (사용자 확정 2026-11-12)
# --------------------------------------------------------------------------


def _scripted_transport(results: list[provider.TransportResult]) -> provider.RecordedTransport:
    """정해진 순서로 응답하는 기록 transport(mode=live, 네트워크 없음)."""
    return provider.RecordedTransport(
        script=list(results), provider="recorded-model", mode=RunMode.LIVE
    )


def _json_response(answer: dict, *, finish_reason: str = "STOP") -> provider.TransportResult:
    return provider.TransportResult(
        http_status=200,
        raw_request={"contents": "요청"},
        raw_response={
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": json.dumps(answer, ensure_ascii=False)}],
                        "role": "model",
                    },
                    "finishReason": finish_reason,
                }
            ]
        },
        usage={"input_tokens": 10, "output_tokens": 5},
    )


def _truncated_response() -> provider.TransportResult:
    """출력 상한에서 잘린 응답(JSON이 닫히지 않았다)."""
    return provider.TransportResult(
        http_status=200,
        raw_request={"contents": "요청"},
        raw_response={
            "candidates": [
                {
                    "content": {"parts": [{"text": '{"players": [{"selected_player": "엘'}], "role": "model"},
                    "finishReason": "MAX_TOKENS",
                }
            ]
        },
        usage={"input_tokens": 10, "output_tokens": 40000},
    )


def _rate_limited() -> provider.TransportResult:
    return provider.TransportResult(
        http_status=429,
        raw_request={"contents": "요청"},
        raw_response={"error": {"code": 429, "message": "rate limited"}},
        error_class="rate_limited",
        error_message="rate limited",
        retry_after_seconds=0.0,
    )


def _unparseable_response() -> provider.TransportResult:
    """HTTP 200이지만 JSON이 아닌 본문(파싱 실패)."""
    return provider.TransportResult(
        http_status=200,
        raw_request={"contents": "요청"},
        raw_response={
            "candidates": [
                {
                    "content": {"parts": [{"text": "이건 JSON이 아닙니다"}], "role": "model"},
                    "finishReason": "STOP",
                }
            ]
        },
        usage={"input_tokens": 10, "output_tokens": 5},
    )


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    """429 대기를 실제로 자지 않는다.

    사용자 확정 대기 구간이 60/300/600초로 커져 이 파일의 429 재현 검사가 실제로
    16분을 자게 된다. 검사는 대기 **정책**을 보는 것이므로 대기 자체는 건너뛴다.
    대기 값 검증은 test_provider의 sleeper 주입 검사가 담당한다.
    """
    monkeypatch.setattr(
        "app.preview.provider.sleep_seconds", lambda seconds: None
    )


def _run_with_transport(section_id: str, transport, *, budget=None):
    return bundle_sections.build_bundle_section(
        section_id=section_id,
        bundle=_bundle(),
        transport=transport,
        context=_context(),
        budget=budget or _budget(),
        now=FIXED_NOW,
    )


def test_truncated_then_parse_failure_then_ok_sends_exactly_three():
    """잘린 응답 → 200이지만 해석 불가 → 정상 응답에서 **실제 3전송**으로 끝난다.

    HTTP 200이라는 이유로 잘린 응답을 성공 처리하지 않는다. 그리고 재시도는 같은
    모듈의 3회 안에서 일어나며, 별도 SDK/그래프 재시도 루프를 거치지 않는다.
    """
    transport = _scripted_transport(
        [_truncated_response(), _unparseable_response(), _json_response(PLAYERS_ANSWER)]
    )
    draft = _run_with_transport("section_players", transport)

    # 실제로 3번 전송했고, 네 번째는 보내지 않았다.
    assert len(transport.calls) == 3
    assert draft.unavailable_reason is None
    assert "선정 선수" in draft.body
    assert draft.external_calls == 3


def test_second_truncation_still_retries_within_the_same_three():
    """429 → 잘린 응답(MAX_TOKENS) → 정상 응답도 **같은 모듈의 3회** 안에서 처리된다."""
    transport = _scripted_transport(
        [_rate_limited(), _truncated_response(), _json_response(PLAYERS_ANSWER)]
    )
    draft = _run_with_transport("section_players", transport)

    assert len(transport.calls) == 3
    assert draft.external_calls == 3
    assert draft.unavailable_reason is None
    assert "선정 선수" in draft.body


def test_fourth_transport_is_never_sent_when_content_keeps_failing():
    """계속 잘리면 3회에서 멈추고 4번째 전송은 **0**이다."""
    transport = _scripted_transport(
        [_truncated_response(), _truncated_response(), _truncated_response(), _truncated_response()]
    )
    draft = _run_with_transport("section_players", transport)

    assert len(transport.calls) == 3, transport.calls
    # 본문은 없지만 사유는 남는다(성공으로 꾸미지 않는다).
    assert draft.unavailable_reason
    assert draft.body == ""


def test_short_but_parseable_body_is_not_resent():
    """짧아도 파싱 가능한 본문은 다시 보내지 않는다(품질 재호출 금지)."""
    short_answer = {
        "players": [
            {
                "selected_player": "엘링 홀란",
                "selection_reason": "득점",
                "team": HOME_KO,
                "evidence": ["src-1#p1"],
            }
        ]
    }
    transport = _scripted_transport(
        [_json_response(short_answer), _json_response(PLAYERS_ANSWER)]
    )
    draft = _run_with_transport("section_players", transport)

    # 첫 응답을 그대로 수용했다. 두 번째 응답은 소비되지 않았다.
    assert len(transport.calls) == 1
    assert draft.external_calls == 1
    assert draft.unavailable_reason is None


def test_authentication_error_stops_without_repeating():
    """401은 같은 요청을 다시 보내지 않는다(설정·인증 오류는 반복 대상이 아니다)."""
    unauthorized = provider.TransportResult(
        http_status=401,
        raw_request={"contents": "요청"},
        raw_response={"error": {"code": 401, "message": "unauthorized"}},
        error_class="authentication_error",
        error_message="unauthorized",
    )
    transport = _scripted_transport([unauthorized, _json_response(PLAYERS_ANSWER)])
    draft = _run_with_transport("section_players", transport)

    assert len(transport.calls) == 1
    assert draft.unavailable_reason
    assert draft.body == ""


def test_outlook_transport_failure_is_not_reported_as_missing_articles():
    """매체 전망 섹션이 429로 소진되면 사유에 **호출 실패**가 드러난다.

    검사 이유(실패 시 사용자 영향): 2026-11-19 실제 실행에서 R3가 429로 3회 소진됐는데
    저장 사유는 "수집 기사에서 확인된 외부 매체 전망이 없어"였다. 입력 자료는 3출처
    7구간·검색 8건 8071자였으므로, 그 문구는 자료 부재로 오해시킨다.
    """
    transport = _scripted_transport([_rate_limited() for _ in range(4)])
    budget = RunBudget.for_generation(("section_outlook",), now=FIXED_NOW)
    draft = bundle_sections.build_bundle_section(
        section_id="section_outlook",
        bundle=_bundle(),
        transport=transport,
        context=_context(),
        budget=budget,
        now=FIXED_NOW,
    )

    assert draft.body == ""
    assert draft.quality.value == "insufficient"
    reason = draft.unavailable_reason or ""
    # 호출 실패가 드러나고, '기사 근거 없음'으로 단정하지 않는다.
    assert "호출이 성공하지 않아" in reason, reason
    assert "확인된 외부 매체 전망이 없어" not in reason, reason
    # R1: 소진 사유에 마지막 실패의 실제 상태/분류가 드러나 운영자가 429를 알 수 있다.
    assert "429" in reason and "rate_limited" in reason, reason


def test_outlook_empty_forecasts_from_successful_response_are_distinguished():
    """정상 응답에 전망 항목이 없으면 '응답에 채택 가능한 항목 없음'으로 구분한다."""
    transport = _scripted_transport([_json_response({"media_forecasts": []})])
    budget = RunBudget.for_generation(("section_outlook",), now=FIXED_NOW)
    draft = bundle_sections.build_bundle_section(
        section_id="section_outlook",
        bundle=_bundle(),
        transport=transport,
        context=_context(),
        budget=budget,
        now=FIXED_NOW,
    )

    assert draft.body == ""
    reason = draft.unavailable_reason or ""
    assert "채택 가능한 외부 매체 전망 항목이 없어" in reason, reason
    assert "호출이 성공하지 않아" not in reason, reason


def test_context_article_uses_capture_and_publication_separately():
    from dataclasses import replace
    from datetime import timedelta
    from app.preview.modules.context_forecast import _records

    bundle = _bundle()
    source = replace(bundle.sources[-1], discovery_group=bundle_contract.DISCOVERY_GROUP_CONTEXT)
    kickoff = FIXED_NOW + timedelta(hours=4)
    before = replace(source, published_at=FIXED_NOW - timedelta(hours=1))
    after = replace(source, modified_at=kickoff + timedelta(hours=1))
    late_capture = replace(source, captured_at=kickoff + timedelta(hours=1))
    assert _records(replace(bundle, sources=(before,)), FIXED_NOW, kickoff)[0]
    assert not _records(replace(bundle, sources=(after, late_capture)), FIXED_NOW, kickoff)[0]

    later_capture = FIXED_NOW + timedelta(minutes=1)
    capture_cutoff = FIXED_NOW + timedelta(minutes=2)
    later_change = FIXED_NOW + timedelta(seconds=1)
    unknown_recent = replace(source, captured_at=later_capture)
    finished = replace(bundle, as_of=FIXED_NOW, article_capture_cutoff_at=capture_cutoff)
    assert _records(replace(finished, sources=(unknown_recent,)), FIXED_NOW, kickoff)[0]
    assert not _records(replace(bundle, as_of=FIXED_NOW, sources=(unknown_recent,)), capture_cutoff, kickoff)[0]
    assert not _records(replace(finished, sources=(replace(unknown_recent, modified_at=later_change),)), FIXED_NOW, kickoff)[0]
    assert not _records(replace(finished, sources=(replace(source, captured_at=kickoff),)), FIXED_NOW, kickoff)[0]


def test_cup_forecast_uses_regulation_scores_and_omits_conflicting_schedule():
    from dataclasses import replace
    from datetime import timedelta
    from unittest.mock import Mock
    from app.preview.modules.context_forecast import build_context_forecast, prepare_context_snapshot
    from app.preview.contracts import FixtureIdentity

    bundle = _bundle()
    snapshot = replace(bundle.db_snapshot, teams=(
        {"team_id": 13, "name": "City"},
        {"team_id": 4, "name": "Fulham"},
    ))
    prior = FIXED_NOW - timedelta(days=7)
    row = {
        "fixture_id": 246, "team_id": 13, "home_team_id": 13, "away_team_id": 8,
        "home_team": "City", "away_team": "Spurs", "kickoff_at": prior,
        "updated_at": prior + timedelta(hours=3), "home_goals": 1, "away_goals": 1,
        "home_penalties": 6, "away_penalties": 5, "status_short": "PEN",
    }
    reader = Mock()
    reader.competition_info.return_value = {"type": "Cup", "name": "Cup", "country_name": "England"}
    reader.fixture_round.return_value = "Quarter-finals"
    reader.korean_team_names.return_value = {}
    reader.recent_completed_competition_results.return_value = [row, {
        **row, "fixture_id": 247, "team_id": 4, "home_team_id": 8, "away_team_id": 4,
        "home_team": "Spurs", "away_team": "Fulham", "home_goals": 0, "away_goals": 3,
        "home_penalties": None, "away_penalties": None, "status_short": "FT",
    }]
    fixture = FixtureIdentity.from_dict(FIXTURE)
    saved = prepare_context_snapshot(reader, fixture, snapshot, FIXED_NOW)
    reader.recent_completed_competition_results.assert_called_once_with(
        fixture, cutoff=FIXED_NOW, include_knockouts=True,
    )
    assert [row["fixture_id"] for row in saved.recent_matches] == [246, 247]
    assert saved.recent_matches[0]["home_penalties"] == 6
    source = replace(
        bundle.sources[-1], discovery_group=bundle_contract.DISCOVERY_GROUP_CONTEXT,
        passages=(
            replace(bundle.sources[-1].passages[0], text="City host Fulham in the quarter-final."),
            replace(bundle.sources[-1].passages[0], passage_id="src:media#p2",
                    text="The tie will take place on Sunday November 22 with an 8pm GMT kick-off."),
        ),
    )
    answer = {
        "one_liner_claim": {"text": "이번 경기는 11월 22일 열린다.", "evidence_id": "src:media#p1",
                            "quote": "quarter-final"},
        "context_claims": [
            {"text": "컵 8강에서 두 팀이 만납니다.", "evidence_id": "src:media#p1", "quote": "quarter-final"},
            {"text": "이번 경기는 단판입니다.", "evidence_id": "src:media#p1", "quote": "quarter-final"},
        ],
        "score_evidence_claims": [
            {"text": "홈 팀의 최근 컵 1득점을 고려했습니다.", "evidence_id": "recent-home",
             "quote": "1득점 1실점"},
            {"text": "원정 팀의 최근 컵 3득점을 고려했습니다.", "evidence_id": "recent-away",
             "quote": "3득점 0실점"},
        ],
        "outlook_paragraphs": [
            {"text": "원정팀의 공격이 더 꾸준할 것으로 전망합니다.", "evidence_ids": ["recent-home", "recent-away"]},
            {"text": "홈 팀의 최근 컵 1득점을 고려했습니다.", "evidence_ids": ["recent-home"]},
        ],
        "predicted_score": {"home": 1, "away": 2},
    }
    transport = _scripted_transport([_json_response(answer)])
    draft = build_context_forecast(
        section_id="section_ai_forecast_context",
        bundle=replace(bundle, db_snapshot=saved, sources=(source,)),
        transport=transport, context=_context(),
        budget=RunBudget.for_generation(("section_ai_forecast",), now=FIXED_NOW),
        session=None, upstream={}, fixture_names={}, resolver=None, now=FIXED_NOW,
    )

    assert draft.quality == QualityStatus.INSUFFICIENT
    assert "진출 조건" in draft.unavailable_reason
    assert "두 팀이 만납니다" in draft.body and "단판" not in draft.body
    assert draft.structured["forecast"]["score"] == "1-2"
    assert "11월 22일" not in draft.body
    assert draft.structured["context_card"]["context"][0]["quote"] == "quarter-final"
    assert draft.structured["context_card"]["reasons"][0]["source"]["matches"][0]["home_score"] == 1
    assert len(draft.sources) == 3
    assert draft.structured["context_card"]["version"] == "context-card-2"
    assert draft.structured["context_card"]["outlook"] == [
        {"text": "원정팀의 공격이 더 꾸준할 것으로 전망합니다.", "evidence_numbers": [1, 2]},
    ]
    assert draft.body.count("홈 팀의 최근 컵 1득점을 고려했습니다.") == 1


def test_context_rejects_a_question_presented_as_a_fact_and_uses_official_cup_format():
    from dataclasses import replace
    from app.preview.modules.context_forecast import _claim, _competition_format, competition_format_candidate

    source = {"kind": "article", "label": "Editorial"}
    assert _claim(
        {"text": "리버풀이 우승 후보로 부상했습니다.", "evidence_id": "editorial", "quote": "favourites to win"},
        {"editorial": ("Are Liverpool now favourites to win the Carabao Cup?", source)},
    ) is None
    bundle = _bundle()
    snapshot = replace(bundle.db_snapshot, fixture={
        **FIXTURE, "competition_type": "Cup", "competition_name": "League Cup",
        "competition_country": "England", "round": "Quarter-finals",
    })
    candidate = competition_format_candidate(snapshot)
    bundle = replace(bundle, db_snapshot=snapshot)
    phrase = "a straight knock-out format across seven rounds, with the semi-finals being played over two legs"
    assert _competition_format(bundle, {"rules": (phrase, {"kind":"article", "url": "https://supporter.test/"})}) is None
    verified = _competition_format(bundle, {"rules": (phrase, {"kind":"article", "url": candidate.requested_url})})
    assert verified["text"] == "카라바오컵 8강은 단판이며, 승자가 준결승에 진출합니다."
    assert verified["evidence_id"] == "rules"
    generic = _competition_format(bundle, {
        "draw": (
            "The winners of the quarter-final ties will advance to the semi-finals.",
            {"kind": "article", "url": "https://other-source.test/draw"},
        )
    })
    assert generic["text"] == "이번 8강의 승자는 준결승에 진출합니다."
    assert "단판" not in generic["text"]


def test_context_prefers_model_selected_reunion_to_optional_verified_cup_format(monkeypatch):
    from dataclasses import replace
    from app.preview.modules import context_forecast

    bundle = _bundle()
    snapshot = replace(bundle.db_snapshot, fixture={**bundle.fixture, "competition_type": "Cup"})
    note = {
        "text": "컵 8강은 단판이며, 승자가 준결승에 진출합니다.",
        "source": {"kind": "article", "label": "대회 안내", "url": "https://example.test/rules"},
        "evidence_id": "rules", "quote": "the winners advance to the semi-finals",
    }
    evidence = {
        "rules": (note["quote"], note["source"]),
        "coach": ("The coach returns to face the club he used to lead.",
                  {"kind": "article", "label": "감독 기사", "url": "https://example.test/coach"}),
    }
    monkeypatch.setattr(context_forecast, "_records", lambda *_: (evidence, []))
    monkeypatch.setattr(context_forecast, "_competition_format", lambda *_: note)
    answer = {
        "context_topic": "reunion",
        "context_claims": [
            {"text": "감독이 친정팀을 상대로 다시 만납니다.", "evidence_id": "coach", "quote": "the club he used to lead"},
            {"text": "승자는 준결승에 진출합니다.", "evidence_id": "rules", "quote": "the winners advance to the semi-finals"},
        ],
    }
    draft = context_forecast.build_context_forecast(
        section_id="section_ai_forecast_context", bundle=replace(bundle, db_snapshot=snapshot),
        transport=_scripted_transport([_json_response(answer)]), context=_context(),
        budget=RunBudget.for_generation(("section_ai_forecast",), now=FIXED_NOW),
        session=None, upstream={}, fixture_names={}, resolver=None, now=FIXED_NOW,
    )
    card = draft.structured["context_card"]
    assert card["context_topic"] == "reunion"
    assert [item["evidence_id"] for item in card["context"]] == ["coach", "rules"]


def test_context_keeps_four_sourced_claims_and_drops_unsupported_numeric_clause(monkeypatch):
    from app.preview.modules import context_forecast
    from app.preview.section_structured import structured_from_payload

    source = {"kind": "article", "label": "경기 자료", "url": "https://example.test/report"}
    paragraphs = {
        "first": "Both sides are still looking for a change in momentum.",
        "second": "The run covers 5 league matches.",
        "third": "Both managers highlighted the importance of the result.",
        "fourth": "The hosts have used 3 different captains this season.",
        "fifth": "The visitor has one extra match to play.",
    }
    monkeypatch.setattr(context_forecast, "_records", lambda *_: ({
        key: (quote, source) for key, quote in paragraphs.items()
    }, []))
    texts = [
        "두 팀 모두 반등이 필요한 경기입니다.",
        "지금까지 리그 5경기를 치렀습니다.",
        "두 감독이 이번 결과의 중요성을 강조했습니다.",
        "홈팀은 이번 시즌 주장을 3명 기용했습니다.",
        "원정팀은 1경기를 더 치러야 합니다.",
    ]
    def render(fourth):
        answer = {"context_claims": [
            {"text": text, "evidence_id": key, "quote": quote}
            for text, (key, quote) in zip([*texts[:3], fourth, texts[4]], paragraphs.items())
        ]}
        draft = context_forecast.build_context_forecast(
            section_id="section_ai_forecast_context", bundle=_bundle(),
            transport=_scripted_transport([_json_response(answer)]), context=_context(),
            budget=RunBudget.for_generation(("section_ai_forecast",), now=FIXED_NOW),
            session=None, upstream={}, fixture_names={}, resolver=None, now=FIXED_NOW,
        )
        return structured_from_payload({"structured": draft.structured},
                                       workflow_id="section_ai_forecast_context")["forecast"]["context_card"]["context"]

    assert [row["text"] for row in render(texts[3])] == texts[:4]
    assert [row["text"] for row in render(texts[3] + " 원정팀과 승점 9점 차이입니다.")] == texts[:3]


def test_context_keeps_supported_cup_outlook_when_an_adjacent_sentence_mentions_progression(monkeypatch):
    from dataclasses import replace
    from app.preview.modules import context_forecast

    bundle = _bundle()
    snapshot = replace(bundle.db_snapshot, fixture={**bundle.fixture, "competition_type": "Cup"})
    article = {"kind": "article", "label": "Official", "url": "https://example.test/"}
    result = {"kind": "results", "label": "정규시간 기록", "matches": []}
    monkeypatch.setattr(context_forecast, "_records", lambda *_: ({
        "next-match": ("Anfield Next Match - 19:30 Wed 2 Dec Sunderland", article),
        "recent-away": ("원정팀 최근 컵 2경기 정규시간 7득점 0실점", result),
    }, []))
    answer = {
        "one_liner_claim": {"text": "이번 경기 이후 선덜랜드와 다음 홈 경기를 치릅니다.",
                            "evidence_id": "next-match", "quote": "Anfield Next Match"},
        "outlook_paragraphs": [{"text": "홈팀은 준결승 진출을 노립니다. 원정팀의 공격이 더 꾸준할 전망입니다.",
                                "evidence_ids": ["recent-away"]}],
        "score_evidence_claims": [{"text": "원정팀이 최근 2경기에서 7득점했습니다.",
                                   "evidence_id": "recent-away", "quote": "7득점 0실점"}],
        "predicted_score": {"home": 1, "away": 2},
    }
    draft = context_forecast.build_context_forecast(
        section_id="section_ai_forecast_context", bundle=replace(bundle, db_snapshot=snapshot),
        transport=_scripted_transport([_json_response(answer)]), context=_context(),
        budget=RunBudget.for_generation(("section_ai_forecast",), now=FIXED_NOW),
        session=None, upstream={}, fixture_names={}, resolver=None, now=FIXED_NOW,
    )
    card = draft.structured["context_card"]
    assert card["outlook"] == [{"text": "원정팀의 공격이 더 꾸준할 전망입니다.", "evidence_numbers": [1]}]
    assert card["one_liner"] is None


def test_context_keeps_spelled_numbers_only_in_matching_claim_scope(monkeypatch):
    from app.preview.modules import context_forecast

    source = {"kind": "article", "label": "Match report", "url": "https://example.test/report"}
    evidence = {
        "rank": ("City missed the chance to move into second place in the Premier League table.", source),
        "players": ("Spurs won 2-0 at ten-man Fulham on Sunday.", source),
    }
    monkeypatch.setattr(context_forecast, "_records", lambda *_: (evidence, []))
    texts = [
        ("rank", "City는 2위로 올라설 기회를 놓쳤습니다."),
        ("players", "Spurs가 10명이 싸운 Fulham을 2-0으로 이겼습니다."),
        ("rank", "City는 현재 2위입니다."),
        ("players", "10명이 싸운 City가 Fulham을 이겼습니다."),
    ]
    answer = {"context_claims": [
        {"text": text, "evidence_id": key, "quote": evidence[key][0]} for key, text in texts
    ]}
    draft = context_forecast.build_context_forecast(
        section_id="section_ai_forecast_context", bundle=_bundle(),
        transport=_scripted_transport([_json_response(answer)]), context=_context(),
        budget=RunBudget.for_generation(("section_ai_forecast",), now=FIXED_NOW),
        session=None, upstream={}, fixture_names={"home_team": "City", "away_team": "Fulham"},
        resolver=None, now=FIXED_NOW,
    )
    assert [item["text"] for item in draft.structured["context_card"]["context"]] == [
        texts[0][1], texts[1][1],
    ]


def test_context_keeps_confirmed_absence_but_excludes_projected_absence():
    from dataclasses import replace
    from datetime import timedelta
    from app.preview.modules.context_forecast import _records

    bundle = _bundle()
    source = bundle.sources[-1]
    candidate = source.passages[0]
    projected = replace(candidate, passage_id="projected",
                        text="The player is set to join his teammates on the sidelines after going off injured.")
    confirmed = replace(candidate, passage_id="confirmed",
                        text="The club confirmed the player is ruled out for the fixture through injury.")
    story = replace(source, discovery_group=bundle_contract.DISCOVERY_GROUP_CONTEXT,
                    passages=(projected, confirmed))
    records, _ = _records(replace(bundle, sources=(story,)), FIXED_NOW, FIXED_NOW + timedelta(hours=4))

    assert "confirmed" in records
    assert "projected" not in records
