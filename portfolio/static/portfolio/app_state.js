(function exposeConversationState(root) {
  const MAX_CONTENT_CHARS = 8_000;
  const MAX_HISTORY_PAIRS = 3;
  const MAX_HISTORY_JSON_CHARS = 30_000;
  const RESPONSE_FORMAT_MESSAGE = "서버 응답 형식을 확인하지 못했습니다.";
  const ACTIONS = new Set(["confirm_replace", "confirm_private", "cancel", "start_jd"]);
  const KINDS = new Set([
    "message",
    "confirm_replace",
    "confirm_private",
    "index_complete",
    "code_answer",
    "request_jd",
    "jd_result",
  ]);
  const STATES = new Set([
    "waiting_for_repository",
    "ready",
    "waiting_for_replace_confirmation",
    "waiting_for_private_confirmation",
    "waiting_for_jd",
  ]);

  function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function nonEmptyString(value) {
    return typeof value === "string" && Boolean(value.trim());
  }

  function nonNegativeInteger(value) {
    return Number.isInteger(value) && value >= 0;
  }

  function validScore(value) {
    return Number.isFinite(value) && value >= 0 && value <= 1;
  }

  function stringArray(value, exactLength = null) {
    return Array.isArray(value)
      && (exactLength === null || value.length === exactLength)
      && value.every(nonEmptyString);
  }

  function validMessage(value, role) {
    return isRecord(value) && value.role === role && typeof value.content === "string";
  }

  function serializedLength(history) {
    return JSON.stringify(history).length;
  }

  function fitSinglePair(history) {
    while (serializedLength(history) > MAX_HISTORY_JSON_CHARS) {
      const user = history[0];
      const assistant = history[1];
      const target = user.content.length >= assistant.content.length ? user : assistant;
      const overflow = serializedLength(history) - MAX_HISTORY_JSON_CHARS;
      target.content = target.content.slice(0, Math.max(0, target.content.length - overflow));
    }
    return history;
  }

  function normalizeHistory(value) {
    if (!Array.isArray(value)) return [];
    const pairs = [];
    for (let index = 0; index + 1 < value.length; index += 1) {
      const user = value[index];
      const assistant = value[index + 1];
      if (!validMessage(user, "user") || !validMessage(assistant, "assistant")) continue;
      pairs.push([
        { role: "user", content: user.content.slice(0, MAX_CONTENT_CHARS) },
        { role: "assistant", content: assistant.content.slice(0, MAX_CONTENT_CHARS) },
      ]);
      index += 1;
    }
    const limited = pairs.slice(-MAX_HISTORY_PAIRS);
    while (limited.length > 1 && serializedLength(limited.flat()) > MAX_HISTORY_JSON_CHARS) {
      limited.shift();
    }
    const history = limited.flat();
    return history.length === 2 ? fitSinglePair(history) : history;
  }

  function validRepositoryIdentity(value) {
    return isRecord(value)
      && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(value.repository)
      && nonEmptyString(value.commit_sha)
      && !value.commit_sha.includes("/");
  }

  function repositoryIdentity(value) {
    if (value === null) return null;
    if (!validRepositoryIdentity(value)) return null;
    return {
      repository: value.repository,
      commit_sha: value.commit_sha,
    };
  }

  function createStoredHistory(activeRepository, history) {
    const activeIdentity = repositoryIdentity(activeRepository);
    return {
      active_repository: activeIdentity,
      history: activeRepository !== null && activeIdentity === null ? [] : normalizeHistory(history),
    };
  }

  function normalizeStoredHistory(value) {
    if (!isRecord(value) || !("active_repository" in value)) {
      return createStoredHistory(null, []);
    }
    const activeIdentity = repositoryIdentity(value.active_repository);
    if (value.active_repository !== null && activeIdentity === null) {
      return createStoredHistory(null, []);
    }
    return {
      active_repository: activeIdentity,
      history: normalizeHistory(value.history),
    };
  }

  function sameRepositoryIdentity(first, second) {
    if (first === null || second === null) return first === second;
    return first.repository === second.repository && first.commit_sha === second.commit_sha;
  }

  function reconcileStoredHistory(value, activeRepository) {
    const stored = normalizeStoredHistory(value);
    const current = repositoryIdentity(activeRepository);
    const currentIsValid = activeRepository === null || current !== null;
    return {
      active_repository: current,
      history: currentIsValid && sameRepositoryIdentity(stored.active_repository, current)
        ? stored.history
        : [],
    };
  }

  function validActiveRepository(value) {
    return isRecord(value)
      && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(value.repository)
      && nonEmptyString(value.commit_sha)
      && !value.commit_sha.includes("/")
      && nonEmptyString(value.default_branch)
      && typeof value.private === "boolean"
      && nonNegativeInteger(value.indexed_files)
      && nonNegativeInteger(value.indexed_chunks);
  }

  function decodedPath(url) {
    try {
      return decodeURIComponent(url.pathname);
    } catch {
      return null;
    }
  }

  function validSourceUrl(value, active, sourcePath = null, startLine = null, endLine = null) {
    if (!nonEmptyString(value) || !validActiveRepository(active)) return false;
    try {
      const url = new URL(value);
      const path = decodedPath(url);
      const prefix = `/${active.repository}/blob/${active.commit_sha}/`;
      if (
        url.protocol !== "https:"
        || url.host !== "github.com"
        || url.username
        || url.password
        || url.search
        || path === null
        || !path.startsWith(prefix)
      ) return false;
      const filePath = path.slice(prefix.length);
      if (!filePath || (sourcePath !== null && filePath !== sourcePath)) return false;
      const match = /^#L([1-9]\d*)-L([1-9]\d*)$/.exec(url.hash);
      if (!match) return false;
      const parsedStart = Number(match[1]);
      const parsedEnd = Number(match[2]);
      if (parsedEnd < parsedStart) return false;
      return (startLine === null || parsedStart === startLine)
        && (endLine === null || parsedEnd === endLine);
    } catch {
      return false;
    }
  }

  function validChunk(value, active) {
    if (
      !isRecord(value)
      || typeof value.content !== "string"
      || !validScore(value.relevance)
      || !isRecord(value.metadata)
    ) return false;
    const metadata = value.metadata;
    return metadata.repository === active.repository
      && metadata.commit_sha === active.commit_sha
      && metadata.default_branch === active.default_branch
      && metadata.source_type === "code"
      && nonEmptyString(metadata.source_path)
      && nonEmptyString(metadata.language)
      && nonNegativeInteger(metadata.chunk_index)
      && Number.isInteger(metadata.start_line)
      && metadata.start_line >= 1
      && Number.isInteger(metadata.end_line)
      && metadata.end_line >= metadata.start_line
      && validSourceUrl(
        metadata.source_url,
        active,
        metadata.source_path,
        metadata.start_line,
        metadata.end_line,
      );
  }

  function validCitation(value, active) {
    return isRecord(value)
      && value.repository === active.repository
      && nonEmptyString(value.source_path)
      && validScore(value.relevance)
      && validSourceUrl(value.source_url, active, value.source_path);
  }

  function validAction(value) {
    return isRecord(value) && ACTIONS.has(value.value) && nonEmptyString(value.label);
  }

  function validActions(value) {
    if (!Array.isArray(value) || !value.every(validAction)) return false;
    return new Set(value.map((item) => item.value)).size === value.length;
  }

  function actionValues(value) {
    return value.map((item) => item.value).join(",");
  }

  function validIndexStats(value) {
    if (!isRecord(value)) return false;
    return [
      "discovered_files",
      "selected_files",
      "indexed_files",
      "indexed_chunks",
      "excluded_by_policy",
      "excluded_by_limit",
      "excluded_by_chunk_limit",
      "unreadable_files",
    ].every((field) => nonNegativeInteger(value[field]))
      && typeof value.tree_truncated === "boolean";
  }

  function validLanguages(value) {
    return isRecord(value)
      && Object.entries(value).every(
        ([language, count]) => nonEmptyString(language) && nonNegativeInteger(count),
      );
  }

  function validRequirement(value, active) {
    if (
      !isRecord(value)
      || !nonEmptyString(value.requirement)
      || !new Set(["required", "preferred"]).has(value.priority)
      || !new Set(["strong", "partial", "none"]).has(value.evidence_level)
      || !nonEmptyString(value.evidence_summary)
      || !Array.isArray(value.source_urls)
      || !value.source_urls.every((url) => validSourceUrl(url, active))
    ) return false;
    return value.evidence_level === "none" ? value.source_urls.length === 0 : value.source_urls.length > 0;
  }

  function validJDAnalysis(value, active) {
    return isRecord(value)
      && Number.isInteger(value.score)
      && value.score >= 0
      && value.score <= 100
      && Array.isArray(value.requirements)
      && value.requirements.length <= 8
      && value.requirements.every((item) => validRequirement(item, active))
      && stringArray(value.strengths)
      && stringArray(value.gaps)
      && stringArray(value.actions, 3)
      && stringArray(value.interview_questions, 3)
      && nonEmptyString(value.disclaimer)
      && Array.isArray(value.retrieved)
      && value.retrieved.every((item) => validChunk(item, active));
  }

  function validCommonReply(payload) {
    if (
      !isRecord(payload)
      || payload.ok !== true
      || !KINDS.has(payload.kind)
      || !nonEmptyString(payload.assistant_message)
      || !validActions(payload.actions)
      || !(payload.active_repository === null || validActiveRepository(payload.active_repository))
      || !(payload.index_stats === null || validIndexStats(payload.index_stats))
      || !validLanguages(payload.languages)
      || !(payload.answer === null || typeof payload.answer === "string")
      || !Array.isArray(payload.citations)
      || !Array.isArray(payload.retrieved)
      || !(payload.jd_analysis === null || isRecord(payload.jd_analysis))
    ) return false;
    const active = payload.active_repository;
    if (
      !active
      && (
        payload.citations.length
        || payload.retrieved.length
        || (payload.actions.length && payload.kind !== "confirm_private")
      )
    ) return false;
    return !active || (
      payload.citations.every((item) => validCitation(item, active))
      && payload.retrieved.every((item) => validChunk(item, active))
    );
  }

  function validReply(payload) {
    if (!validCommonReply(payload)) return false;
    const active = payload.active_repository;
    const emptyEvidence = payload.citations.length === 0 && payload.retrieved.length === 0;
    if (payload.kind === "message") {
      return payload.index_stats === null
        && payload.answer === null
        && payload.jd_analysis === null
        && emptyEvidence
        && ["", "start_jd"].includes(actionValues(payload.actions));
    }
    if (payload.kind === "confirm_replace") {
      return Boolean(active)
        && actionValues(payload.actions) === "confirm_replace,cancel"
        && payload.index_stats === null
        && payload.answer === null
        && payload.jd_analysis === null
        && emptyEvidence;
    }
    if (payload.kind === "confirm_private") {
      return actionValues(payload.actions) === "confirm_private,cancel"
        && payload.index_stats === null
        && payload.answer === null
        && payload.jd_analysis === null
        && emptyEvidence;
    }
    if (payload.kind === "index_complete") {
      return Boolean(active)
        && validIndexStats(payload.index_stats)
        && payload.index_stats.indexed_files === active.indexed_files
        && payload.index_stats.indexed_chunks === active.indexed_chunks
        && actionValues(payload.actions) === "start_jd"
        && payload.answer === null
        && payload.jd_analysis === null
        && emptyEvidence;
    }
    if (payload.kind === "code_answer") {
      return Boolean(active)
        && typeof payload.answer === "string"
        && payload.answer === payload.assistant_message
        && payload.index_stats === null
        && payload.jd_analysis === null
        && actionValues(payload.actions) === "start_jd";
    }
    if (payload.kind === "request_jd") {
      return Boolean(active)
        && payload.actions.length === 0
        && payload.index_stats === null
        && payload.answer === null
        && payload.jd_analysis === null
        && emptyEvidence;
    }
    return payload.kind === "jd_result"
      && Boolean(active)
      && payload.index_stats === null
      && payload.answer === null
      && payload.citations.length === 0
      && actionValues(payload.actions) === "start_jd"
      && validJDAnalysis(payload.jd_analysis, active);
  }

  function validServices(value) {
    return isRecord(value)
      && nonEmptyString(value.github)
      && nonEmptyString(value.chroma)
      && nonEmptyString(value.upstage);
  }

  function validSession(payload) {
    if (!validReply(payload) || !STATES.has(payload.conversation_state) || !validServices(payload.services)) {
      return false;
    }
    const expectedKinds = {
      waiting_for_repository: "message",
      ready: "message",
      waiting_for_replace_confirmation: "confirm_replace",
      waiting_for_private_confirmation: "confirm_private",
      waiting_for_jd: "request_jd",
    };
    if (payload.kind !== expectedKinds[payload.conversation_state]) return false;
    if (payload.conversation_state === "waiting_for_repository") {
      return payload.active_repository === null;
    }
    return payload.conversation_state === "waiting_for_private_confirmation"
      || validActiveRepository(payload.active_repository);
  }

  function validatePayload(path, payload) {
    let valid = false;
    if (path === "/api/health") {
      valid = isRecord(payload) && payload.ok === true && validServices(payload.services);
    } else if (path === "/api/session") {
      valid = validSession(payload);
    } else if (path === "/api/messages") {
      valid = validReply(payload);
    }
    if (!valid) throw new Error(RESPONSE_FORMAT_MESSAGE);
    return payload;
  }

  function createOperationState() {
    return { active: null, nextId: 0, bootstrapComplete: false };
  }

  function normalizeOperationState(value) {
    if (!isRecord(value)) return createOperationState();
    const nextId = nonNegativeInteger(value.nextId) ? value.nextId : 0;
    const bootstrapComplete = value.bootstrapComplete === true;
    const candidate = value.active;
    const active = isRecord(candidate)
      && Number.isInteger(candidate.id)
      && candidate.id > 0
      && candidate.kind === "message"
      ? { id: candidate.id, kind: "message" }
      : null;
    return { active, nextId, bootstrapComplete };
  }

  function completeBootstrap(value) {
    return { ...normalizeOperationState(value), bootstrapComplete: true };
  }

  function beginOperation(value, kind) {
    const state = normalizeOperationState(value);
    if (kind !== "message") throw new Error("Unknown browser operation");
    if (!state.bootstrapComplete || state.active) return { state, token: null };
    const token = { id: state.nextId + 1, kind };
    return {
      state: { ...state, active: token, nextId: token.id },
      token,
    };
  }

  function sameOperation(active, token) {
    return isRecord(active)
      && isRecord(token)
      && active.id === token.id
      && active.kind === token.kind;
  }

  function operationIsCurrent(value, token) {
    return sameOperation(normalizeOperationState(value).active, token);
  }

  function finishOperation(value, token) {
    const state = normalizeOperationState(value);
    return sameOperation(state.active, token) ? { ...state, active: null } : state;
  }

  const MOBILE_PANELS = new Set(["chat", "evidence"]);

  function createMobileNavigationState() {
    return { activePanel: "chat", evidenceCount: 0 };
  }

  function normalizeMobileNavigationState(value) {
    if (!isRecord(value)) return createMobileNavigationState();
    const activePanel = MOBILE_PANELS.has(value.activePanel) ? value.activePanel : "chat";
    const evidenceCount = nonNegativeInteger(value.evidenceCount) ? value.evidenceCount : 0;
    return { activePanel, evidenceCount };
  }

  function activateMobilePanel(value, panel) {
    const state = normalizeMobileNavigationState(value);
    return MOBILE_PANELS.has(panel) ? { ...state, activePanel: panel } : state;
  }

  function updateEvidenceCount(value, count) {
    const state = normalizeMobileNavigationState(value);
    const evidenceCount = nonNegativeInteger(count) ? count : 0;
    return { ...state, evidenceCount };
  }

  const api = Object.freeze({
    normalizeHistory,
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
  });
  root.PortfolioState = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
}(globalThis));
