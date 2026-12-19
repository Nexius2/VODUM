// Monitoring > Now playing: "⋮" action menu on each playback card.
// The menu lives outside the polled HTMX content, so a refresh does not close it.
(() => {
  if (window.__vodumNowPlayingActions) return;
  window.__vodumNowPlayingActions = true;

  const ICONS = {
    item: '<path d="M4 5h16v11H4z M8 20h8 M12 16v4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    user: '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="10" r="3" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M6.5 18.2c1.2-2 3.2-3.2 5.5-3.2s4.3 1.2 5.5 3.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    refresh: '<path d="M4 12a8 8 0 1 0 2.4-5.7 M4 4v4.5h4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    info: '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 11v6 M12 7.5v.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    analyze: '<path d="M4 20 15 9 M14 4l1 2 2 1-2 1-1 2-1-2-2-1 2-1z M19 11l.7 1.3L21 13l-1.3.7L19 15l-.7-1.3L17 13l1.3-.7z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    stop: '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8"/><rect x="9" y="9" width="6" height="6" rx="1" fill="currentColor"/>',
  };

  let i18n = null;
  function t(key) {
    if (!i18n) {
      try { i18n = JSON.parse(document.getElementById("np-actions-i18n")?.textContent || "{}"); }
      catch { i18n = {}; }
    }
    return i18n[key] || key;
  }

  function csrf() {
    return document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  }

  let menu = null;
  let backdrop = null;
  let opener = null;

  function ensureMenu() {
    if (menu) return;
    backdrop = document.createElement("div");
    backdrop.className = "np-actions-backdrop";
    backdrop.hidden = true;
    backdrop.addEventListener("click", close);
    menu = document.createElement("div");
    menu.className = "np-actions-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = true;
    document.body.append(backdrop, menu);
  }

  function icon(name) {
    return `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
  }

  function item(tag, name, label, extra = {}) {
    const node = document.createElement(tag);
    node.className = "np-actions-item" + (extra.danger ? " is-danger" : "");
    node.setAttribute("role", "menuitem");
    node.innerHTML = icon(name);
    node.append(document.createTextNode(label));
    if (tag === "a") node.href = extra.href;
    else node.type = "button";
    if (extra.onclick) node.addEventListener("click", extra.onclick);
    return node;
  }

  function close() {
    if (!menu || menu.hidden) return;
    menu.hidden = true;
    backdrop.hidden = true;
    opener?.setAttribute("aria-expanded", "false");
    if (opener?.isConnected) opener.focus();
    opener = null;
  }

  function place(button) {
    if (window.matchMedia("(max-width: 639px)").matches) return;
    const rect = button.getBoundingClientRect();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    let left = rect.right - width;
    let top = rect.bottom + 6;
    if (top + height > window.innerHeight - 8) top = Math.max(8, rect.top - height - 6);
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }

  async function request(url, body, method = "POST") {
    const options = {method, credentials: "same-origin", headers: {"Accept": "application/json"}};
    if (method !== "GET") {
      options.headers["Content-Type"] = "application/json";
      options.headers["X-CSRF-Token"] = csrf();
      options.body = JSON.stringify(body || {});
    }
    const response = await fetch(url, options);
    let data = {};
    try { data = await response.json(); } catch { data = {}; }
    if (!response.ok || !data.ok) throw new Error(data.message || t("failed"));
    return data;
  }

  function refreshContent() {
    const content = document.getElementById("monitoring-content");
    if (content?.hasAttribute("hx-get") && window.htmx) window.htmx.trigger(content, "vodum:resume");
  }

  async function refreshMetadata(data) {
    close();
    window.vodumFlash?.("info", t("refresh_started"));
    try {
      await request(sessionUrl(data, "refresh"));
      window.vodumFlash?.("success", t("refresh_done"));
    } catch (error) {
      window.vodumFlash?.("error", error.message, 8000);
    }
  }

  function sessionUrl(data, action) {
    return `/api/monitoring/sessions/${encodeURIComponent(data.sessionId)}/${action}`;
  }

  async function analyzeMedia(data) {
    close();
    try {
      await request(sessionUrl(data, "analyze"));
      window.vodumFlash?.("success", t("analyze_done"));
    } catch (error) {
      window.vodumFlash?.("error", error.message, 8000);
    }
  }

  // Small themed dialog for details and the stop message (vodumConfirm has no field).
  let dialog = null;
  let dialogOpener = null;
  function openDialog(title, content, buttons) {
    if (!dialog) {
      dialog = document.createElement("div");
      dialog.className = "np-dialog";
      dialog.setAttribute("role", "dialog");
      dialog.setAttribute("aria-modal", "true");
      dialog.hidden = true;
      dialog.addEventListener("click", (event) => { if (event.target === dialog) closeDialog(); });
      document.body.append(dialog);
    }
    dialogOpener = opener || document.activeElement;
    const panel = document.createElement("div");
    panel.className = "np-dialog-panel";
    const head = document.createElement("h3");
    head.className = "np-dialog-title";
    head.textContent = title;
    const body = document.createElement("div");
    body.className = "np-dialog-body";
    body.append(...[].concat(content));
    const foot = document.createElement("div");
    foot.className = "np-dialog-actions";
    foot.append(...buttons);
    panel.append(head, body, foot);
    dialog.replaceChildren(panel);
    dialog.hidden = false;
    return body;
  }
  function closeDialog() {
    if (!dialog || dialog.hidden) return;
    dialog.hidden = true;
    if (dialogOpener?.isConnected) dialogOpener.focus();
    dialogOpener = null;
  }
  function dialogButton(label, kind, onclick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "np-dialog-button" + (kind ? ` is-${kind}` : "");
    button.textContent = label;
    button.addEventListener("click", onclick);
    return button;
  }
  function text(tag, value, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value;
    return node;
  }

  function streamLine(stream) {
    const parts = [stream.title || stream.codec || "?"];
    if (stream.title && stream.codec && !stream.title.toLowerCase().includes(stream.codec.toLowerCase())) parts.push(stream.codec);
    if (stream.language && !(stream.title || "").toLowerCase().includes(stream.language.toLowerCase())) parts.push(stream.language);
    if (stream.forced) parts.push(t("forced"));
    return parts.join(" · ");
  }

  async function showDetails(data) {
    close();
    const body = openDialog(data.title || t("details"), text("p", t("loading"), "np-dialog-muted"),
      [dialogButton(t("close"), "", closeDialog)]);
    try {
      const result = await request(sessionUrl(data, "details"), null, "GET");
      const blocks = (result.files || []).map((file) => {
        const block = document.createElement("dl");
        block.className = "np-details";
        const add = (label, values) => {
          if (!values.length) return;
          block.append(text("dt", label));
          const dd = document.createElement("dd");
          values.forEach((value) => dd.append(text("div", value)));
          block.append(dd);
        };
        add(t("file"), [file.file || "—"]);
        if (file.container) add(t("container"), [file.container]);
        add(t("video"), file.video.map(streamLine));
        add(t("audio"), file.audio.map(streamLine));
        add(t("subtitles"), file.subtitle.length ? file.subtitle.map(streamLine) : [t("none")]);
        return block;
      });
      if (!dialog.hidden) body.replaceChildren(...blocks);
    } catch (error) {
      if (!dialog.hidden) body.replaceChildren(text("p", error.message, "np-dialog-error"));
    }
  }

  function stopPlayback(data) {
    close();
    const field = document.createElement("textarea");
    field.className = "np-dialog-field";
    field.maxLength = 120;
    field.rows = 3;
    field.placeholder = t("stop_placeholder");
    const label = text("label", t("stop_reason"), "np-dialog-label");
    label.append(field);
    const confirm = dialogButton(t("stop_confirm"), "danger", async () => {
      confirm.disabled = true;
      field.disabled = true;
      try {
        await request(sessionUrl(data, "stop"), {reason: field.value.trim()});
        closeDialog();
        window.vodumFlash?.("success", t("stop_done"));
        refreshContent();
      } catch (error) {
        closeDialog();
        window.vodumFlash?.("error", error.message, 8000);
      }
    });
    openDialog(t("stop_title"), [text("p", t("stop_message").replace("{title}", data.title || "")), label],
      [dialogButton(t("cancel"), "", closeDialog), confirm]);
    field.focus();
  }

  function open(button) {
    ensureMenu();
    if (opener === button && !menu.hidden) return close();
    close();
    const data = {...button.dataset};
    const title = document.createElement("div");
    title.className = "np-actions-title";
    title.textContent = data.title || "";
    const items = [];
    if (data.historyUrl) items.push(item("a", "item", t("item_history"), {href: data.historyUrl}));
    if (data.userUrl) items.push(item("a", "user", t("user_history"), {href: data.userUrl}));
    if (data.canMedia === "1") {
      items.push(item("button", "info", t("details"), {onclick: () => showDetails(data)}));
      items.push(item("button", "refresh", t("refresh"), {onclick: () => refreshMetadata(data)}));
      if (data.provider === "plex") items.push(item("button", "analyze", t("analyze"), {onclick: () => analyzeMedia(data)}));
    }
    items.push(item("button", "stop", t("stop"), {danger: true, onclick: () => stopPlayback(data)}));
    const closeButton = document.createElement("button");
    closeButton.type = "button";
    closeButton.className = "np-actions-close";
    closeButton.textContent = t("close");
    closeButton.addEventListener("click", close);
    menu.replaceChildren(title, ...items, closeButton);
    opener = button;
    button.setAttribute("aria-expanded", "true");
    backdrop.hidden = false;
    menu.hidden = false;
    place(button);
    items[0]?.focus();
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-now-playing-actions]");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    open(button);
  });

  document.addEventListener("keydown", (event) => {
    if (dialog && !dialog.hidden && event.key === "Escape") {
      event.preventDefault();
      closeDialog();
      return;
    }
    if (!menu || menu.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const entries = Array.from(menu.querySelectorAll(".np-actions-item:not(:disabled)"));
    if (!entries.length) return;
    event.preventDefault();
    const index = entries.indexOf(document.activeElement);
    const step = event.key === "ArrowDown" ? 1 : -1;
    entries[(index + step + entries.length) % entries.length].focus();
  });

  window.addEventListener("resize", close);
  document.addEventListener("scroll", () => {
    if (!window.matchMedia("(max-width: 639px)").matches) close();
  }, {passive: true, capture: true});
  document.addEventListener("htmx:beforeRequest", (event) => {
    // Leaving Monitoring (boosted navigation) must not leave the menu open.
    if (event.detail?.elt?.id !== "monitoring-content") close();
  });
})();
