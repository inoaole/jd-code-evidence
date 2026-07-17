import re
from pathlib import Path

from django.urls import reverse


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "portfolio/templates/portfolio/index.html"
CSS = ROOT / "portfolio/static/portfolio/app.css"
APP = ROOT / "portfolio/static/portfolio/app.js"
STATE = ROOT / "portfolio/static/portfolio/app_state.js"


def test_workspace_contains_chat_and_evidence_without_repository_form(client):
    html = client.get(reverse("portfolio:index")).content.decode()

    assert 'data-testid="portfolio-workspace"' in html
    assert 'data-testid="conversation-panel"' in html
    assert 'data-testid="evidence-panel"' in html
    assert 'id="message-form"' in html
    assert 'id="message-input"' in html
    assert 'id="active-repository"' in html
    assert 'id="csrf-form"' in html
    assert 'data-testid="sources-panel"' not in html
    assert 'id="github-username"' not in html
    assert "Sync repositories" not in html
    assert "Analyze JD" not in html


def test_static_assets_are_versioned_so_cached_javascript_cannot_lock_composer(client):
    html = client.get(reverse("portfolio:index")).content.decode()

    for asset in ["app.css", "app_state.js", "app.js"]:
        assert re.search(rf"/static/portfolio/{re.escape(asset)}\?v=[a-z0-9.-]+", html)


def test_mobile_shell_has_only_chat_and_evidence_tabs_and_ios_contract():
    html = TEMPLATE.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")

    assert "viewport-fit=cover" in html
    assert 'name="theme-color"' in html
    assert 'name="apple-mobile-web-app-capable"' in html
    for panel in ["chat", "evidence"]:
        assert f'data-panel="{panel}"' in html
        assert f'data-mobile-panel="{panel}"' in html
    assert 'data-mobile-panel="sources"' not in html
    assert 'data-mobile-panel-active="chat"' in html
    assert 'class="conversation panel"' in html
    assert 'class="evidence panel mobile-inactive"' in html
    assert 'id="mobile-evidence-count"' in html
    assert 'aria-label="모바일 화면"' in html
    assert "100dvh" in css
    assert "safe-area-inset-top" in css
    assert "safe-area-inset-bottom" in css


def test_template_uses_one_accessible_twenty_thousand_character_composer():
    html = TEMPLATE.read_text(encoding="utf-8")

    assert '<form id="message-form" class="composer">' in html
    assert '<label class="sr-only" for="message-input">' in html
    assert 'textarea id="message-input"' in html
    assert 'maxlength="20000"' in html
    assert 'placeholder="GitHub 저장소 URL 또는 코드 질문을 입력하세요"' in html
    composer = html.split('<form id="message-form" class="composer">', maxsplit=1)[1]
    composer = composer.split("</form>", maxsplit=1)[0]
    assert re.search(r'<textarea id="message-input"[\s\S]*?disabled', composer)
    assert re.search(r'<button type="submit" disabled>Send</button>', composer)
    assert 'aria-live="polite"' in html
    assert 'id="chat-form"' not in html
    assert 'id="jd-panel"' not in html


def test_css_uses_two_column_cloud_claude_layout_at_desktop_breakpoint():
    css = CSS.read_text(encoding="utf-8")

    assert "--bg: #000" in css
    assert "--card: #1c1c1e" in css
    assert "--accent: #0066cc" in css
    assert "@media (min-width: 1280px)" in css
    desktop = css.split("@media (min-width: 1280px)", maxsplit=1)[1]
    assert "grid-template-columns: minmax(520px, 1fr) 340px" in desktop
    assert 'grid-template-areas:\n      "header header"\n      "chat evidence"' in desktop
    assert "285px minmax" not in css


def test_phone_css_has_safe_fixed_tabs_touch_targets_and_active_panel_only():
    css = CSS.read_text(encoding="utf-8")

    assert re.search(r"\.mobile-tabs\s*\{[^}]*display:\s*none", css)
    phone = css.split("@media (max-width: 767px)", maxsplit=1)[1]
    assert re.search(r"\.mobile-tabs\s*\{[^}]*display:\s*flex", phone)
    assert ".panel.mobile-inactive" in phone
    assert "min-height: 44px" in phone
    assert "font-size: 16px" in phone
    assert "var(--safe-bottom)" in phone
    assert "overflow-x: hidden" in css


def test_controller_consumes_only_session_messages_and_health_endpoints():
    javascript = APP.read_text(encoding="utf-8")
    endpoints = set(re.findall(r'"(/api/[^"?]+)"', javascript))

    assert endpoints == {"/api/session", "/api/messages", "/api/health"}
    for retired in [
        "github/repositories",
        '"/api/index"',
        '"/api/chat"',
        "analyze-jd",
        "reset",
    ]:
        assert retired not in javascript


def test_controller_renders_with_text_nodes_and_strict_commit_source_links():
    javascript = APP.read_text(encoding="utf-8")

    assert ".innerHTML" not in javascript
    assert ".textContent" in javascript
    assert "document.createTextNode" in javascript
    assert "X-CSRFToken" in javascript
    assert 'url.protocol === "https:"' in javascript
    assert 'url.host === "github.com"' in javascript
    assert "url.username" in javascript
    assert "url.password" in javascript
    assert 'includes("/blob/")' in javascript
    assert 'url.hash.startsWith("#L")' in javascript
    assert 'link.rel = "noopener noreferrer"' in javascript


def test_controller_renders_every_validated_index_stat_with_korean_labels():
    javascript = APP.read_text(encoding="utf-8")
    renderer = javascript.split(
        "function renderIndexStatistics(container, payload)", maxsplit=1
    )[1].split("\n}", maxsplit=1)[0]

    expected = {
        "discovered_files": "발견 파일",
        "selected_files": "선택 파일",
        "indexed_files": "인덱싱 파일",
        "indexed_chunks": "인덱싱 Chunk",
        "excluded_by_policy": "정책 제외",
        "excluded_by_limit": "용량 제외",
        "excluded_by_chunk_limit": "Chunk 제한 제외",
        "unreadable_files": "읽기 실패",
        "tree_truncated": "Tree 잘림",
    }
    for field, label in expected.items():
        assert f"payload.index_stats.{field}" in renderer
        assert f'["{label}",' in renderer
    assert ".innerHTML" not in renderer


def test_controller_uses_one_message_operation_loading_reply_and_structured_actions():
    javascript = APP.read_text(encoding="utf-8")

    assert 'byId("message-form").addEventListener("submit"' in javascript
    assert 'beginBrowserOperation("message")' in javascript
    assert "function renderLoadingMessage" in javascript
    assert "loading.replaceWith" in javascript
    assert 'request("/api/messages"' in javascript
    assert "action: action.value" in javascript
    assert "history: JSON.stringify(state.history)" in javascript
    assert "operationIsCurrent(state.operations, token)" in javascript
    assert "renderIndexStatistics" in javascript
    assert "renderJDAnalysis" in javascript
    assert "renderEvidence" in javascript


def test_controller_completes_session_bootstrap_before_enabling_composer():
    javascript = APP.read_text(encoding="utf-8")
    bootstrap = javascript.split("async function bootstrap()", maxsplit=1)[1]
    bootstrap = bootstrap.split("\n}", maxsplit=1)[0]

    assert bootstrap.index("await loadSession()") < bootstrap.index("completeBootstrap")
    assert bootstrap.index("completeBootstrap") < bootstrap.index("setMessageBusy(false)")
    assert "if (!started.token) return null" in javascript


def test_controller_consumes_all_old_quick_actions_before_rendering_new_actions():
    javascript = APP.read_text(encoding="utf-8")
    busy = javascript.split("function setMessageBusy(busy)", maxsplit=1)[1]
    busy = busy.split("\n}", maxsplit=1)[0]
    actions = javascript.split("function renderActions(container, actions)", maxsplit=1)[1]
    actions = actions.split("\n}", maxsplit=1)[0]
    consume_all = javascript.split("function consumeAllQuickActions()", maxsplit=1)[1]
    consume_all = consume_all.split("\n}", maxsplit=1)[0]
    reply = javascript.split("function renderAssistantReply(payload, loading = null)", maxsplit=1)[1]
    reply = reply.split("\n}", maxsplit=1)[0]

    assert ".quick-action" not in busy
    assert "consumeQuickActions(group)" in actions
    assert "button.disabled" not in actions
    assert 'document.querySelectorAll(".quick-action")' in consume_all
    assert "button.disabled = true" in consume_all
    assert reply.index("consumeAllQuickActions()") < reply.index("buildAssistantReply(payload)")


def test_controller_loads_session_updates_repository_history_and_mobile_evidence():
    javascript = APP.read_text(encoding="utf-8")

    assert 'request("/api/session", null, "GET")' in javascript
    assert 'byId("active-repository").textContent' in javascript
    assert "normalizeHistory" not in javascript
    assert "state.history = saveHistory(" in javascript
    assert "createStoredHistory" in javascript
    assert "reconcileStoredHistory" in javascript
    assert 'active_repository' in javascript
    assert "clearConversationView" in javascript
    assert "createMobileNavigationState" in javascript
    assert "activateMobilePanel" in javascript
    assert "updateEvidenceCount" in javascript
    assert 'byId("mobile-evidence-count").textContent' in javascript
    assert 'document.querySelectorAll("[data-mobile-panel]")' in javascript


def test_state_module_exports_only_conversation_operations_without_legacy_selection():
    javascript = STATE.read_text(encoding="utf-8")

    for name in [
        "normalizeHistory",
        "validatePayload",
        "createOperationState",
        "beginOperation",
        "operationIsCurrent",
        "finishOperation",
        "completeBootstrap",
        "createStoredHistory",
        "reconcileStoredHistory",
        "createMobileNavigationState",
        "activateMobilePanel",
        "updateEvidenceCount",
    ]:
        assert name in javascript
    for retired in [
        "repositoryControls",
        "selectionControl",
        "commitIndexGeneration",
        '"lookup"',
        '"sync"',
    ]:
        assert retired not in javascript


def test_javascript_validates_payload_before_rendering_and_maps_safe_errors():
    state_module = STATE.read_text(encoding="utf-8")
    javascript = APP.read_text(encoding="utf-8")

    assert "return validatePayload(path, payload);" in javascript
    assert "서버 응답 형식을 확인하지 못했습니다." in state_module
    assert "서버에 연결하지 못했습니다." in javascript
    assert "invalid_input" in javascript
    assert "payload.errors" in javascript
