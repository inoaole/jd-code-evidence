import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
STATE_MODULE = ROOT / "portfolio/static/portfolio/app_state.js"
NODE = shutil.which("node")

if NODE is None:
    pytest.skip("Node.js is optional; browser-state tests skipped", allow_module_level=True)


def run_state(function_name, *arguments):
    script = """
const state = require(process.argv[1]);
const functionName = process.argv[2];
const arguments = JSON.parse(process.argv[3]);
try {
  const result = state[functionName](...arguments);
  process.stdout.write(JSON.stringify({ ok: true, result }));
} catch (error) {
  process.stdout.write(JSON.stringify({ ok: false, message: String(error.message) }));
}
"""
    completed = subprocess.run(
        [NODE, "-e", script, str(STATE_MODULE), function_name, json.dumps(arguments)],
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def active_repository():
    return {
        "repository": "owner/repo",
        "commit_sha": "abc123def456",
        "default_branch": "main",
        "private": False,
        "indexed_files": 2,
        "indexed_chunks": 4,
    }


def source_url(path="src/app.py", start=1, end=3):
    return (
        "https://github.com/owner/repo/blob/abc123def456/"
        f"{path}#L{start}-L{end}"
    )


def chunk():
    return {
        "content": "def login():\n    return True",
        "relevance": 0.91,
        "metadata": {
            "repository": "owner/repo",
            "commit_sha": "abc123def456",
            "default_branch": "main",
            "source_type": "code",
            "source_path": "src/app.py",
            "language": "python",
            "chunk_index": 0,
            "start_line": 1,
            "end_line": 3,
            "source_url": source_url(),
        },
    }


def citation():
    return {
        "repository": "owner/repo",
        "source_path": "src/app.py",
        "source_url": source_url(),
        "relevance": 0.91,
    }


def index_stats():
    return {
        "discovered_files": 3,
        "selected_files": 2,
        "indexed_files": 2,
        "indexed_chunks": 4,
        "excluded_by_policy": 1,
        "excluded_by_limit": 0,
        "excluded_by_chunk_limit": 0,
        "unreadable_files": 0,
        "tree_truncated": False,
    }


def jd_analysis():
    return {
        "score": 75,
        "requirements": [
            {
                "requirement": "Django 서비스 개발",
                "priority": "required",
                "evidence_level": "strong",
                "evidence_summary": "로그인 구현이 있습니다.",
                "source_urls": [source_url()],
            }
        ],
        "strengths": ["Django 서비스 개발: 로그인 구현"],
        "gaps": [],
        "actions": ["테스트 추가", "성과 기록", "구조 문서화"],
        "interview_questions": ["설계 이유는?", "문제 해결은?", "대안은?"],
        "disclaimer": "저장소 코드 근거만 분석합니다.",
        "retrieved": [chunk()],
    }


def reply(kind="message"):
    value = {
        "ok": True,
        "kind": kind,
        "assistant_message": "안내 메시지",
        "actions": [],
        "active_repository": active_repository(),
        "index_stats": None,
        "languages": {},
        "answer": None,
        "citations": [],
        "retrieved": [],
        "jd_analysis": None,
    }
    if kind == "message":
        value["actions"] = [{"value": "start_jd", "label": "JD 적합도 분석"}]
    elif kind == "confirm_replace":
        value["actions"] = [
            {"value": "confirm_replace", "label": "교체하기"},
            {"value": "cancel", "label": "취소"},
        ]
    elif kind == "confirm_private":
        value["active_repository"] = None
        value["actions"] = [
            {"value": "confirm_private", "label": "계속하기"},
            {"value": "cancel", "label": "취소"},
        ]
    elif kind == "index_complete":
        value["index_stats"] = index_stats()
        value["languages"] = {"python": 2}
        value["actions"] = [{"value": "start_jd", "label": "JD 적합도 분석"}]
    elif kind == "code_answer":
        value["assistant_message"] = "login 함수에서 처리합니다."
        value["answer"] = "login 함수에서 처리합니다."
        value["citations"] = [citation()]
        value["retrieved"] = [chunk()]
        value["actions"] = [{"value": "start_jd", "label": "JD 적합도 분석"}]
    elif kind == "request_jd":
        value["assistant_message"] = "채용 공고를 붙여넣어 주세요."
    elif kind == "jd_result":
        value["jd_analysis"] = jd_analysis()
        value["retrieved"] = [chunk()]
        value["actions"] = [{"value": "start_jd", "label": "다른 JD 분석"}]
    return value


def test_normalize_history_keeps_latest_three_complete_clamped_pairs():
    history = [
        {"role": "assistant", "content": "orphan"},
        {"role": "user", "content": "old-user"},
        {"role": "assistant", "content": "old-assistant"},
        {"role": "user", "content": "second-user"},
        {"role": "assistant", "content": "second-assistant"},
        {"role": "user", "content": "third-user"},
        {"role": "assistant", "content": "third-assistant"},
        {"role": "user", "content": "u" * 9_000},
        {"role": "assistant", "content": "a" * 9_000},
        {"role": "user", "content": "trailing-orphan"},
    ]

    outcome = run_state("normalizeHistory", history)

    assert outcome["ok"] is True
    normalized = outcome["result"]
    assert [item["role"] for item in normalized] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert normalized[0]["content"] == "second-user"
    assert len(normalized[-2]["content"]) == 8_000
    assert len(normalized[-1]["content"]) == 8_000
    assert len(json.dumps(normalized, separators=(",", ":"))) <= 30_000


def test_validate_payload_accepts_health_and_session_shapes():
    health = {
        "ok": True,
        "services": {
            "github": "configured",
            "chroma": "indexed",
            "upstage": "configured",
        },
    }
    session = {
        **reply("message"),
        "conversation_state": "ready",
        "services": health["services"],
    }

    assert run_state("validatePayload", "/api/health", health) == {
        "ok": True,
        "result": health,
    }
    assert run_state("validatePayload", "/api/session", session) == {
        "ok": True,
        "result": session,
    }


@pytest.mark.parametrize(
    "kind",
    [
        "message",
        "confirm_replace",
        "confirm_private",
        "index_complete",
        "code_answer",
        "request_jd",
        "jd_result",
    ],
)
def test_validate_payload_accepts_every_message_kind(kind):
    payload = reply(kind)

    assert run_state("validatePayload", "/api/messages", payload) == {
        "ok": True,
        "result": payload,
    }


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["actions"].append({"value": "delete", "label": "삭제"}),
        lambda value: value["retrieved"][0]["metadata"].pop("start_line"),
        lambda value: value["retrieved"][0]["metadata"].update(
            {"source_url": "https://evil.example/owner/repo/blob/abc123/src/app.py#L1-L3"}
        ),
        lambda value: value["retrieved"][0]["metadata"].update(
            {"source_url": "https://github.com/owner/repo/blob/main/src/app.py#L1-L3"}
        ),
        lambda value: value["retrieved"][0]["metadata"].update(
            {"repository": "other/repo"}
        ),
    ],
)
def test_validate_payload_rejects_unknown_actions_and_unsafe_or_stale_chunks(mutate):
    payload = reply("code_answer")
    mutate(payload)

    assert run_state("validatePayload", "/api/messages", payload) == {
        "ok": False,
        "message": "서버 응답 형식을 확인하지 못했습니다.",
    }


def test_validate_payload_rejects_missing_line_metadata_even_with_safe_url():
    payload = reply("code_answer")
    payload["retrieved"][0]["metadata"].pop("end_line")

    assert run_state("validatePayload", "/api/messages", payload)["ok"] is False


def test_validate_payload_rejects_stale_index_statistics():
    payload = reply("index_complete")
    payload["index_stats"]["indexed_chunks"] = 3

    assert run_state("validatePayload", "/api/messages", payload)["ok"] is False


def test_validate_payload_rejects_start_jd_without_active_repository():
    payload = reply("message")
    payload["active_repository"] = None

    assert run_state("validatePayload", "/api/messages", payload)["ok"] is False

    payload["actions"] = []
    assert run_state("validatePayload", "/api/messages", payload) == {
        "ok": True,
        "result": payload,
    }


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["jd_analysis"].update({"score": 101}),
        lambda value: value["jd_analysis"].update({"actions": ["하나", "둘"]}),
        lambda value: value["jd_analysis"]["requirements"][0].update(
            {"evidence_level": "likely"}
        ),
        lambda value: value["jd_analysis"]["requirements"][0].update(
            {"source_urls": ["javascript:alert(1)"]}
        ),
        lambda value: value["jd_analysis"]["requirements"][0].update(
            {"priority": "urgent"}
        ),
    ],
)
def test_validate_payload_rejects_malformed_jd_output(mutate):
    payload = reply("jd_result")
    mutate(payload)

    assert run_state("validatePayload", "/api/messages", payload)["ok"] is False


def test_validate_payload_rejects_session_state_kind_mismatch_and_unknown_path():
    session = {
        **reply("confirm_replace"),
        "conversation_state": "ready",
        "services": {
            "github": "configured",
            "chroma": "indexed",
            "upstage": "configured",
        },
    }

    assert run_state("validatePayload", "/api/session", session)["ok"] is False
    assert run_state("validatePayload", "/api/chat", reply("message"))["ok"] is False


def test_message_operations_wait_for_bootstrap_then_are_mutually_exclusive():
    initial = run_state("createOperationState")["result"]

    assert initial == {"active": None, "nextId": 0, "bootstrapComplete": False}
    assert run_state("beginOperation", initial, "message")["result"]["token"] is None

    ready = run_state("completeBootstrap", initial)["result"]
    assert ready == {"active": None, "nextId": 0, "bootstrapComplete": True}
    started = run_state("beginOperation", ready, "message")["result"]

    assert started["token"]["kind"] == "message"
    blocked = run_state("beginOperation", started["state"], "message")
    assert blocked["result"]["token"] is None
    assert run_state(
        "operationIsCurrent", started["state"], started["token"]
    )["result"] is True

    finished = run_state("finishOperation", started["state"], started["token"])["result"]
    assert finished["active"] is None
    assert run_state("operationIsCurrent", finished, started["token"])["result"] is False
    assert run_state("beginOperation", finished, "message")["result"]["token"] is not None
    assert run_state("beginOperation", finished, "lookup") == {
        "ok": False,
        "message": "Unknown browser operation",
    }


def test_stored_history_is_kept_only_for_the_same_repository_and_commit():
    history = [
        {"role": "user", "content": "로그인은 어디 있어?"},
        {"role": "assistant", "content": "accounts/views.py에 있습니다."},
    ]
    stored = run_state("createStoredHistory", active_repository(), history)["result"]

    assert stored == {
        "active_repository": {
            "repository": "owner/repo",
            "commit_sha": "abc123def456",
        },
        "history": history,
    }
    assert run_state(
        "reconcileStoredHistory", stored, active_repository()
    )["result"] == stored

    changed = active_repository()
    changed["commit_sha"] = "different-commit"
    assert run_state("reconcileStoredHistory", stored, changed)["result"] == {
        "active_repository": {
            "repository": "owner/repo",
            "commit_sha": "different-commit",
        },
        "history": [],
    }


@pytest.mark.parametrize(
    ("stored_active", "session_active"),
    [
        (active_repository(), None),
        (None, active_repository()),
    ],
)
def test_stored_history_clears_on_active_and_none_identity_transitions(
    stored_active, session_active
):
    history = [
        {"role": "user", "content": "질문"},
        {"role": "assistant", "content": "답변"},
    ]
    stored = run_state("createStoredHistory", stored_active, history)["result"]

    reconciled = run_state("reconcileStoredHistory", stored, session_active)["result"]

    assert reconciled["history"] == []
    assert reconciled["active_repository"] == (
        None
        if session_active is None
        else {
            "repository": session_active["repository"],
            "commit_sha": session_active["commit_sha"],
        }
    )


def test_mobile_navigation_starts_on_chat_and_allows_only_chat_or_evidence():
    initial = run_state("createMobileNavigationState")
    assert initial == {
        "ok": True,
        "result": {"activePanel": "chat", "evidenceCount": 0},
    }

    evidence = run_state("activateMobilePanel", initial["result"], "evidence")
    assert evidence["result"]["activePanel"] == "evidence"
    invalid = run_state("activateMobilePanel", evidence["result"], "sources")
    assert invalid["result"]["activePanel"] == "evidence"


def test_mobile_evidence_badge_clamps_to_non_negative_integer():
    state = {"activePanel": "evidence", "evidenceCount": 2}

    assert run_state("updateEvidenceCount", state, 4)["result"]["evidenceCount"] == 4
    assert run_state("updateEvidenceCount", state, -1)["result"]["evidenceCount"] == 0
    assert run_state("updateEvidenceCount", state, 3.5)["result"]["evidenceCount"] == 0
