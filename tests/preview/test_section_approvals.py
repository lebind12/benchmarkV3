"""MP-02 섹션 워크플로우 승인 수용 검사.

정책(`AGENTS.md` 경기 프리뷰 실행과 섹션 워크플로우 승인)에서 이 파일이 확인하는 것:

- 승인 단위는 프리뷰 섹션을 만드는 완결된 워크플로우이며, 내부 모듈·D0에는 별도
  승인을 요구하지 않는다.
- 승인 전 섹션은 승인된 것처럼 표시되지 않는다.
- 승인에는 워크플로우 버전, 구성 모듈/프롬프트/구현/계약 버전 집합, 확인한 실행·섹션
  결과 ID, 승인자·시각이 남는다.
- 근거 없는 승인은 만들어지지 않는다. 완료 보고·테스트 통과는 승인이 아니다.
- 모의 자료는 UI 시연이며 승인 근거가 아니다.

범위는 대표 사례만 본다. 승인 조합의 완전 탐색은 하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import text

from app.preview import approvals
from app.preview.contracts import ApprovalState
from app.preview.registry import section_workflow_ids

RUNS = "/api/v1/admin/preview/runs"
APPROVALS = "/api/v1/admin/preview/approvals"
REGISTRY = "/api/v1/admin/preview/registry"
LOGIN = "/api/v1/auth/login"


def _login_admin(client, make_user) -> dict:
    user = make_user(role="ADMIN")
    response = client.post(
        LOGIN, json={"email": user["email"], "password": user["password"]}
    )
    assert response.status_code == 200, response.text
    return user


def test_unapproved_sections_are_not_shown_as_approved(client, make_user):
    _login_admin(client, make_user)
    body = client.get(APPROVALS).json()

    assert body["approved"] == []
    # 구현되지 않은 섹션은 모두 미승인으로 남는다. 테스트 통과나 완료 보고로
    # 승인이 생기지 않는다는 사실을 이 초기 상태가 보여준다.
    assert set(body["unapproved"]) == set(section_workflow_ids())
    assert body["workflows"]["section_form"]["state"] == ApprovalState.NONE.value
    assert body["workflows"]["section_form"]["candidate_note"]
    assert "섹션 워크플로우" in body["scope_note"]


def test_approval_unit_is_a_section_not_an_inner_module(client, make_user):
    """D0 같은 자료 준비 단계에는 승인 단위가 없다."""
    _login_admin(client, make_user)
    body = client.get(APPROVALS).json()

    assert "D0" not in body["workflows"]
    # D0는 섹션 구성 모듈로만 등장한다.
    form_modules = body["sections"]["workflows"]
    form = next(w for w in form_modules if w["workflow_id"] == "section_form")
    assert "D0" in form["module_ids"]
    assert "R1" in form["module_ids"]
    assert "자료\n 준비" in body["scope_note"] or "자료 준비" in body["scope_note"]


def test_approval_is_refused_without_section_evidence(client, make_user):
    """섹션 결과 저장이 없으므로 승인 행을 만들지 않고 거부한다."""
    _login_admin(client, make_user)
    created = client.post(f"{RUNS}/mock-demo").json()

    response = client.post(
        "/api/v1/admin/preview/sections/section_form/approvals",
        json={
            "run_id": created["run_id"],
            "section_result_id": "00000000-0000-4000-8000-000000000000",
            "note": "확인했다고 가정한 요청",
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "구현되지 않았습니다" in detail or "섹션 결과" in detail

    # 승인 행이 생기지 않았다.
    assert client.get(APPROVALS).json()["approved"] == []


def test_unknown_section_is_404(client, make_user):
    _login_admin(client, make_user)
    created = client.post(f"{RUNS}/mock-demo").json()
    response = client.post(
        "/api/v1/admin/preview/sections/not_a_section/approvals",
        json={
            "run_id": created["run_id"],
            "section_result_id": "00000000-0000-4000-8000-000000000000",
        },
    )
    assert response.status_code == 404


def test_approval_requires_admin(client, make_user):
    _login_admin(client, make_user)
    created = client.post(f"{RUNS}/mock-demo").json()
    client.post("/api/v1/auth/logout")

    payload = {
        "run_id": created["run_id"],
        "section_result_id": "00000000-0000-4000-8000-000000000000",
    }
    assert (
        client.post(
            "/api/v1/admin/preview/sections/section_form/approvals", json=payload
        ).status_code
        == 401
    )
    assert client.get(APPROVALS).status_code == 401


def test_mock_run_detail_shows_sections_without_claiming_approval(client, make_user):
    _login_admin(client, make_user)
    created = client.post(f"{RUNS}/mock-demo").json()

    detail = client.get(f"{RUNS}/{created['run_id']}").json()
    assert "섹션" in detail["approval_note"]
    # MP-09까지 네 섹션 모두 구현이 등록됐다. 그래도 승인 상태는 비어 있어야 한다:
    # 구현 존재가 승인을 만들지 않는다.
    # 2026-11-11 확정 설계의 승인 단위 5개(선수·부상·매체·배당·AI 전망)와
    # 옛 경로 섹션들이 함께 등록돼 있다. 둘 다 implemented이며 승인 상태는 아직 NONE이다.
    implemented = set(detail["section_workflows"]["implemented"])
    assert {
        "section_players",
        "section_availability",
        "section_outlook",
        "section_odds",
        "section_ai_forecast",
    } <= implemented
    # 옛 경로는 지우지 않고 보존한다(과거 실행·승인 기록이 가리키는 이름이다).
    assert {"section_form", "section_synthesis"} <= implemented
    assert detail["section_workflows"]["unavailable"] == []
    states = {row["workflow_id"]: row["state"] for row in detail["section_approvals"]}
    assert states
    assert set(states.values()) == {ApprovalState.NONE.value}


def test_recording_a_workflow_version_changes_when_versions_change():
    """같은 구성은 같은 버전, 구성이 바뀌면 다른 버전이 된다.

    표시 문구 변경이 아니라 결과에 영향을 주는 축만 버전을 바꾼다는 계약을 확인한다.
    """
    from app.preview.contracts import ConstituentVersion
    from app.preview.registry import get_section_workflow

    workflow = get_section_workflow("section_form")
    base = (
        ConstituentVersion("D0", "", "impl-d0", "c1"),
        ConstituentVersion("R1", "r1-v1", "impl-r1", "c1"),
    )
    version_a, ordered_a = approvals.release_version(workflow, base)
    version_b, _ = approvals.release_version(workflow, tuple(reversed(base)))
    # 모듈 순서가 달라도 같은 버전이다.
    assert version_a == version_b
    assert [item.module_id for item in ordered_a] == ["D0", "R1"]

    changed = (
        ConstituentVersion("D0", "", "impl-d0", "c1"),
        ConstituentVersion("R1", "r1-v2", "impl-r1", "c1"),
    )
    version_c, _ = approvals.release_version(workflow, changed)
    assert version_c != version_a


def test_approval_status_reads_stored_rows_only(client, make_user, session_factory):
    """승인 현황 조회가 외부 호출 없이 저장 행만 읽는다."""
    _login_admin(client, make_user)
    client.get(APPROVALS)
    client.get(f"{REGISTRY}")

    with session_factory() as session:
        row_count = session.execute(
            text("SELECT count(*) FROM preview_dev.preview_section_approvals")
        ).scalar_one()
    assert row_count == 0


def test_context_forecast_has_separate_approval_and_preserves_production_versions():
    from app.preview import version_manifest

    assert {
        key: version_manifest.workflow_version_of(key)
        for key in ("section_players", "section_availability", "section_ai_forecast")
    } == {
        "section_players": "section_players@75313897ac9b749e",
        "section_availability": "section_availability@81c30e5bb989e7fe",
        "section_ai_forecast": "section_ai_forecast@c186f27356d4bb80",
    }
    context_id = "section_ai_forecast_context"
    assert context_id in section_workflow_ids()
    assert version_manifest.workflow_version_of(context_id).startswith(context_id + "@")
    assert {entry.module_id for entry in version_manifest.constituents_for_workflow(context_id)} >= {
        "D0", "S1", "discovery_context", "context_collection", "compose_body",
    }


def test_context_approval_keeps_legacy_active_and_automatic_workflow_selection(session_factory):
    import uuid
    from app.preview import pipeline, store, version_manifest
    from app.preview.contracts import Environment, ExecutionContext, ExecutionLimits, OperationKind, QualityStatus, RunMode

    legacy, candidate = "section_ai_forecast", "section_ai_forecast_context"
    with session_factory() as session:
        for key in (legacy, candidate):
            run_id = uuid.uuid4()
            store.store_run(session, ExecutionContext(
                run_id=run_id, operation_kind=OperationKind.SECTION, environment=Environment.DEV,
                mode=RunMode.LIVE, actor_id=1, config_version="context-test",
                limits=ExecutionLimits(model_requests=0, api_requests=0, attempts_per_call=1, deadline_seconds=10),
            ))
            section = store.save_section_result(
                session, run_id=run_id, workflow_id=key, workflow_version=version_manifest.workflow_version_of(key),
                title="테스트 전망", body="예상 스코어 2–1", version=1, mode=RunMode.LIVE,
                environment=Environment.DEV, quality=QualityStatus.READY, output_contract_version="test",
                contract_version="test", actor_id=1,
            )
            approved = approvals.approve_section_version(
                session, workflow_id=key, run_id=run_id, section_result_id=section.id, actor_id=1,
            )
            assert approved.workflow_version == version_manifest.workflow_version_of(key)
        assert all(approvals.section_approval_status(session, key).approved for key in (legacy, candidate))
        assert legacy in pipeline.bundle_workflows()
        assert candidate not in pipeline.bundle_workflows()


def test_collection_selects_only_the_explicit_current_approval_and_reverts_without_it(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.preview import bundle_pipeline, version_manifest
    from app.services import match_preview

    active_version = version_manifest.workflow_version_of("section_ai_forecast_context")
    enabled = SimpleNamespace(approved=False, current_version=active_version)
    monkeypatch.setattr(approvals, "section_approval_status", lambda *_: enabled)
    graph = Mock()
    monkeypatch.setattr(bundle_pipeline, "run_bundle_pipeline", graph)
    reader = Mock()
    reader.get_fixture.return_value = SimpleNamespace(
        fixture_id=3652, league_id=6, season=2026, home_team_id=4, away_team_id=5,
        kickoff_at=datetime(2026, 12, 17, 19, tzinfo=timezone.utc), label="Home vs Away",
        home_team_name="Home", away_team_name="Away", league_name="League",
    )
    def generation(version=None):
        match_preview.generate_match_preview(
            fixture_id=3652, actor_id=None, trigger="collection", session=Mock(),
            transport=Mock(), reader=reader, context_workflow_version=version,
        )
        return graph.call_args.kwargs

    assert "include_context" not in generation(active_version)
    enabled.approved = True
    assert generation(active_version)["context_approved"] is True
    assert "include_context" not in generation("old-version")
    assert "include_context" not in generation()


def test_public_get_reverts_when_the_context_selection_or_approval_changes(client, session_factory, monkeypatch):
    import uuid
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from app.api.v1 import home_preview
    from app.preview import store, version_manifest
    from app.preview.contracts import Environment, ExecutionContext, FixtureIdentity, OperationKind, QualityStatus, RunMode, RunStatus
    from app.preview.models import PreviewSectionApproval
    from app.preview.registry import CONTEXT_FORECAST_RELEASE_CONFIG, CONTEXT_FORECAST_WORKFLOW
    from app.preview.retry import BudgetLimits
    from app.services import home_preview_document

    fixture = FixtureIdentity(983702, 6, 2026, 17, 29, datetime(2026, 12, 17, tzinfo=timezone.utc))
    current = version_manifest.workflow_version_of(CONTEXT_FORECAST_WORKFLOW)
    policy = SimpleNamespace(home_context_workflow_version=current)
    monkeypatch.setattr(home_preview_document, "get_preview_settings", lambda: policy)
    monkeypatch.setattr(home_preview, "_fixture_display", lambda *_: {"external_id": fixture.fixture_id})
    with session_factory() as session:
        def create(workflow, config_version, created):
            run_id = uuid.uuid4()
            store.store_run(session, ExecutionContext(
                run_id=run_id, operation_kind=OperationKind.PREVIEW,
                environment=Environment.DEV, mode=RunMode.LIVE, actor_id=1,
                config_version=config_version, limits=BudgetLimits().execution_limits(),
            ), fixture=fixture, status=RunStatus.SUCCEEDED)
            row = store.save_section_result(
                session, run_id=run_id, workflow_id=workflow, workflow_version=version_manifest.workflow_version_of(workflow),
                title="계산 전망", body="예상 스코어 2–1", version=1, mode=RunMode.LIVE,
                environment=Environment.DEV, quality=QualityStatus.READY, output_contract_version="test",
                contract_version="test", actor_id=1, now=created,
            )
            return run_id, row.id

        cutoff = datetime(2026, 11, 27, tzinfo=timezone.utc)
        legacy_run, _ = create("section_ai_forecast", "mp11-bundle-pipeline-3", cutoff)
        candidate_run, candidate_section = create(
            CONTEXT_FORECAST_WORKFLOW, CONTEXT_FORECAST_RELEASE_CONFIG, cutoff + timedelta(days=1),
        )
        store.save_section_result(
            session, run_id=candidate_run, workflow_id="section_players", workflow_version="v1",
            title="주목 선수", body="더 최신인 다른 섹션", version=1, mode=RunMode.LIVE,
            environment=Environment.DEV, quality=QualityStatus.READY, output_contract_version="test",
            contract_version="test", actor_id=1, now=cutoff + timedelta(days=1),
        )
        candidate_approval = approvals.approve_section_version(
            session, workflow_id=CONTEXT_FORECAST_WORKFLOW, run_id=candidate_run,
            section_result_id=candidate_section, actor_id=1,
        )
        session.commit()
        assert candidate_approval.workflow_version == current

        def read():
            response = client.get(f"/api/v1/home/fixtures/{fixture.fixture_id}/document")
            assert response.status_code == 200, response.text
            return response.json()

        assert read()["run_id"] == str(candidate_run)
        policy.home_context_workflow_version = None
        assert read()["run_id"] == str(legacy_run)
        policy.home_context_workflow_version = current
        approval_row = session.get(PreviewSectionApproval, candidate_approval.approval_id)
        approval_row.workflow_version = "previous-context-version"
        session.commit()
        assert read()["run_id"] == str(legacy_run)
        assert all(row["workflow_id"] != CONTEXT_FORECAST_WORKFLOW for row in read()["sections"])
