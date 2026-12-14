/* Chat rendering, safe Markdown parsing, and inline citation linking for ATLAS. */

window.AtlasChat = (() => {
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    try {
      const parsed = new URL(String(url || "").trim());
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function formatTimestamp(isoString) {
    if (!isoString) return "";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return String(isoString);
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatInlineMarkdown(escapedText, sources) {
    let text = escapedText;

    // Inline code
    text = text.replace(/`([^`]+)`/g, "<code>$1</code>");

    // Markdown links [label](https://...)
    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      const valid = safeUrl(url);
      if (!valid) return label;
      return `<a href="${escapeHtml(valid)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });

    // Bold and italics
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");

    // Numeric citations [1], [2] -> interactive chips linked to collected sources
    text = text.replace(/\[(\d{1,2})\]/g, (match, numStr) => {
      const idx = Number(numStr);
      const src = Array.isArray(sources) ? sources[idx - 1] : null;
      if (src && safeUrl(src.url)) {
        const titleAttr = escapeHtml(`${src.title || src.domain || src.url}`);
        return `<a class="citation-chip" href="${escapeHtml(src.url)}" target="_blank" rel="noopener noreferrer" data-source-index="${idx}" title="${titleAttr}">[${idx}]</a>`;
      }
      return `<span class="citation-chip" data-source-index="${idx}">[${idx}]</span>`;
    });

    return text;
  }

  function renderMarkdown(rawText, sources = []) {
    const input = String(rawText || "").replace(/\r\n/g, "\n");
    const lines = input.split("\n");
    const htmlParts = [];
    let inCodeBlock = false;
    let codeLines = [];
    let listType = null;
    let paragraphLines = [];

    function flushParagraph() {
      if (!paragraphLines.length) return;
      const joined = paragraphLines.map((l) => formatInlineMarkdown(escapeHtml(l), sources)).join("<br />");
      htmlParts.push(`<p>${joined}</p>`);
      paragraphLines = [];
    }

    function flushList() {
      if (!listType) return;
      htmlParts.push(`</${listType}>`);
      listType = null;
    }

    for (const line of lines) {
      if (line.trim().startsWith("```")) {
        flushParagraph();
        flushList();
        if (inCodeBlock) {
          htmlParts.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
          inCodeBlock = false;
          codeLines = [];
        } else {
          inCodeBlock = true;
        }
        continue;
      }

      if (inCodeBlock) {
        codeLines.push(line);
        continue;
      }

      const trimmed = line.trim();
      if (!trimmed) {
        flushParagraph();
        flushList();
        continue;
      }

      const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (headingMatch) {
        flushParagraph();
        flushList();
        const level = Math.min(4, headingMatch[1].length);
        htmlParts.push(
          `<h${level}>${formatInlineMarkdown(escapeHtml(headingMatch[2]), sources)}</h${level}>`
        );
        continue;
      }

      const quoteMatch = trimmed.match(/^>\s?(.*)$/);
      if (quoteMatch) {
        flushParagraph();
        flushList();
        htmlParts.push(
          `<blockquote>${formatInlineMarkdown(escapeHtml(quoteMatch[1]), sources)}</blockquote>`
        );
        continue;
      }

      const ulMatch = trimmed.match(/^[-*]\s+(.+)$/);
      if (ulMatch) {
        flushParagraph();
        if (listType !== "ul") {
          flushList();
          listType = "ul";
          htmlParts.push("<ul>");
        }
        htmlParts.push(`<li>${formatInlineMarkdown(escapeHtml(ulMatch[1]), sources)}</li>`);
        continue;
      }

      const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
      if (olMatch) {
        flushParagraph();
        if (listType !== "ol") {
          flushList();
          listType = "ol";
          htmlParts.push("<ol>");
        }
        htmlParts.push(`<li>${formatInlineMarkdown(escapeHtml(olMatch[1]), sources)}</li>`);
        continue;
      }

      flushList();
      paragraphLines.push(line);
    }

    if (inCodeBlock && codeLines.length) {
      htmlParts.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
    }
    flushParagraph();
    flushList();

    return htmlParts.join("");
  }

  function renderMessages(messages, sessionMap, onInspectSession, onCitationClick) {
    const welcome = document.getElementById("welcomeScreen");
    const container = document.getElementById("messagesContainer");
    const scrollArea = document.getElementById("chatScroll");

    if (!messages || !messages.length) {
      welcome.classList.remove("hidden");
      container.classList.add("hidden");
      container.innerHTML = "";
      return;
    }

    welcome.classList.add("hidden");
    container.classList.remove("hidden");
    container.innerHTML = "";

    for (const msg of messages) {
      const card = document.createElement("article");
      card.className = `message-card ${msg.role === "user" ? "user" : "assistant"}`;

      const session = msg.research_session_id ? sessionMap.get(msg.research_session_id) : null;
      const sources = session ? session.sources || [] : [];

      const header = document.createElement("div");
      header.className = "message-header";
      header.innerHTML = `
        <span class="message-role">${msg.role === "user" ? "You" : "ATLAS Research Agent"}</span>
        <span>${escapeHtml(formatTimestamp(msg.created_at))}</span>
      `;
      card.appendChild(header);

      const body = document.createElement("div");
      body.className = "message-body";
      if (msg.role === "user") {
        body.innerHTML = `<p>${escapeHtml(msg.content).replace(/\n/g, "<br />")}</p>`;
      } else {
        body.innerHTML = renderMarkdown(msg.content, sources);
      }
      card.appendChild(body);

      if (msg.role === "assistant" && msg.research_session_id) {
        const footer = document.createElement("div");
        footer.className = "message-footer";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inspect-session-btn";

        if (session) {
          const claimCount = (session.evidence_ledger || []).length;
          const srcCount = (session.sources || []).length;
          btn.textContent =
            session.requires_search === false
              ? "Conversational Reply (No Search Needed)"
              : `Inspect Evidence (${claimCount} claims · ${srcCount} sources)`;
        } else {
          btn.textContent = "Inspect Research & Evidence";
        }

        btn.addEventListener("click", () => onInspectSession(msg.research_session_id));
        footer.appendChild(btn);
        card.appendChild(footer);
      }

      card.querySelectorAll(".citation-chip").forEach((chip) => {
        chip.addEventListener("click", () => {
          const idx = Number(chip.getAttribute("data-source-index"));
          if (msg.research_session_id && idx > 0) {
            onCitationClick(msg.research_session_id, idx);
          }
        });
      });

      container.appendChild(card);
    }

    scrollArea.scrollTop = scrollArea.scrollHeight;
  }

  function autoResizeTextarea(textarea) {
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 160)}px`;
  }

  return {
    escapeHtml,
    safeUrl,
    formatTimestamp,
    renderMessages,
    autoResizeTextarea,
  };
})();
