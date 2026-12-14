/* Research Activity, Evidence Ledger, Sources rendering, and SSE stream consumer. */

window.AtlasResearch = (() => {
  const { escapeHtml, safeUrl, formatTimestamp } = window.AtlasChat;

  function statusClass(status) {
    switch (status) {
      case "Supported":
        return "status-supported";
      case "Conflicting":
        return "status-conflicting";
      case "Insufficient evidence":
        return "status-insufficient";
      default:
        return "status-unverified";
    }
  }

  function showLiveProgress(phase, message, iteration, maxIterations) {
    const bar = document.getElementById("liveProgressBar");
    const phaseEl = document.getElementById("livePhaseBadge");
    const msgEl = document.getElementById("liveProgressMsg");
    const iterEl = document.getElementById("liveIterationBadge");

    bar.classList.remove("hidden");
    phaseEl.textContent = String(phase || "WORKING").toUpperCase();
    msgEl.textContent = message || "Processing...";
    iterEl.textContent = iteration > 0 ? `Round ${iteration}/${maxIterations || 3}` : "";
  }

  function hideLiveProgress() {
    document.getElementById("liveProgressBar").classList.add("hidden");
  }

  function renderActivity(state) {
    const emptyEl = document.getElementById("activityEmpty");
    const contentEl = document.getElementById("activityContent");

    if (!state || (!state.plan && !(state.timeline || []).length)) {
      emptyEl.classList.remove("hidden");
      contentEl.classList.add("hidden");
      contentEl.innerHTML = "";
      return;
    }

    emptyEl.classList.add("hidden");
    contentEl.classList.remove("hidden");
    const parts = [];

    if (state.plan) {
      const plan = state.plan;
      const modeBadge = plan.requires_search
        ? `<span class="status-badge status-supported">Web Search Enabled</span>`
        : `<span class="status-badge status-unverified">Direct Context</span>`;

      const tasksHtml = (plan.sub_tasks || []).length
        ? `<ul class="subtask-list">${plan.sub_tasks
            .map((t) => `<li>${escapeHtml(t.goal || t)}</li>`)
            .join("")}</ul>`
        : "";

      parts.push(`
        <div class="activity-card">
          <div class="activity-card-title">
            <span>Research Plan (${escapeHtml(plan.question_type || "analysis")})</span>
            ${modeBadge}
          </div>
          <div class="claim-note">${escapeHtml(plan.reasoning || "")}</div>
          ${tasksHtml}
        </div>
      `);
    }

    const queries = state.queries || [];
    if (queries.length) {
      parts.push(`
        <div class="activity-card">
          <div class="activity-card-title">
            <span>Executed Search Queries</span>
            <span class="mono">${queries.length}</span>
          </div>
          <div>
            ${queries
              .map(
                (q) =>
                  `<span class="query-pill">${escapeHtml(q.query || q)}</span>`
              )
              .join("")}
          </div>
        </div>
      `);
    }

    const conflicts = state.unresolved_conflicts || [];
    if (conflicts.length) {
      parts.push(`
        <div class="conflict-alert">
          <strong>Detected Conflicts:</strong>
          <ul class="subtask-list">
            ${conflicts.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}
          </ul>
        </div>
      `);
    }

    const gaps = state.knowledge_gaps || [];
    if (gaps.length) {
      parts.push(`
        <div class="activity-card">
          <div class="activity-card-title"><span>Remaining Gaps</span></div>
          <ul class="subtask-list">
            ${gaps.map((g) => `<li>${escapeHtml(g)}</li>`).join("")}
          </ul>
        </div>
      `);
    }

    if (state.summary_notes) {
      parts.push(`
        <div class="activity-card">
          <div class="activity-card-title"><span>Session Summary</span></div>
          <div class="claim-note">${escapeHtml(state.summary_notes)}</div>
        </div>
      `);
    }

    contentEl.innerHTML = parts.join("");
  }

  function renderMiniSources(list, label, labelClass) {
    if (!list || !list.length) return "";
    const items = list
      .map((src) => {
        const href = safeUrl(src.url);
        const titleHtml = href
          ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(src.title || src.domain || href)}</a>`
          : `<span>${escapeHtml(src.title || src.url || "Source")}</span>`;
        return `
          <div class="mini-source">
            ${titleHtml}
            <div class="mini-source-meta">${escapeHtml(src.domain || "")}${src.published_date ? ` · Published ${escapeHtml(src.published_date)}` : ""}</div>
            ${src.snippet ? `<div class="mini-source-snippet">${escapeHtml(src.snippet)}</div>` : ""}
          </div>
        `;
      })
      .join("");

    return `
      <div class="claim-sources-group">
        <div class="claim-group-label ${labelClass}">${escapeHtml(label)} (${list.length})</div>
        ${items}
      </div>
    `;
  }

  function renderLedger(claims) {
    const emptyEl = document.getElementById("ledgerEmpty");
    const contentEl = document.getElementById("ledgerContent");
    const badgeEl = document.getElementById("ledgerCountBadge");

    const list = Array.isArray(claims) ? claims : [];
    badgeEl.textContent = String(list.length);

    if (!list.length) {
      emptyEl.classList.remove("hidden");
      contentEl.classList.add("hidden");
      contentEl.innerHTML = "";
      return;
    }

    emptyEl.classList.add("hidden");
    contentEl.classList.remove("hidden");

    const counts = {
      Supported: 0,
      Conflicting: 0,
      "Insufficient evidence": 0,
      Unverified: 0,
    };
    for (const c of list) {
      counts[c.verification_status] = (counts[c.verification_status] || 0) + 1;
    }

    const summaryBar = `
      <div class="ledger-summary-bar">
        ${Object.entries(counts)
          .filter(([, count]) => count > 0)
          .map(
            ([status, count]) =>
              `<span class="status-badge ${statusClass(status)}">${escapeHtml(status)}: ${count}</span>`
          )
          .join("")}
      </div>
    `;

    const cards = list
      .map((claim) => {
        const supHtml = renderMiniSources(
          claim.supporting_sources,
          "Supporting Sources",
          "sup"
        );
        const conHtml = renderMiniSources(
          claim.contradicting_sources,
          "Contradicting Sources",
          "con"
        );
        const totalRefs =
          (claim.supporting_sources || []).length +
          (claim.contradicting_sources || []).length;

        return `
          <article class="claim-card">
            <div class="claim-top">
              <div class="claim-text">${escapeHtml(claim.claim_text)}</div>
              <span class="status-badge ${statusClass(claim.verification_status)}">${escapeHtml(claim.verification_status)}</span>
            </div>
            ${claim.analysis_note ? `<div class="claim-note">${escapeHtml(claim.analysis_note)}</div>` : ""}
            <details class="claim-details"${claim.verification_status === "Conflicting" ? " open" : ""}>
              <summary>Inspect evidence details (${totalRefs} source${totalRefs === 1 ? "" : "s"})</summary>
              ${supHtml}
              ${conHtml}
              ${!supHtml && !conHtml ? `<div class="claim-note" style="margin-top:8px;">No supporting or contradicting source URLs recorded.</div>` : ""}
              <div class="source-timestamps">Updated: ${escapeHtml(formatTimestamp(claim.updated_at || claim.created_at))}</div>
            </details>
          </article>
        `;
      })
      .join("");

    contentEl.innerHTML = summaryBar + cards;
  }

  function renderSources(sources) {
    const emptyEl = document.getElementById("sourcesEmpty");
    const contentEl = document.getElementById("sourcesContent");
    const badgeEl = document.getElementById("sourcesCountBadge");
    const pillEl = document.getElementById("inspectorCountPill");

    const list = Array.isArray(sources) ? sources : [];
    badgeEl.textContent = String(list.length);
    pillEl.textContent = String(list.length);

    if (!list.length) {
      emptyEl.classList.remove("hidden");
      contentEl.classList.add("hidden");
      contentEl.innerHTML = "";
      return;
    }

    emptyEl.classList.add("hidden");
    contentEl.classList.remove("hidden");

    contentEl.innerHTML = list
      .map((src, idx) => {
        const num = idx + 1;
        const href = safeUrl(src.url) || "#";
        const pubText = src.published_date ? `Published: ${src.published_date} · ` : "";
        return `
          <article class="source-card" id="source-card-${num}">
            <div class="source-head">
              <span class="source-index">[${num}]</span>
              <span class="source-domain">${escapeHtml(src.domain || "web")}</span>
            </div>
            <a class="source-title-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">
              ${escapeHtml(src.title || href)}
            </a>
            <a class="source-url" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">
              ${escapeHtml(href)}
            </a>
            ${src.snippet ? `<div class="source-snippet">${escapeHtml(src.snippet)}</div>` : ""}
            <div class="source-timestamps">
              ${escapeHtml(pubText)}Accessed: ${escapeHtml(formatTimestamp(src.accessed_at))}
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderSession(session) {
    if (!session) {
      renderActivity(null);
      renderLedger([]);
      renderSources([]);
      return;
    }

    renderActivity({
      plan: session.plan,
      timeline: session.timeline || [],
      queries: session.search_history || [],
      unresolved_conflicts: (session.evidence_ledger || [])
        .filter((c) => c.verification_status === "Conflicting")
        .map((c) => `${c.claim_text}: ${c.analysis_note}`),
      knowledge_gaps: [],
      summary_notes: session.summary_notes,
    });
    renderLedger(session.evidence_ledger || []);
    renderSources(session.sources || []);
  }

  function focusSourceByIndex(index) {
    const card = document.getElementById(`source-card-${index}`);
    if (!card) return;
    document.querySelectorAll(".source-card.highlight").forEach((el) => el.classList.remove("highlight"));
    card.classList.add("highlight");
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function consumeSseResponse(response, onEvent) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    function dispatchBlock(block) {
      const lines = block.split("\n");
      let eventName = "message";
      const dataLines = [];
      for (const line of lines) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) return;
      const rawData = dataLines.join("\n");
      let parsed = rawData;
      try {
        parsed = JSON.parse(rawData);
      } catch (_) {
        // Keep string fallback
      }
      onEvent(eventName, parsed);
    }

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

      let sepIndex;
      while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, sepIndex).trim();
        buffer = buffer.slice(sepIndex + 2);
        if (block) dispatchBlock(block);
      }
    }

    if (buffer.trim()) {
      dispatchBlock(buffer.trim());
    }
  }

  return {
    showLiveProgress,
    hideLiveProgress,
    renderActivity,
    renderLedger,
    renderSources,
    renderSession,
    focusSourceByIndex,
    consumeSseResponse,
  };
})();
