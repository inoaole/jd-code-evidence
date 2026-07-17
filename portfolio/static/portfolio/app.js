const byId = (id) => document.getElementById(id);
const {
  createStoredHistory,
  reconcileStoredHistory,
  validatePayload,
  createOperationState,
  completeBootstrap,
  beginOperation,
  operationIsCurrent,
  finishOperation,
  createMobileNavigationState,
  activateMobilePanel,
  updateEvidenceCount,
} = globalThis.PortfolioState;

const storedHistory = loadHistory();
const state = {
  activeRepository: null,
  history: storedHistory.history,
  historyRepository: storedHistory.active_repository,
  operations: createOperationState(),
  mobile: createMobileNavigationState(),
};

function make(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function clear(element) {
  while (element.firstChild) element.removeChild(element.firstChild);
}

function loadHistory() {
  try {
    const value = JSON.parse(sessionStorage.getItem("code-rag-history") || "{}");
    const activeRepository = value && typeof value === "object" && !Array.isArray(value)
      ? value.active_repository ?? null
      : null;
    return reconcileStoredHistory(value, activeRepository);
  } catch {
    return createStoredHistory(null, []);
  }
}

function saveHistory(history) {
  const stored = createStoredHistory(state.activeRepository, history);
  try {
    sessionStorage.setItem("code-rag-history", JSON.stringify(stored));
  } catch {
    // A private browsing storage failure must not block the current conversation.
  }
  state.historyRepository = stored.active_repository;
  return stored.history;
}

function showError(message) {
  const banner = byId("error-banner");
  banner.textContent = message;
  banner.hidden = false;
  window.setTimeout(() => { banner.hidden = true; }, 5_000);
}

function errorMessage(payload) {
  if (payload && payload.code === "invalid_input" && payload.errors) {
    for (const errors of Object.values(payload.errors)) {
      if (!Array.isArray(errors)) continue;
      for (const error of errors) {
        if (typeof error === "string" && error.trim()) return error;
        if (error && typeof error.message === "string" && error.message.trim()) {
          return error.message;
        }
      }
    }
  }
  if (payload && typeof payload.message === "string" && payload.message.trim()) {
    return payload.message;
  }
  return "요청을 처리하지 못했습니다.";
}

async function request(path, values = null, method = "POST") {
  const options = { method, headers: {} };
  if (method === "POST") {
    options.body = new URLSearchParams(values);
    options.headers["X-CSRFToken"] = byId("csrf-form").querySelector("input").value;
    options.headers["Content-Type"] = "application/x-www-form-urlencoded;charset=UTF-8";
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("서버에 연결하지 못했습니다.");
  }
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error("서버 응답 형식을 확인하지 못했습니다.");
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("서버 응답 형식을 확인하지 못했습니다.");
  }
  if (!response.ok) {
    if (payload.ok !== false) throw new Error("서버 응답 형식을 확인하지 못했습니다.");
    throw new Error(errorMessage(payload));
  }
  return validatePayload(path, payload);
}

function githubSourceUrl(value) {
  try {
    const url = new URL(String(value));
    const allowed = url.protocol === "https:"
      && url.host === "github.com"
      && !url.username
      && !url.password
      && !url.search
      && url.pathname.includes("/blob/")
      && url.hash.startsWith("#L")
      && /^#L[1-9]\d*-L[1-9]\d*$/.test(url.hash);
    return allowed ? url.href : null;
  } catch {
    return null;
  }
}

function repositoryIdentity(repository) {
  return repository ? `${repository.repository}@${repository.commit_sha}` : "";
}

function updateActiveRepository(repository) {
  state.activeRepository = repository;
  byId("active-repository").textContent = repository
    ? `${repository.repository} · ${repository.commit_sha.slice(0, 8)}`
    : "저장소 연결 전";
}

function updateServiceStatus(services) {
  const configured = (value, ready) => (value === ready ? "●" : "○");
  byId("service-status").textContent = [
    `github ${configured(services.github, "configured")}`,
    `chroma ${configured(services.chroma, "indexed")}`,
    `solar ${configured(services.upstage, "configured")}`,
  ].join("   ");
}

function setMessageBusy(busy) {
  byId("message-input").disabled = busy;
  byId("message-form").querySelector("button").disabled = busy;
}

function beginBrowserOperation(kind) {
  const started = beginOperation(state.operations, kind);
  state.operations = started.state;
  if (!started.token) return null;
  setMessageBusy(true);
  return started.token;
}

function finishBrowserOperation(token) {
  state.operations = finishOperation(state.operations, token);
  setMessageBusy(false);
}

function renderUserMessage(text) {
  const article = make("article", "message user-message");
  article.append(make("p", "message-role", "You"));
  const content = make("p", "message-content");
  content.append(document.createTextNode(text));
  article.append(content);
  byId("transcript").append(article);
  return article;
}

function renderLoadingMessage() {
  const article = make("article", "message assistant-message loading-message");
  article.setAttribute("aria-label", "응답 생성 중");
  article.append(make("p", "message-role", "AI"));
  article.append(make("p", "message-content typing", "분석하고 있어요…"));
  byId("transcript").append(article);
  return article;
}

function appendSafeLink(container, value, label) {
  const sourceUrl = githubSourceUrl(value);
  if (!sourceUrl) return false;
  const link = make("a", "source-link", label);
  link.href = sourceUrl;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  container.append(link);
  return true;
}

function renderEvidence(chunks) {
  const list = byId("evidence-list");
  clear(list);
  byId("evidence-count").textContent = `Top ${chunks.length}`;
  state.mobile = updateEvidenceCount(state.mobile, chunks.length);
  byId("mobile-evidence-count").textContent = String(state.mobile.evidenceCount);
  byId("mobile-evidence-count").setAttribute(
    "aria-label",
    `검색 근거 ${state.mobile.evidenceCount}개`,
  );
  if (!chunks.length) {
    list.append(make("p", "empty-state", "현재 응답에서 검색된 코드 근거가 없습니다."));
    return;
  }
  chunks.forEach((chunk) => {
    const metadata = chunk.metadata;
    const card = make("article", "evidence-card");
    const header = make("header");
    header.append(make("strong", "", metadata.source_path));
    header.append(make("span", "score", chunk.relevance.toFixed(2)));
    card.append(header);
    card.append(make(
      "p",
      "evidence-path",
      `${metadata.repository} · ${metadata.language} · L${metadata.start_line}–L${metadata.end_line}`,
    ));
    card.append(make("pre", "evidence-text", chunk.content));
    appendSafeLink(card, metadata.source_url, "GitHub에서 코드 열기 ↗");
    list.append(card);
  });
}

function renderIndexStatistics(container, payload) {
  const section = make("section", "result-card index-result");
  section.append(make("h3", "result-title", "Repository index"));
  const stats = make("dl", "stat-grid");
  [
    ["발견 파일", payload.index_stats.discovered_files],
    ["선택 파일", payload.index_stats.selected_files],
    ["인덱싱 파일", payload.index_stats.indexed_files],
    ["인덱싱 Chunk", payload.index_stats.indexed_chunks],
    ["정책 제외", payload.index_stats.excluded_by_policy],
    ["용량 제외", payload.index_stats.excluded_by_limit],
    ["Chunk 제한 제외", payload.index_stats.excluded_by_chunk_limit],
    ["읽기 실패", payload.index_stats.unreadable_files],
    ["Tree 잘림", payload.index_stats.tree_truncated ? "예" : "아니요"],
  ].forEach(([label, value]) => {
    const item = make("div", "stat-item");
    item.append(make("dt", "", label));
    item.append(make("dd", "", String(value)));
    stats.append(item);
  });
  section.append(stats);
  const languages = Object.entries(payload.languages);
  if (languages.length) {
    const list = make("ul", "language-list");
    languages.forEach(([language, count]) => {
      list.append(make("li", "", `${language} ${count}개 파일`));
    });
    section.append(list);
  }
  container.append(section);
}

function renderCitations(container, citations) {
  const details = make("details", "citation-details");
  details.append(make("summary", "", `답변 출처 ${citations.length}개`));
  const list = make("div", "citation-list");
  citations.forEach((citation) => {
    appendSafeLink(
      list,
      citation.source_url,
      `${citation.source_path} · ${citation.relevance.toFixed(2)}`,
    );
  });
  if (!list.childElementCount) list.append(make("p", "mono-muted", "표시할 출처가 없습니다."));
  details.append(list);
  container.append(details);
}

function renderTextList(container, title, values) {
  if (!values.length) return;
  const section = make("section", "jd-list");
  section.append(make("h4", "", title));
  const list = make("ul");
  values.forEach((value) => list.append(make("li", "", value)));
  section.append(list);
  container.append(section);
}

function renderJDAnalysis(container, analysis) {
  const section = make("section", "result-card jd-result");
  const heading = make("header", "jd-score");
  heading.append(make("h3", "result-title", "JD 코드 근거 적합도"));
  heading.append(make("strong", "", `${analysis.score}/100`));
  section.append(heading);
  section.append(make("p", "disclaimer", analysis.disclaimer));
  const requirements = make("div", "requirement-list");
  analysis.requirements.forEach((requirement) => {
    const details = make("details", `requirement ${requirement.evidence_level}`);
    details.append(make(
      "summary",
      "",
      `${requirement.evidence_level.toUpperCase()} · ${requirement.requirement}`,
    ));
    details.append(make("p", "", requirement.evidence_summary));
    const links = make("div", "citation-list");
    requirement.source_urls.forEach((url) => {
      appendSafeLink(links, url, "GitHub evidence ↗");
    });
    if (!links.childElementCount) links.append(make("p", "mono-muted", "코드 근거 없음"));
    details.append(links);
    requirements.append(details);
  });
  section.append(requirements);
  renderTextList(section, "강점", analysis.strengths);
  renderTextList(section, "부족한 점", analysis.gaps);
  renderTextList(section, "개선 행동", analysis.actions);
  renderTextList(section, "면접 준비 질문", analysis.interview_questions);
  container.append(section);
}

function renderActions(container, actions) {
  if (!actions.length) return;
  const group = make("div", "quick-actions");
  actions.forEach((action) => {
    const button = make("button", "quick-action", action.label);
    button.type = "button";
    button.addEventListener("click", () => {
      if (submitStructuredAction(action)) consumeQuickActions(group);
    });
    group.append(button);
  });
  container.append(group);
}

function buildAssistantReply(payload) {
  const article = make("article", `message assistant-message kind-${payload.kind}`);
  article.append(make("p", "message-role", "AI"));
  article.append(make("p", "message-content", payload.assistant_message));
  if (payload.kind === "index_complete") renderIndexStatistics(article, payload);
  if (payload.kind === "code_answer") renderCitations(article, payload.citations);
  if (payload.kind === "jd_result") renderJDAnalysis(article, payload.jd_analysis);
  renderActions(article, payload.actions);
  return article;
}

function renderAssistantReply(payload, loading = null) {
  consumeAllQuickActions();
  const article = buildAssistantReply(payload);
  if (loading) loading.replaceWith(article);
  else byId("transcript").append(article);
  updateActiveRepository(payload.active_repository);
  renderEvidence(payload.retrieved);
  byId("message-input").placeholder = payload.kind === "request_jd"
    ? "채용 공고 내용을 붙여넣어 주세요"
    : "GitHub 저장소 URL 또는 코드 질문을 입력하세요";
  const transcript = byId("transcript");
  transcript.scrollTop = transcript.scrollHeight;
}

function restoreHistory() {
  state.history.forEach((turn) => {
    const article = make(
      "article",
      `message ${turn.role === "user" ? "user-message" : "assistant-message"}`,
    );
    article.append(make("p", "message-role", turn.role === "user" ? "You" : "AI"));
    article.append(make("p", "message-content", turn.content));
    byId("transcript").append(article);
  });
}

function consumeQuickActions(group) {
  group.querySelectorAll(".quick-action").forEach((button) => {
    button.disabled = true;
  });
}

function consumeAllQuickActions() {
  document.querySelectorAll(".quick-action").forEach((button) => {
    button.disabled = true;
  });
}

function submitMessage(options) {
  const token = beginBrowserOperation("message");
  if (!token) return false;
  sendMessage(token, options);
  return true;
}

async function sendMessage(
  token,
  { message = "", action = null, userLabel = "" },
) {
  if (userLabel) renderUserMessage(userLabel);
  const loading = renderLoadingMessage();
  const previousRepository = repositoryIdentity(state.activeRepository);
  try {
    const values = action
      ? {
        message: "",
        action: action.value,
        history: JSON.stringify(state.history),
      }
      : {
        message,
        action: "",
        history: JSON.stringify(state.history),
      };
    const payload = await request("/api/messages", values);
    if (!operationIsCurrent(state.operations, token)) {
      loading.remove();
      return;
    }
    const nextRepository = repositoryIdentity(payload.active_repository);
    if (payload.kind === "index_complete" && previousRepository !== nextRepository) {
      state.history = [];
    }
    renderAssistantReply(payload, loading);
    if (userLabel) {
      state.history = saveHistory([
        ...state.history,
        { role: "user", content: userLabel },
        { role: "assistant", content: payload.assistant_message },
      ]);
    }
    if (payload.kind === "index_complete") refreshHealth();
  } catch (error) {
    loading.remove();
    showError(error.message);
  } finally {
    finishBrowserOperation(token);
  }
}

function submitStructuredAction(action) {
  return submitMessage({ action, userLabel: action.label });
}

function showMobilePanel(panel) {
  state.mobile = activateMobilePanel(state.mobile, panel);
  document.querySelector(".workspace").dataset.mobilePanelActive = state.mobile.activePanel;
  document.querySelectorAll("[data-panel]").forEach((element) => {
    element.classList.toggle("mobile-inactive", element.dataset.panel !== state.mobile.activePanel);
  });
  document.querySelectorAll("[data-mobile-panel]").forEach((button) => {
    const active = button.dataset.mobilePanel === state.mobile.activePanel;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function refreshHealth() {
  try {
    const payload = await request("/api/health", null, "GET");
    updateServiceStatus(payload.services);
  } catch (error) {
    showError(error.message);
  }
}

async function loadSession() {
  try {
    const payload = await request("/api/session", null, "GET");
    updateServiceStatus(payload.services);
    const reconciled = reconcileStoredHistory(
      {
        active_repository: state.historyRepository,
        history: state.history,
      },
      payload.active_repository,
    );
    clearConversationView();
    updateActiveRepository(payload.active_repository);
    state.history = reconciled.history;
    state.historyRepository = reconciled.active_repository;
    state.history = saveHistory(state.history);
    restoreHistory();
    renderAssistantReply(payload);
  } catch (error) {
    state.history = [];
    state.historyRepository = null;
    updateActiveRepository(null);
    clearConversationView();
    state.history = saveHistory([]);
    showError(error.message);
  }
}

function clearConversationView() {
  clear(byId("transcript"));
  renderEvidence([]);
}

async function bootstrap() {
  try {
    await loadSession();
  } finally {
    state.operations = completeBootstrap(state.operations);
    setMessageBusy(false);
  }
  refreshHealth();
}

byId("message-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = byId("message-input");
  const message = input.value.trim();
  if (!message) return;
  input.value = "";
  submitMessage({ message, userLabel: message });
});

byId("message-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    byId("message-form").requestSubmit();
  }
});

document.querySelectorAll("[data-mobile-panel]").forEach((button) => {
  button.addEventListener("click", () => showMobilePanel(button.dataset.mobilePanel));
});

showMobilePanel(state.mobile.activePanel);
bootstrap();
