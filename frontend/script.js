/**
 * Quote Generator with History - Client Script
 *
 * Flow:
 *  - Page load -> GET /api/history -> render saved quotes & latest quote (or empty state).
 *  - Click "New quote" -> POST /api/quotes/new -> Flask fetches & saves -> update UI.
 *  - All external quote text is inserted exclusively via textContent (never innerHTML).
 */

(function () {
  "use strict";

  const THEME_STORAGE_KEY = "quote-app-theme";

  // DOM elements
  const themeToggleBtn = document.getElementById("theme-toggle");
  const themeLabel = themeToggleBtn.querySelector(".theme-label");

  const errorBanner = document.getElementById("error-banner");
  const errorMessageEl = document.getElementById("error-message");
  const retryBtn = document.getElementById("retry-btn");

  const emptyStateEl = document.getElementById("empty-state");
  const quoteFigureEl = document.getElementById("quote-figure");
  const quoteTextEl = document.getElementById("quote-text");
  const quoteAuthorEl = document.getElementById("quote-author");
  const quoteTimeEl = document.getElementById("quote-time");
  const duplicateBadgeEl = document.getElementById("duplicate-badge");

  const newQuoteBtn = document.getElementById("new-quote-btn");
  const copyQuoteBtn = document.getElementById("copy-quote-btn");
  const copyLabelEl = document.getElementById("copy-label");

  const historyCountEl = document.getElementById("history-count");
  const historyEmptyEl = document.getElementById("history-empty");
  const historyListEl = document.getElementById("history-list");
  const srAnnouncerEl = document.getElementById("sr-announcer");

  // Application state
  let currentQuote = null;
  let historyItems = [];
  let isFetching = false;
  let lastFailedAction = "new-quote";
  let copyResetTimer = null;

  // -------------------------------------------------------------------------
  // Theme handling
  // -------------------------------------------------------------------------
  function applyTheme(theme) {
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    const isDark = resolved === "dark";
    themeToggleBtn.setAttribute("aria-pressed", String(isDark));
    themeToggleBtn.setAttribute(
      "aria-label",
      isDark ? "Switch to light theme" : "Switch to dark theme"
    );
    themeLabel.textContent = isDark ? "Light" : "Dark";

    try {
      localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch (e) {
      /* Ignore storage quota or privacy-mode errors */
    }
  }

  function initTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current);
  }

  themeToggleBtn.addEventListener("click", function () {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });

  // -------------------------------------------------------------------------
  // Formatting helpers
  // -------------------------------------------------------------------------
  function formatRelativeTime(isoString) {
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return "";
    }

    const diffSeconds = Math.floor((Date.now() - parsed.getTime()) / 1000);
    if (diffSeconds < 45) {
      return "just now";
    }
    const diffMinutes = Math.floor(diffSeconds / 60);
    if (diffMinutes < 60) {
      return diffMinutes === 1 ? "1 minute ago" : diffMinutes + " minutes ago";
    }
    const diffHours = Math.floor(diffMinutes / 60);
    if (diffHours < 24) {
      return diffHours === 1 ? "1 hour ago" : diffHours + " hours ago";
    }
    const diffDays = Math.floor(diffHours / 24);
    if (diffDays < 30) {
      return diffDays === 1 ? "1 day ago" : diffDays + " days ago";
    }
    return parsed.toLocaleDateString();
  }

  function formatFullLocalTime(isoString) {
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return "";
    }
    return parsed.toLocaleString();
  }

  function announce(message) {
    srAnnouncerEl.textContent = "";
    window.requestAnimationFrame(function () {
      srAnnouncerEl.textContent = message;
    });
  }

  // -------------------------------------------------------------------------
  // UI rendering (strictly using textContent for all dynamic text)
  // -------------------------------------------------------------------------
  function showError(message, actionName) {
    lastFailedAction = actionName || "new-quote";
    errorMessageEl.textContent = message;
    errorBanner.hidden = false;
    announce("Error: " + message);
  }

  function clearError() {
    errorBanner.hidden = true;
    errorMessageEl.textContent = "";
  }

  function renderMainQuote(quote, options) {
    const opts = options || {};
    currentQuote = quote || null;

    if (!currentQuote) {
      emptyStateEl.hidden = false;
      quoteFigureEl.hidden = true;
      duplicateBadgeEl.hidden = true;
      copyQuoteBtn.disabled = true;
      return;
    }

    emptyStateEl.hidden = true;
    quoteFigureEl.hidden = false;
    copyQuoteBtn.disabled = false;

    quoteTextEl.textContent = currentQuote.text;
    quoteAuthorEl.textContent = currentQuote.author;
    quoteTimeEl.textContent = formatRelativeTime(currentQuote.fetched_at);
    quoteTimeEl.title = formatFullLocalTime(currentQuote.fetched_at);

    duplicateBadgeEl.hidden = !opts.duplicate;

    // Trigger subtle entrance animation
    quoteFigureEl.classList.remove("is-entering");
    void quoteFigureEl.offsetWidth;
    quoteFigureEl.classList.add("is-entering");

    if (opts.announceText) {
      announce(opts.announceText);
    }
  }

  function renderHistory(history, totalCount) {
    historyItems = Array.isArray(history) ? history : [];
    const total = typeof totalCount === "number" ? totalCount : historyItems.length;

    if (total === 0) {
      historyCountEl.textContent = "0 saved";
      historyEmptyEl.hidden = false;
    } else if (total <= historyItems.length) {
      historyCountEl.textContent = total === 1 ? "1 saved" : total + " saved";
      historyEmptyEl.hidden = true;
    } else {
      historyCountEl.textContent =
        "Last " + historyItems.length + " of " + total + " saved";
      historyEmptyEl.hidden = true;
    }

    historyListEl.textContent = "";

    historyItems.forEach(function (item) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-item-btn";
      if (currentQuote && currentQuote.id === item.id) {
        btn.classList.add("is-active");
      }

      const textP = document.createElement("p");
      textP.className = "history-item-text";
      textP.textContent = item.text;

      const metaDiv = document.createElement("div");
      metaDiv.className = "history-item-meta";

      const authorSpan = document.createElement("span");
      authorSpan.className = "history-item-author";
      authorSpan.textContent = item.author;

      const timeSpan = document.createElement("span");
      timeSpan.className = "history-item-time";
      timeSpan.textContent = formatRelativeTime(item.fetched_at);
      timeSpan.title = formatFullLocalTime(item.fetched_at);

      metaDiv.appendChild(authorSpan);
      metaDiv.appendChild(timeSpan);
      btn.appendChild(textP);
      btn.appendChild(metaDiv);

      btn.addEventListener("click", function () {
        clearError();
        renderMainQuote(item, {
          duplicate: false,
          announceText: "Showing saved quote by " + item.author,
        });
        updateActiveHistoryHighlight();
      });

      li.appendChild(btn);
      historyListEl.appendChild(li);
    });
  }

  function updateActiveHistoryHighlight() {
    const buttons = historyListEl.querySelectorAll(".history-item-btn");
    buttons.forEach(function (btn, idx) {
      const item = historyItems[idx];
      if (item && currentQuote && item.id === currentQuote.id) {
        btn.classList.add("is-active");
      } else {
        btn.classList.remove("is-active");
      }
    });
  }

  function setFetchingState(loading) {
    isFetching = loading;
    newQuoteBtn.disabled = loading;
    retryBtn.disabled = loading;
    newQuoteBtn.textContent = loading ? "Fetching..." : "New quote";
  }

  // -------------------------------------------------------------------------
  // API calls
  // -------------------------------------------------------------------------
  async function loadInitialHistory() {
    try {
      const response = await fetch("/api/history", {
        method: "GET",
        headers: { Accept: "application/json" },
      });

      const data = await response.json().catch(function () {
        return null;
      });

      if (!response.ok || !data) {
        const msg =
          (data && data.message) ||
          "Could not load your saved quote history right now.";
        showError(msg, "history");
        renderMainQuote(null);
        renderHistory([], 0);
        return;
      }

      clearError();
      const history = Array.isArray(data.history) ? data.history : [];
      const latest = history.length > 0 ? history[0] : null;
      renderMainQuote(latest);
      renderHistory(history, data.total_count);
    } catch (err) {
      showError(
        "Unable to connect to the application server. Please make sure the backend is running and try again.",
        "history"
      );
      renderMainQuote(null);
      renderHistory([], 0);
    }
  }

  async function requestNewQuote() {
    if (isFetching) {
      return;
    }

    setFetchingState(true);
    clearError();

    try {
      const response = await fetch("/api/quotes/new", {
        method: "POST",
        headers: { Accept: "application/json" },
      });

      const data = await response.json().catch(function () {
        return null;
      });

      if (!response.ok || !data || !data.quote) {
        const msg =
          (data && data.message) ||
          "We could not reach the quote service right now. Please try again in a moment.";
        showError(msg, "new-quote");
        return;
      }

      renderMainQuote(data.quote, {
        duplicate: Boolean(data.duplicate),
        announceText: data.duplicate
          ? "Quote by " + data.quote.author + " is already in your history."
          : "New quote by " + data.quote.author + ": " + data.quote.text,
      });
      renderHistory(data.history, data.total_count);
    } catch (err) {
      showError(
        "Unable to connect to the application server. Please make sure the backend is running and try again.",
        "new-quote"
      );
    } finally {
      setFetchingState(false);
    }
  }

  // -------------------------------------------------------------------------
  // Copy quote
  // -------------------------------------------------------------------------
  async function copyCurrentQuote() {
    if (!currentQuote) {
      return;
    }

    const formatted = '"' + currentQuote.text + '" — ' + currentQuote.author;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(formatted);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = formatted;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "absolute";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }

      copyLabelEl.textContent = "Copied!";
      announce("Quote copied to clipboard.");
      if (copyResetTimer) {
        window.clearTimeout(copyResetTimer);
      }
      copyResetTimer = window.setTimeout(function () {
        copyLabelEl.textContent = "Copy quote";
      }, 3000);
    } catch (err) {
      showError("Could not copy the quote to your clipboard.", "copy");
    }
  }

  // -------------------------------------------------------------------------
  // Event wiring & boot
  // -------------------------------------------------------------------------
  newQuoteBtn.addEventListener("click", requestNewQuote);
  copyQuoteBtn.addEventListener("click", copyCurrentQuote);
  retryBtn.addEventListener("click", function () {
    if (lastFailedAction === "history") {
      loadInitialHistory();
    } else {
      requestNewQuote();
    }
  });

  initTheme();
  loadInitialHistory();
})();
