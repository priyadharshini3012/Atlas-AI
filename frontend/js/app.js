/* Main ATLAS frontend controller: state, API orchestration, sidebar, and inspector tabs. */

(() => {
  const { escapeHtml, formatTimestamp, renderMessages, autoResizeTextarea } = window.AtlasChat;
  const Research = window.AtlasResearch;

  const state = {
    conversations: [],
    activeConversationId: null,
    activeMessages: [],
    sessionsById: new Map(),
    activeSessionId: null,
    isBusy: false,
  };

  // DOM references
  const sidebar = document.getElementById("sidebar");
  const inspectorPane = document.getElementById("inspectorPane");
  const mobileOverlay = document.getElementById("mobileOverlay");
  const conversationListEl = document.getElementById("conversationList");
  const activeChatTitleEl = document.getElementById("activeChatTitle");
  const activeChatMetaEl = document.getElementById("activeChatMeta");
  const chatForm = document.getElementById("chatForm");
  const chatInput = document.getElementById("chatInput");
  const sendBtn = document.getElementById("sendBtn");
  const errorBanner = document.getElementById("errorBanner");
  const errorBannerText = document.getElementById("errorBannerText");
  const streamToggle = document.getElementById("streamToggle");

  function showError(message) {
    errorBannerText.textContent = message;
    errorBanner.classList.remove("hidden");
  }

  function hideError() {
    errorBanner.classList.add("hidden");
    errorBannerText.textContent = "";
  }

  function setBusy(busy) {
    state.isBusy = busy;
    sendBtn.disabled = busy;
    chatInput.disabled = busy;
  }

  function switchInspectorTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const isTarget = btn.dataset.tab === tabName;
      btn.classList.toggle("active", isTarget);
      btn.setAttribute("aria-selected", isTarget ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function closeDrawers() {
    sidebar.classList.remove("open");
    inspectorPane.classList.remove("open");
    mobileOverlay.classList.remove("active");
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  async function loadHealth() {
    const healthBadge = document.getElementById("healthBadge");
    const modelEl = document.getElementById("settingModel");
    const geminiEl = document.getElementById("settingGemini");
    const tavilyEl = document.getElementById("settingTavily");
    const budgetEl = document.getElementById("settingBudget");

    try {
      const data = await apiJson("/api/health");
      modelEl.textContent = data.model || "gemini";
      budgetEl.textContent = `${data.max_search_iterations}x${data.max_queries_per_round} queries`;

      geminiEl.textContent = data.gemini_configured ? "Configured" : "Missing key";
      geminiEl.className = `setting-val ${data.gemini_configured ? "ok" : "missing"}`;

      tavilyEl.textContent = data.tavily_configured ? "Configured" : "Missing key";
      tavilyEl.className = `setting-val ${data.tavily_configured ? "ok" : "missing"}`;

      if (data.gemini_configured && data.tavily_configured) {
        healthBadge.textContent = "Ready";
        healthBadge.className = "status-dot-label";
      } else {
        healthBadge.textContent = "Check .env";
        healthBadge.className = "status-dot-label warn";
      }
    } catch (_) {
      healthBadge.textContent = "Offline";
      healthBadge.className = "status-dot-label warn";
    }
  }

  function renderConversationList() {
    if (!state.conversations.length) {
      conversationListEl.innerHTML = `<div class="empty-history">No saved research sessions yet.</div>`;
      return;
    }

    conversationListEl.innerHTML = "";
    for (const conv of state.conversations) {
      const item = document.createElement("div");
      item.className = `conv-item${conv.id === state.activeConversationId ? " active" : ""}`;

      const meta = document.createElement("div");
      meta.className = "conv-meta";
      meta.innerHTML = `
        <div class="conv-title">${escapeHtml(conv.title)}</div>
        <div class="conv-date">${escapeHtml(formatTimestamp(conv.updated_at))} · ${conv.message_count || 0} msgs</div>
      `;
      meta.addEventListener("click", () => {
        selectConversation(conv.id);
        closeDrawers();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "conv-delete";
      delBtn.title = "Delete conversation";
      delBtn.setAttribute("aria-label", `Delete ${conv.title}`);
      delBtn.innerHTML = "&times;";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteConversation(conv.id);
      });

      item.appendChild(meta);
      item.appendChild(delBtn);
      conversationListEl.appendChild(item);
    }
  }

  async function refreshConversations() {
    const data = await apiJson("/api/conversations");
    state.conversations = data.conversations || [];
    renderConversationList();
  }

  async function createNewConversation() {
    hideError();
    const data = await apiJson("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "New Research" }),
    });
    const conv = data.conversation;
    state.activeConversationId = conv.id;
    state.activeMessages = [];
    state.activeSessionId = null;
    activeChatTitleEl.textContent = conv.title;
    activeChatMetaEl.textContent = "Evidence-driven autonomous research assistant";
    await refreshConversations();
    renderActiveChat();
    Research.renderSession(null);
    chatInput.focus();
  }

  async function selectConversation(conversationId) {
    hideError();
    const data = await apiJson(`/api/conversations/${encodeURIComponent(conversationId)}`);
    const conv = data.conversation;
    state.activeConversationId = conv.id;
    state.activeMessages = conv.messages || [];
    activeChatTitleEl.textContent = conv.title;
    activeChatMetaEl.textContent = `Updated ${formatTimestamp(conv.updated_at)}`;

    // Preload linked research sessions for messages in this conversation
    const sessionIds = [
      ...new Set(
        state.activeMessages
          .map((m) => m.research_session_id)
          .filter(Boolean)
      ),
    ];

    await Promise.all(
      sessionIds.map(async (sid) => {
        if (!state.sessionsById.has(sid)) {
          try {
            const res = await apiJson(`/api/research/${encodeURIComponent(sid)}`);
            state.sessionsById.set(sid, res.research_session);
          } catch (_) {
            // Non-fatal if session lookup fails
          }
        }
      })
    );

    const latestSid = sessionIds.length ? sessionIds[sessionIds.length - 1] : null;
    state.activeSessionId = latestSid;
    renderConversationList();
    renderActiveChat();
    Research.renderSession(latestSid ? state.sessionsById.get(latestSid) : null);
  }

  async function deleteConversation(conversationId) {
    try {
      await apiJson(`/api/conversations/${encodeURIComponent(conversationId)}`, {
        method: "DELETE",
      });
      if (state.activeConversationId === conversationId) {
        state.activeConversationId = null;
        state.activeMessages = [];
        state.activeSessionId = null;
        activeChatTitleEl.textContent = "New Research";
        Research.renderSession(null);
        renderActiveChat();
      }
      await refreshConversations();
    } catch (err) {
      showError(err.message);
    }
  }

  function renderActiveChat() {
    renderMessages(
      state.activeMessages,
      state.sessionsById,
      async (sessionId) => {
        await inspectSession(sessionId);
        if (window.innerWidth <= 1160) {
          inspectorPane.classList.add("open");
          mobileOverlay.classList.add("active");
        }
      },
      async (sessionId, sourceIndex) => {
        await inspectSession(sessionId);
        switchInspectorTab("sources");
        Research.focusSourceByIndex(sourceIndex);
        if (window.innerWidth <= 1160) {
          inspectorPane.classList.add("open");
          mobileOverlay.classList.add("active");
        }
      }
    );
  }

  async function inspectSession(sessionId) {
    if (!sessionId) return;
    let session = state.sessionsById.get(sessionId);
    if (!session) {
      const data = await apiJson(`/api/research/${encodeURIComponent(sessionId)}`);
      session = data.research_session;
      state.sessionsById.set(sessionId, session);
    }
    state.activeSessionId = sessionId;
    Research.renderSession(session);
  }

  async function submitQuestion(rawText) {
    const message = String(rawText || "").trim();
    if (!message || state.isBusy) return;

    hideError();
    setBusy(true);

    // Optimistically show user message immediately
    const tempUserMsg = {
      id: `temp-${Date.now()}`,
      role: "user",
      content: message,
      created_at: new Date().toISOString(),
    };
    state.activeMessages.push(tempUserMsg);
    renderActiveChat();
    chatInput.value = "";
    autoResizeTextarea(chatInput);

    const liveState = {
      plan: null,
      timeline: [],
      queries: [],
      unresolved_conflicts: [],
      knowledge_gaps: [],
      summary_notes: null,
    };
    Research.renderActivity(null);
    Research.renderLedger([]);
    Research.renderSources([]);

    try {
      const useStream = Boolean(streamToggle.checked);

      if (useStream) {
        Research.showLiveProgress("starting", "Initializing research session...", 0, 3);
        const response = await fetch("/api/chat", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
          },
          body: JSON.stringify({
            conversation_id: state.activeConversationId,
            message,
            stream: true,
          }),
        });

        if (!response.ok) {
          const errPayload = await response.json().catch(() => ({}));
          throw new Error(errPayload.error || `Request failed (${response.status})`);
        }

        let streamError = null;

        await Research.consumeSseResponse(response, (eventType, data) => {
          if (eventType === "connected" && data.conversation_id) {
            state.activeConversationId = data.conversation_id;
          } else if (eventType === "status") {
            Research.showLiveProgress(
              data.phase,
              data.message,
              data.iteration || 0,
              data.max_iterations || 3
            );
            liveState.timeline.push(data);
          } else if (eventType === "plan_ready") {
            liveState.plan = data;
            Research.renderActivity(liveState);
          } else if (eventType === "search_completed") {
            for (const q of data.queries_executed || []) {
              liveState.queries.push({ query: q });
            }
            Research.renderActivity(liveState);
            Research.renderSources(data.sources || []);
          } else if (eventType === "evidence_updated") {
            liveState.unresolved_conflicts = data.unresolved_conflicts || [];
            liveState.knowledge_gaps = data.knowledge_gaps || [];
            Research.renderActivity(liveState);
            Research.renderLedger(data.claims || []);
          } else if (eventType === "answer_ready") {
            state.activeConversationId = data.conversation_id;
            state.activeMessages.pop(); // replace optimistic message
            state.activeMessages.push(data.user_message, data.assistant_message);
            if (data.research_session) {
              state.sessionsById.set(data.research_session.id, data.research_session);
              state.activeSessionId = data.research_session.id;
              Research.renderSession(data.research_session);
            }
          } else if (eventType === "error") {
            streamError = data.message || "Research failed.";
          }
        });

        if (streamError) {
          throw new Error(streamError);
        }
      } else {
        Research.showLiveProgress("researching", "Running adaptive research...", 0, 3);
        const data = await apiJson("/api/chat", {
          method: "POST",
          body: JSON.stringify({
            conversation_id: state.activeConversationId,
            message,
            stream: false,
          }),
        });
        state.activeConversationId = data.conversation_id;
        state.activeMessages.pop();
        state.activeMessages.push(data.user_message, data.assistant_message);
        if (data.research_session) {
          state.sessionsById.set(data.research_session.id, data.research_session);
          state.activeSessionId = data.research_session.id;
          Research.renderSession(data.research_session);
        }
      }

      await refreshConversations();
      const activeConv = state.conversations.find((c) => c.id === state.activeConversationId);
      if (activeConv) {
        activeChatTitleEl.textContent = activeConv.title;
        activeChatMetaEl.textContent = `Updated ${formatTimestamp(activeConv.updated_at)}`;
      }
      renderActiveChat();
    } catch (err) {
      // Remove optimistic message on hard failure if it wasn't committed
      if (state.activeMessages.length && String(state.activeMessages[state.activeMessages.length - 1].id).startsWith("temp-")) {
        state.activeMessages.pop();
        renderActiveChat();
        chatInput.value = message;
        autoResizeTextarea(chatInput);
      }
      showError(err.message || "An unexpected error occurred.");
    } finally {
      Research.hideLiveProgress();
      setBusy(false);
      chatInput.focus();
    }
  }

  function wireEvents() {
    document.getElementById("newChatBtn").addEventListener("click", () => {
      createNewConversation();
      closeDrawers();
    });

    document.getElementById("dismissErrorBtn").addEventListener("click", hideError);

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchInspectorTab(btn.dataset.tab));
    });

    document.querySelectorAll(".suggestion-card").forEach((card) => {
      card.addEventListener("click", () => {
        const query = card.getAttribute("data-query");
        if (query) submitQuestion(query);
      });
    });

    chatInput.addEventListener("input", () => autoResizeTextarea(chatInput));
    chatInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        submitQuestion(chatInput.value);
      }
    });

    chatForm.addEventListener("submit", (e) => {
      e.preventDefault();
      submitQuestion(chatInput.value);
    });

    // Responsive drawers
    document.getElementById("openSidebarBtn").addEventListener("click", () => {
      sidebar.classList.add("open");
      mobileOverlay.classList.add("active");
    });
    document.getElementById("closeSidebarBtn").addEventListener("click", closeDrawers);

    document.getElementById("toggleInspectorBtn").addEventListener("click", () => {
      inspectorPane.classList.toggle("open");
      if (window.innerWidth <= 1160) {
        mobileOverlay.classList.toggle("active", inspectorPane.classList.contains("open"));
      }
    });
    document.getElementById("closeInspectorBtn").addEventListener("click", closeDrawers);
    mobileOverlay.addEventListener("click", closeDrawers);
  }

  async function init() {
    wireEvents();
    await Promise.all([loadHealth(), refreshConversations()]);
    if (state.conversations.length) {
      await selectConversation(state.conversations[0].id);
    } else {
      renderActiveChat();
    }
  }

  init();
})();
