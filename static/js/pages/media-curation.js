// Media > Curation: media without poster, rating or match, and duplicates.
(() => {
  const root = document.getElementById("media-curation");
  if (!root || root.dataset.bound === "1") return;
  root.dataset.bound = "1";

  const config = JSON.parse(document.getElementById("cu-config").textContent);
  const i18n = config.i18n || {};
  const t = (key, values = {}) => Object.entries(values).reduce(
    (text, [name, value]) => text.split("{" + name + "}").join(String(value ?? "")),
    i18n["media_curation." + key] || key);
  const $ = (selector, scope = document) => scope.querySelector(selector);
  const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const hasTmdb = root.dataset.tmdb === "1";

  const state = {filter: config.issues[0] || "all", library: "", query: "", page: 1, pages: 1, items: [], selected: new Map(), busy: false};
  let editorOpenFor = null; // the media whose editor is open, while its values are read

  // ------------------------------------------------------------------ helpers
  async function api(path, payload) {
    let response;
    try {
      response = await fetch(path, {
        method: payload === undefined ? "GET" : "POST", credentials: "same-origin", cache: "no-store",
        headers: {"Accept": "application/json", "Content-Type": "application/json", "X-CSRF-Token": csrf()},
        ...(payload === undefined ? {} : {body: JSON.stringify(payload)}),
      });
    } catch (_) {
      throw new Error(t("request_failed"));
    }
    if (response.redirected) throw new Error(t("session_expired"));
    let data = {};
    try { data = await response.json(); } catch (_) { throw new Error(t("request_failed")); }
    if (!response.ok || !data.ok) throw new Error(data.message || t("request_failed"));
    return data;
  }

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const flash = (category, message, ms) => window.vodumFlash?.(category, message, ms);
  const itemKey = (item) => `${item.library_id}:${item.media_id}`;
  const itemPath = (item) => `/api/media-curation/items/${encodeURIComponent(item.library_id)}/${encodeURIComponent(item.media_id)}`;

  // Posters come from VODUM's cache only (cached=1), filled in the background: a page of
  // media must not wait for the server, which answers Plex image requests one per second.
  function posterUrl(item) {
    if (!item.server_id) return null;
    if (item.server_type === "plex") {
      return item.thumb ? `/api/monitoring/poster/${item.server_id}?path=${encodeURIComponent(item.thumb)}&cached=1` : null;
    }
    if (item.issues && item.issues.poster === "missing") return null;
    return `/api/monitoring/poster/${item.server_id}?item_id=${encodeURIComponent(item.media_id)}&w=240&cached=1`;
  }

  function posterNode(url, title) {
    const frame = el("div", {class: "cu-poster"});
    if (url) {
      const img = el("img", {src: url, alt: "", loading: "lazy", decoding: "async"});
      img.addEventListener("error", () => { img.remove(); frame.classList.add("is-empty"); });
      frame.append(img);
    } else {
      frame.classList.add("is-empty");
    }
    frame.append(el("span", {class: "cu-poster-fallback", "aria-hidden": "true", text: (title || "?").slice(0, 1).toUpperCase()}));
    return frame;
  }

  function issueBadges(issues) {
    return el("div", {class: "cu-badges"}, Object.keys(issues || {}).map((issue) =>
      el("span", {class: `cu-badge cu-badge-${issue}`, text: badgeText(issue, issues[issue])})));
  }

  function badgeText(issue, detail) {
    if (issue === "poster" && detail === "landscape") return t("badge.poster_landscape");
    if (issue === "duplicate" && detail === "versions") return t("badge.duplicate_versions");
    return t("badge." + issue);
  }

  function dateTime(value) {
    if (!value) return "—";
    if (typeof window.vodumFormatDateTime === "function") {
      try { return window.vodumFormatDateTime(value.replace(" ", "T") + "Z"); } catch (_) { /* plain value below */ }
    }
    return value;
  }

  // ------------------------------------------------------------------ status
  async function loadStatus() {
    try {
      const data = await api("/api/media-curation/status");
      renderStatus(data.task, data.libraries);
      renderJob(data.job);
      scheduleStatus();
      return data.task;
    } catch (_) {
      return null;
    }
  }

  let statusTimer = null;
  let job = null;
  let analysisRunning = false;
  function scheduleStatus() {
    window.clearTimeout(statusTimer);
    if (!analysisRunning && !jobActive(job)) return;
    statusTimer = window.setTimeout(loadStatus, jobActive(job) ? 3000 : 5000);
  }

  function renderStatus(task, libraries) {
    const target = $("#cu-analysis-state");
    const running = task && (task.status === "running" || task.status === "queued" || task.queued_count > 0);
    const analyzed = (libraries || []).map((row) => row.analyzed_at).filter(Boolean).sort();
    const failedRows = (libraries || []).filter((row) => row.state === "error");
    const failed = failedRows.length;
    const failures = $("#cu-failures");
    if (libraries) {
      failures.replaceChildren(...failedRows.map((row) => el("li", {},
        el("strong", {}, `${row.server_name} / ${row.name}`), `: ${row.error_text || t("error.unexpected", {error: "?"})}`)));
      failures.hidden = running || !failed;
    }
    if (!task) target.textContent = t("task_missing");
    else if (!task.enabled) target.textContent = t("task_disabled");
    else if (running) target.textContent = t("analysis_running");
    else if (!analyzed.length) target.textContent = t("analysis_never");
    else target.textContent = t("analysis_last", {date: dateTime(analyzed[analyzed.length - 1])}) + (failed ? " · " + t("analysis_failures", {count: failed}) : "");
    // Plex posters are checked a little at each analysis (Plex allows one request per second).
    const posters = (libraries || []).filter((row) => row.posters_total && row.posters_checked < row.posters_total);
    if (posters.length && task && task.enabled && !running) {
      const checked = posters.reduce((sum, row) => sum + row.posters_checked, 0);
      const total = posters.reduce((sum, row) => sum + row.posters_total, 0);
      target.textContent += " · " + t("posters_progress", {checked, total});
    }
    $("#cu-analyze").disabled = !task || !task.enabled || running;
    if (analysisRunning && !running && libraries) loadItems();
    analysisRunning = Boolean(running);
    scheduleStatus();
  }

  $("#cu-analyze").addEventListener("click", async () => {
    try {
      const data = await api("/api/media-curation/analyze", {});
      flash("success", t("analysis_requested"));
      renderStatus(data.task, null);
      loadStatus();
    } catch (error) {
      flash("error", error.message);
    }
  });

  // ------------------------------------------------------------------ list
  async function loadItems() {
    const grid = $("#cu-grid");
    grid.setAttribute("aria-busy", "true");
    updateSelection();
    try {
      if (state.filter === "ignored") {
        const [ignored, counts] = await Promise.all([
          api(`/api/media-curation/ignored?library=${encodeURIComponent(state.library)}`),
          api(`/api/media-curation/items?library=${encodeURIComponent(state.library)}&q=${encodeURIComponent(state.query)}&page=1`),
        ]);
        renderCounts(counts.counts);
        const query = state.query.toLocaleLowerCase();
        state.items = ignored.items.filter((item) => !query || String(item.title).toLocaleLowerCase().includes(query));
        state.pages = 1;
        state.total = state.items.length;
        renderIgnored();
      } else {
        const issue = state.filter === "all" ? "" : state.filter;
        const data = await api(`/api/media-curation/items?library=${encodeURIComponent(state.library)}&q=${encodeURIComponent(state.query)}&issue=${encodeURIComponent(issue)}&page=${state.page}`);
        state.items = data.items;
        state.pages = data.pages;
        state.total = data.total;
        state.page = data.page;
        renderCounts(data.counts);
        renderItems();
      }
    } catch (error) {
      grid.replaceChildren();
      showEmpty(error.message);
    } finally {
      grid.setAttribute("aria-busy", "false");
    }
  }

  function renderCounts(counts) {
    for (const node of $$("[data-count]")) node.textContent = String(counts?.[node.dataset.count] ?? 0);
  }

  function showEmpty(message) {
    const empty = $("#cu-empty");
    empty.textContent = message;
    empty.hidden = !message;
  }

  function renderItems() {
    const grid = $("#cu-grid");
    grid.replaceChildren(...state.items.map(card));
    showEmpty(state.items.length ? "" : t(state.filter === "all" ? "empty_all" : "empty_filter"));
    $("#cu-bulk").hidden = !state.items.length;
    $("#cu-pages").hidden = state.pages <= 1;
    $("#cu-page-label").textContent = t("page_of", {page: state.page, pages: state.pages});
    $("#cu-prev").disabled = state.page <= 1;
    $("#cu-next").disabled = state.page >= state.pages;
  }

  function card(item) {
    const key = itemKey(item);
    const check = el("input", {type: "checkbox", class: "cu-card-check", "data-key": itemKey(item), "aria-label": t("select_media", {title: item.title})});
    check.checked = state.selected.has(key);
    check.addEventListener("click", (event) => event.stopPropagation());
    check.addEventListener("change", () => {
      if (check.checked) state.selected.set(key, item); else state.selected.delete(key);
      updateSelection();
    });
    const open = el("button", {type: "button", class: "cu-card-open", "aria-label": t("open_media", {title: item.title}), onclick: () => openDrawer(item)},
      posterNode(posterUrl(item), item.title),
      el("span", {class: "cu-card-title", text: item.title}),
      el("span", {class: "cu-card-meta", text: [item.year, item.library_name].filter(Boolean).join(" · ")}));
    return el("article", {class: "cu-card", "data-key": key}, check, open, issueBadges(item.issues));
  }

  function renderIgnored() {
    const grid = $("#cu-grid");
    $("#cu-bulk").hidden = true;
    $("#cu-pages").hidden = true;
    grid.replaceChildren(...state.items.map((item) => el("article", {class: "cu-card is-ignored"},
      el("div", {class: "cu-card-open"},
        posterNode(posterUrl({...item, issues: {}}), item.title),
        el("span", {class: "cu-card-title", text: item.title}),
        el("span", {class: "cu-card-meta", text: [item.year, item.library_name].filter(Boolean).join(" · ")}),
        el("span", {class: "cu-card-meta", text: t("ignored_on", {date: dateTime(item.ignored_at)})})),
      el("button", {type: "button", class: "cu-button cu-card-action", text: t("restore"), onclick: async (event) => {
        const button = event.currentTarget;
        setBusy(button, true);
        try {
          await api(`${itemPath(item)}/restore`, {});
          flash("success", t("restored", {title: item.title}));
          loadItems();
        } catch (error) {
          setBusy(button, false);
          flash("error", error.message);
        }
      }}))));
    showEmpty(state.items.length ? "" : t("empty_ignored"));
  }

  function updateSelection() {
    const count = state.selected.size;
    $("#cu-selected-count").textContent = count ? t("selected", {count}) : "";
    $$("[data-bulk]").forEach((button) => { button.disabled = !count || state.busy; });
    const every = $("#cu-select-every");
    const everything = count > 0 && count >= (state.total || 0);
    every.textContent = everything ? t("unselect_all") : t("select_all", {count: state.total || 0});
    every.hidden = state.filter === "ignored" || !state.total;
    every.disabled = state.busy;
    const all = $("#cu-select-all");
    all.checked = count > 0 && state.items.every((item) => state.selected.has(itemKey(item)));
    all.indeterminate = count > 0 && !all.checked;
  }

  $("#cu-select-all").addEventListener("change", (event) => {
    for (const item of state.items) {
      if (event.target.checked) state.selected.set(itemKey(item), item); else state.selected.delete(itemKey(item));
    }
    $$(".cu-card-check").forEach((check) => { check.checked = event.target.checked; });
    updateSelection();
  });

  $("#cu-select-every").addEventListener("click", async () => {
    const button = $("#cu-select-every");
    if (state.selected.size && state.selected.size >= (state.total || 0)) {
      state.selected.clear();
    } else {
      button.disabled = true;
      try {
        const issue = state.filter === "all" ? "" : state.filter;
        const data = await api(`/api/media-curation/selection?library=${encodeURIComponent(state.library)}&q=${encodeURIComponent(state.query)}&issue=${encodeURIComponent(issue)}`);
        state.selected.clear();
        for (const item of data.items) state.selected.set(itemKey(item), item);
      } catch (error) {
        flash("error", error.message);
      } finally {
        button.disabled = false;
      }
    }
    $$(".cu-card-check").forEach((check) => { check.checked = state.selected.has(check.dataset.key); });
    updateSelection();
  });

  // A new filter, library or search starts a new selection; changing page keeps it.
  function resetSelection() {
    state.selected.clear();
  }

  $$("[data-filter]").forEach((button) => button.addEventListener("click", () => {
    resetSelection();
    state.filter = button.dataset.filter;
    state.page = 1;
    $$("[data-filter]").forEach((other) => other.setAttribute("aria-pressed", other === button ? "true" : "false"));
    loadItems();
  }));
  $("#cu-library").addEventListener("change", (event) => { resetSelection(); state.library = event.target.value; state.page = 1; loadItems(); });
  let searchTimer = null;
  $("#cu-search").addEventListener("input", (event) => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => { resetSelection(); state.query = event.target.value.trim(); state.page = 1; loadItems(); }, 300);
  });
  $("#cu-prev").addEventListener("click", () => { if (state.page > 1) { state.page -= 1; loadItems(); } });
  $("#cu-next").addEventListener("click", () => { if (state.page < state.pages) { state.page += 1; loadItems(); } });

  // ------------------------------------------------------------------ bulk
  // Corrections and refreshes run in a server task (they continue when the page is left);
  // ignoring only writes to VODUM, so it stays here.

  function jobActive(value) {
    return Boolean(value && ["queued", "running", "cancelling"].includes(value.state));
  }

  const JOB_RESULT_DELAY = 20000;
  const resultTimer = {id: null, job: null};

  function renderJob(next) {
    const wasActive = jobActive(job);
    job = next || null;
    const active = jobActive(job);
    const progress = $("#cu-progress");
    const cancel = $("#cu-job-cancel");
    progress.hidden = !active;
    cancel.hidden = !active;
    if (active) {
      const label = job.state === "cancelling" ? t("job_cancelling")
        : job.waiting && !job.done ? t("job_waiting", {total: job.total})
        : t(`job_running.${job.action}`, {done: job.done, total: job.total});
      $("#cu-progress-text").textContent = label;
      $("#cu-progress-fill").style.width = `${job.total ? Math.round(job.done / job.total * 100) : 0}%`;
      cancel.disabled = job.state === "cancelling";
    }
    const result = $("#cu-job-result");
    result.hidden = !job || active;
    if (job && !active) {
      const values = {corrected: job.corrected, failed: job.failed, done: job.done, total: job.total};
      $("#cu-job-result-text").textContent = t(`job_result.${job.state === "cancelled" ? "cancelled" : job.action}`, values);
      // The summary closes by itself after a while, as if "Close" had been clicked.
      if (resultTimer.job !== job.id) {
        clearTimeout(resultTimer.id);
        resultTimer.job = job.id;
        resultTimer.id = setTimeout(dismissJob, JOB_RESULT_DELAY);
      }
    }
    state.busy = active;
    updateSelection();
    if (wasActive && !active) {
      loadItems();
    }
  }

  $$("[data-bulk]").forEach((button) => button.addEventListener("click", async () => {
    const action = button.dataset.bulk;
    const items = [...state.selected.values()];
    if (!items.length || state.busy) return;
    if (action === "auto" || action === "ignore") {
      const confirmed = await window.vodumConfirm?.({
        title: t(`bulk.${action}.title`), message: t(`bulk.${action}.message`, {count: items.length}),
        confirmLabel: t(`bulk.${action}.confirm`), danger: false,
      });
      if (!confirmed) return;
    }
    if (action !== "ignore") {
      try {
        const data = await api("/api/media-curation/jobs", {
          action, items: items.map((item) => ({library_id: item.library_id, media_id: item.media_id})),
        });
        state.selected.clear();
        $$(".cu-card input[type=checkbox]").forEach((check) => { check.checked = false; });
        renderJob(data.job);
        flash("success", t("job_started"));
        scheduleStatus();
      } catch (error) {
        flash("error", error.message);
      }
      return;
    }
    state.busy = true;
    updateSelection();
    try {
      const data = await api("/api/media-curation/ignore", {
        items: items.map((item) => ({library_id: item.library_id, media_id: item.media_id})),
      });
      const failed = items.length - data.ignored;
      flash(failed ? "error" : "success", t("bulk_done", {total: data.ignored, failed}), 8000);
      state.selected.clear();
    } catch (error) {
      flash("error", error.message);
    } finally {
      state.busy = false;
    }
    loadItems();
  }));

  $("#cu-job-cancel").addEventListener("click", async () => {
    if (!job) return;
    try {
      renderJob((await api(`/api/media-curation/jobs/${job.id}/cancel`, {})).job);
    } catch (error) {
      flash("error", error.message);
    }
  });
  async function dismissJob() {
    clearTimeout(resultTimer.id);
    if (!job || jobActive(job)) return;
    try {
      renderJob((await api(`/api/media-curation/jobs/${job.id}/dismiss`, {})).job);
    } catch (error) {
      flash("error", error.message);
    }
  }
  $("#cu-job-dismiss").addEventListener("click", dismissJob);

  // ------------------------------------------------------------------ drawer
  const drawer = $("#cu-drawer");
  const backdrop = $("#cu-drawer-backdrop");
  let drawerItem = null, opener = null;

  function closeDrawer() {
    editorOpenFor = null;
    drawer.hidden = true;
    backdrop.hidden = true;
    document.body.classList.remove("cu-drawer-open");
    drawerItem = null;
    opener?.focus?.();
  }
  $("#cu-drawer-close").addEventListener("click", closeDrawer);
  backdrop.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !drawer.hidden && $("#vodum-confirm-modal")?.classList.contains("hidden") !== false) closeDrawer();
  });

  // A media of the list already carries what the panel shows (detail): it opens at once.
  // After a correction, the panel reads the media again (refetch).
  async function openDrawer(item, {refetch = false} = {}) {
    opener = document.activeElement;
    drawerItem = item;
    $("#cu-drawer-title").textContent = item.title;
    const body = $("#cu-drawer-body");
    const ready = item.detail && !refetch;
    if (ready) renderDrawer(item, {display_language: item.display_language});
    else body.replaceChildren(el("p", {class: "cu-muted", text: t("loading")}));
    drawer.hidden = false;
    backdrop.hidden = false;
    document.body.classList.add("cu-drawer-open");
    $("#cu-drawer-close").focus();
    if (ready) return;
    try {
      const data = await api(itemPath(item));
      if (drawerItem !== item) return;
      renderDrawer(data.item, data.library);
    } catch (error) {
      body.replaceChildren(el("p", {class: "cu-error", text: error.message}));
    }
  }

  // A successful fix takes the media out of the list at once: that is the confirmation.
  // Its other problems, if any, show again with the next filter or page.
  function afterFix(item, data, message, fixed = true) {
    if (!fixed) {
      flash("error", message, 8000);
      openDrawer({...item, issues: data.result?.issues || item.issues}, {refetch: true});
      return;
    }
    flash("success", message);
    closeDrawer();
    removeCard(item);
  }

  // A correction can take several seconds: the button turns and the media card dims meanwhile.
  function setBusy(button, busy, item) {
    if (button) {
      button.disabled = busy;
      button.classList.toggle("is-busy", busy);
      button.setAttribute("aria-busy", busy ? "true" : "false");
    }
    if (item) {
      const card = $(`.cu-card[data-key="${CSS.escape(itemKey(item))}"]`);
      if (card) card.classList.toggle("is-busy", busy);
      $("#cu-drawer")?.setAttribute("aria-busy", busy ? "true" : "false");
    }
  }

  function removeCard(item) {
    const key = itemKey(item);
    state.items = state.items.filter((other) => itemKey(other) !== key);
    state.selected.delete(key);
    const card = $(`.cu-card[data-key="${CSS.escape(key)}"]`);
    if (card) {
      card.classList.add("is-leaving");
      window.setTimeout(() => card.remove(), 250);
    }
    if (!state.items.length) window.setTimeout(loadItems, 300);
    else refreshCounts();
    updateSelection();
  }

  async function refreshCounts() {
    try {
      const issue = state.filter === "all" || state.filter === "ignored" ? "" : state.filter;
      const data = await api(`/api/media-curation/items?library=${encodeURIComponent(state.library)}&q=${encodeURIComponent(state.query)}&issue=${encodeURIComponent(issue)}&page=1`);
      renderCounts(data.counts);
    } catch (_) {
      // The counts are refreshed again with the next list load.
    }
  }

  function section(title, ...content) {
    return el("section", {class: "cu-section"}, el("h3", {text: title}), ...content);
  }

  function renderDrawer(item, library) {
    editorOpenFor = null;
    const body = $("#cu-drawer-body");
    const language = library?.display_language ? (config.languages[library.display_language] || library.display_language) : null;
    const ids = [["TMDb", item.tmdb], ["IMDb", item.imdb], ["TVDB", item.tvdb]].filter(([, value]) => value);
    const head = el("div", {class: "cu-drawer-summary"},
      posterNode(posterUrl(item), item.title),
      el("dl", {class: "cu-facts"},
        el("dt", {text: t("fact.library")}), el("dd", {text: `${item.server_name} / ${item.library_name}`}),
        el("dt", {text: t("fact.year")}), el("dd", {text: item.year || "—"}),
        el("dt", {text: t("fact.type")}), el("dd", {text: t("type." + item.media_type)}),
        el("dt", {text: t("fact.rating")}), el("dd", {text: item.content_rating || "—"}),
        el("dt", {text: t("fact.language")}), el("dd", {text: language || t("language_not_set")}),
        el("dt", {text: t("fact.ids")}), el("dd", {text: ids.length ? ids.map(([name, value]) => `${name} ${value}`).join(" · ") : "—"})),
      issueBadges(item.issues));
    const actions = el("div", {class: "cu-drawer-actions"},
      el("button", {type: "button", class: "cu-button cu-button-primary", text: t("fix_auto"), onclick: (event) => runAction(event, item, "auto")}),
      el("button", {type: "button", class: "cu-button", text: t("refresh"), onclick: (event) => runAction(event, item, "refresh")}),
      item.ignored
        ? el("button", {type: "button", class: "cu-button", text: t("restore"), onclick: (event) => runAction(event, item, "restore")})
        : el("button", {type: "button", class: "cu-button", text: t("ignore_media"), onclick: (event) => runAction(event, item, "ignore")}),
      el("button", {type: "button", class: "cu-button", text: t("edit.open"), onclick: () => openEditor(item, library)}),
      el("button", {type: "button", class: "cu-button cu-button-danger", text: t("delete.button"), onclick: (event) => deleteMedia(event, item)}));
    const parts = [head, actions];
    const files = item.data?.files || [];
    if (item.issues.match) parts.push(matchSection(item));
    if (item.issues.poster) parts.push(posterSection(item));
    if (item.issues.rating) parts.push(ratingSection(item));
    if (item.issues.duplicate) parts.push(duplicateSection(item, files));
    if (files.length && !item.issues.duplicate) {
      parts.push(section(t("files"), el("ul", {class: "cu-files"}, files.map((file) => el("li", {text: file})))));
    }
    body.replaceChildren(...parts);
  }

  async function runAction(event, item, action) {
    const button = event.currentTarget;
    setBusy(button, true, item);
    try {
      const data = await api(`${itemPath(item)}/${action}`, {});
      if (action === "ignore") {
        flash("success", t("ignored_done", {title: item.title}));
        closeDrawer();
        loadItems();
      } else if (action === "restore") {
        flash("success", t("restored", {title: item.title}));
        closeDrawer();
        loadItems();
      } else if (action === "auto") {
        const outcomes = Object.entries(data.outcomes || {});
        const done = outcomes.filter(([, outcome]) => outcome.state === "done").map(([issue]) => t("issue." + issue));
        afterFix(item, data, done.length ? t("auto_done", {fixes: done.join(", ")}) : t("auto_nothing"), done.length > 0);
      } else {
        // A refresh only asks the server to reload: the media stays until it is checked again.
        flash("success", t("refresh_done"));
        openDrawer({...item, issues: data.result?.issues || item.issues}, {refetch: true});
      }
    } catch (error) {
      flash("error", error.message, 8000);
    } finally {
      setBusy(button, false, item);
    }
  }

  // Without a match and without an id in the name, servers and TMDb have nothing to propose.
  function matchFirst(item) {
    const ids = item.search?.ids || {};
    if (!item.issues.match || Object.keys(ids).length) return null;
    return el("p", {class: "cu-note", text: t("match_first")});
  }

  // Posters
  function posterSection(item, onApplied) {
    const list = el("div", {class: "cu-candidates"});
    const load = el("button", {type: "button", class: "cu-button", text: t("poster_search"), onclick: async () => {
      load.disabled = true;
      list.replaceChildren(el("p", {class: "cu-muted", text: t("loading")}));
      try {
        const data = await api(`${itemPath(item)}/posters`);
        if (!data.candidates.length) { list.replaceChildren(el("p", {class: "cu-muted", text: t("poster_none")})); return; }
        list.replaceChildren(...data.candidates.map((candidate) => el("button", {
          type: "button", class: "cu-candidate" + (candidate.selected ? " is-selected" : ""),
          title: [candidate.source, candidate.language, candidate.width && candidate.height ? `${candidate.width}×${candidate.height}` : ""].filter(Boolean).join(" · "),
          onclick: (event) => applyPoster(event, item, candidate, onApplied),
        }, posterNode(candidate.preview, item.title), el("span", {class: "cu-candidate-meta", text: [candidate.source, (candidate.language || "").toUpperCase()].filter(Boolean).join(" · ")}))));
      } catch (error) {
        list.replaceChildren(el("p", {class: "cu-error", text: error.message}));
      } finally {
        load.disabled = false;
      }
    }});
    const hint = onApplied ? t("edit.poster_hint") : item.issues.poster === "landscape" ? t("poster_landscape_hint") : t("poster_missing_hint");
    return section(onApplied ? t("edit.poster") : t("issue.poster"), el("p", {class: "cu-muted", text: hint + (hasTmdb ? "" : " " + t("poster_tmdb_hint"))}),
      matchFirst(item), load, list);
  }

  async function applyPoster(event, item, candidate, onApplied) {
    const button = event.currentTarget;
    const confirmed = await window.vodumConfirm?.({title: t("poster_apply_title"), message: t("poster_apply_message", {title: item.title}), confirmLabel: t("apply"), danger: false});
    if (!confirmed) return;
    setBusy(button, true, item);
    try {
      const data = await api(`${itemPath(item)}/posters`, {id: candidate.id});
      setBusy(button, false, item);
      if (onApplied) onApplied(data, candidate);
      else afterFix(item, data, t("poster_applied"));
    } catch (error) {
      flash("error", error.message, 8000);
      setBusy(button, false, item);
    }
  }

  // ------------------------------------------------------------------ editor
  // Like the editors of Plex and Jellyfin: only the changed fields are written, and locked.
  const EDIT_FIELDS = [
    ["title", "input"], ["sort_title", "input"], ["original_title", "input"], ["year", "input", {inputmode: "numeric", maxlength: "4"}],
    ["release_date", "date"], ["content_rating", "input", {maxlength: "40"}], ["studio", "input"], ["genres", "input"],
    ["tagline", "input"], ["summary", "textarea"],
  ];
  const EDIT_IDS = [["tmdb", "TMDb"], ["imdb", "IMDb"], ["tvdb", "TVDB"]];

  async function openEditor(item, library) {
    const body = $("#cu-drawer-body");
    const back = el("button", {type: "button", class: "cu-button", text: t("edit.cancel"), onclick: () => renderDrawer(item, library)});
    // The copy kept by the analysis shows at once, read-only. The form becomes editable once
    // the server's current values are read, since only the fields that differ from them are saved.
    const snapshot = editorSnapshot(item);
    const request = api(`${itemPath(item)}/metadata`);
    if (!snapshot) {
      body.replaceChildren(el("div", {class: "cu-drawer-actions"}, back), el("p", {class: "cu-muted", text: t("loading")}));
      editorOpenFor = item;
      let data;
      try {
        data = await request;
      } catch (error) {
        if (editorOpenFor === item) body.replaceChildren(el("div", {class: "cu-drawer-actions"}, back), el("p", {class: "cu-error", text: error.message}));
        return;
      }
      if (editorOpenFor === item) renderEditor(item, library, back, data.values || {}, data.ids_editable, false);
      return;
    }
    const form = renderEditor(item, library, back, snapshot, item.server_type === "jellyfin", true);
    try {
      const data = await request;
      if (editorOpenFor === item) form.unlock(data.values || {});
    } catch (error) {
      if (editorOpenFor === item) form.fail(error.message);
    }
  }


  function editorSnapshot(item) {
    const meta = item.data?.meta;
    if (!meta) return null;
    return {
      title: item.title || "", original_title: item.original_title || "", year: item.year ? String(item.year) : "",
      content_rating: item.content_rating || "", tmdb: item.tmdb || "", imdb: item.imdb || "", tvdb: item.tvdb || "",
      sort_title: meta.sort_title || "", release_date: meta.release_date || "", summary: meta.summary || "",
      tagline: meta.tagline || "", studio: meta.studio || "", genres: meta.genres || [],
    };
  }

  function renderEditor(item, library, back, shown, idsEditable, reading) {
    const body = $("#cu-drawer-body");
    editorOpenFor = item;
    // The values saving compares with: the server's, never the stored copy.
    const values = reading ? {} : shown;
    const inputs = {};
    const text = (source, name) => name === "genres" ? (source.genres || []).join(", ") : (source[name] || "");
    const field = (name, kind, extra = {}, label = t("edit.field." + name)) => {
      const value = text(shown, name);
      const input = kind === "textarea"
        ? el("textarea", {rows: "6", maxlength: "10000"}, value)
        : el("input", {type: kind === "date" ? "date" : "text", value, maxlength: "300", ...extra});
      input.readOnly = reading;
      inputs[name] = input;
      return el("label", {class: "cu-edit-field" + (kind === "textarea" ? " is-wide" : "")}, el("span", {text: label}), input);
    };
    const form = el("form", {class: "cu-edit-form", onsubmit: (event) => saveEditor(event, item, library, values, inputs)},
      ...EDIT_FIELDS.map(([name, kind, extra]) => field(name, kind, extra)),
      ...(idsEditable ? EDIT_IDS.map(([name, label]) => field(name, "input", {maxlength: "14"}, label)) : []),
      ...(reading ? [el("p", {class: "cu-muted is-wide cu-edit-reading", text: t("edit.reading")})] : []),
      el("p", {class: "cu-muted is-wide", text: t("edit.locked_hint") + (idsEditable ? "" : " " + t("edit.ids_plex_hint"))}),
      el("div", {class: "cu-drawer-actions is-wide"},
        el("button", {type: "submit", class: "cu-button cu-button-primary", text: t("edit.save"), disabled: reading}), back));
    const poster = posterSection(item, (result) => {
      flash("success", t("poster_applied"));
      if (result.result) Object.assign(item, {issues: result.result.issues || item.issues});
    });
    body.replaceChildren(section(t("edit.title"), form), poster);
    inputs.title.focus();
    return {
      unlock(live) {
        Object.assign(values, live);
        for (const [name, input] of Object.entries(inputs)) {
          input.value = text(live, name);
          input.readOnly = false;
        }
        form.querySelector(".cu-edit-reading")?.remove();
        form.querySelector("[type=submit]").disabled = false;
      },
      fail(message) {
        form.querySelector(".cu-edit-reading")?.replaceWith(el("p", {class: "cu-error is-wide", text: message}));
      },
    };
  }

  async function saveEditor(event, item, library, values, inputs) {
    event.preventDefault();
    const button = event.submitter || event.currentTarget.querySelector("[type=submit]");
    const changed = {};
    for (const [name, input] of Object.entries(inputs)) {
      const value = input.value.trim();
      const before = name === "genres" ? (values.genres || []).join(", ") : (values[name] || "");
      if (value !== before) changed[name] = name === "genres" ? value.split(",").map((g) => g.trim()).filter(Boolean) : value;
    }
    if (!Object.keys(changed).length) { flash("success", t("edit.nothing")); return; }
    setBusy(button, true, item);
    try {
      const data = await api(`${itemPath(item)}/metadata`, {values: changed});
      setBusy(button, false, item);
      const issues = data.result?.issues || {};
      if (!Object.keys(issues).length) {
        afterFix(item, data, t("edit.saved"));
        return;
      }
      flash("success", t("edit.saved"));
      const updated = {...item, issues, title: data.result.title || item.title, content_rating: data.result.content_rating};
      Object.assign(values, Object.fromEntries(Object.entries(changed).map(([k, v]) => [k, v])));
      renderDrawer(updated, library);
    } catch (error) {
      setBusy(button, false, item);
      flash("error", error.message, 8000);
    }
  }

  async function deleteMedia(event, item) {
    const button = event.currentTarget;
    // Plex deletes only when the server allows it: say so before asking to confirm.
    setBusy(button, true, item);
    try {
      const check = await api(`${itemPath(item)}/delete`);
      setBusy(button, false, item);
      if (!check.can_delete) { flash("error", t("delete.plex_disabled"), 10000); return; }
    } catch (error) {
      setBusy(button, false, item);
      flash("error", error.message, 8000);
      return;
    }
    const confirmed = await window.vodumConfirm?.({title: t("delete.confirm_title"), message: t("delete.confirm_message", {title: item.title}),
      confirmLabel: t("delete.button"), danger: true});
    if (!confirmed) return;
    setBusy(button, true, item);
    try {
      await api(`${itemPath(item)}/delete`, {confirm: true});
      flash("success", t("delete.done", {title: item.title}));
      closeDrawer();
      removeCard(item);
    } catch (error) {
      setBusy(button, false, item);
      flash("error", error.message, 8000);
    }
  }

  // Matches
  function matchSection(item) {
    const defaults = item.search || {};
    const title = el("input", {type: "text", value: defaults.title || item.title || "", maxlength: "200", "aria-label": t("match_title")});
    const year = el("input", {type: "text", value: defaults.year || item.year || "", inputmode: "numeric", maxlength: "4", class: "cu-year", "aria-label": t("match_year")});
    const list = el("div", {class: "cu-matches"});
    const search = async (event) => {
      event?.preventDefault();
      list.replaceChildren(el("p", {class: "cu-muted", text: t("loading")}));
      try {
        const query = `title=${encodeURIComponent(title.value.trim())}&year=${encodeURIComponent(year.value.trim())}`;
        const data = await api(`${itemPath(item)}/matches?${query}`);
        if (!data.candidates.length) { list.replaceChildren(el("p", {class: "cu-muted", text: t("match_none")})); return; }
        list.replaceChildren(...data.candidates.map((candidate) => el("article", {class: "cu-match"},
          posterNode(candidate.preview, candidate.name),
          el("div", {class: "cu-match-text"},
            el("strong", {text: candidate.name + (candidate.year ? ` (${candidate.year})` : "")}),
            el("span", {class: "cu-muted", text: [candidate.source, candidate.score !== null && candidate.score !== undefined ? t("match_score", {score: candidate.score}) : ""].filter(Boolean).join(" · ")}),
            candidate.summary ? el("p", {text: candidate.summary}) : null),
          el("button", {type: "button", class: "cu-button", text: t("match_choose"), onclick: (clickEvent) => applyMatch(clickEvent, item, candidate, title.value.trim(), year.value.trim())}))));
      } catch (error) {
        list.replaceChildren(el("p", {class: "cu-error", text: error.message}));
      }
    };
    const form = el("form", {class: "cu-match-form", onsubmit: search},
      el("label", {}, el("span", {text: t("match_title")}), title),
      el("label", {}, el("span", {text: t("match_year")}), year),
      el("button", {type: "submit", class: "cu-button", text: t("match_search")}));
    // Proposals are searched at once: the administrator only has to pick one.
    window.setTimeout(search, 0);
    return section(t("issue.match"), el("p", {class: "cu-muted", text: t("match_hint")}), form, list);
  }

  async function applyMatch(event, item, candidate, title, year) {
    const button = event.currentTarget;
    const confirmed = await window.vodumConfirm?.({title: t("match_apply_title"), message: t("match_apply_message", {title: item.title, match: candidate.name}), confirmLabel: t("apply"), danger: false});
    if (!confirmed) return;
    setBusy(button, true, item);
    try {
      const data = await api(`${itemPath(item)}/matches`, {id: candidate.id, title, year});
      setBusy(button, false, item);
      afterFix(item, data, t("match_applied"));
      if (data.locked) flash("error", t("match_locked"), 12000);
    } catch (error) {
      flash("error", error.message, 8000);
      setBusy(button, false, item);
    }
  }

  // Content rating
  function ratingSection(item) {
    const input = el("input", {type: "text", maxlength: "40", placeholder: t("rating_placeholder"), "aria-label": t("rating_value")});
    const suggestions = el("div", {class: "cu-chips"});
    const apply = el("button", {type: "button", class: "cu-button cu-button-primary", text: t("apply"), onclick: async () => {
      if (!input.value.trim()) { input.focus(); return; }
      setBusy(apply, true, item);
      try {
        const data = await api(`${itemPath(item)}/rating`, {value: input.value.trim()});
        afterFix(item, data, t("rating_applied", {value: input.value.trim()}));
      } catch (error) {
        flash("error", error.message, 8000);
      } finally {
        setBusy(apply, false, item);
      }
    }});
    if (hasTmdb) {
      suggestions.append(el("span", {class: "cu-muted", text: t("loading")}));
      api(`${itemPath(item)}/rating`).then((data) => {
        suggestions.replaceChildren(...(data.suggestions.length ? data.suggestions.map((suggestion) => el("button", {
          type: "button", class: "cu-chip", text: `${suggestion.value} · ${suggestion.country}`,
          onclick: () => { input.value = suggestion.value; input.focus(); },
        })) : [el("span", {class: "cu-muted", text: t("rating_none")})]));
        if (data.suggestions.length && !input.value) input.value = data.suggestions[0].value;
      }).catch((error) => suggestions.replaceChildren(el("span", {class: "cu-error", text: error.message})));
    } else {
      suggestions.append(el("span", {class: "cu-muted", text: t("rating_tmdb_hint")}));
    }
    return section(t("issue.rating"), el("p", {class: "cu-muted", text: t("rating_hint")}), matchFirst(item), suggestions,
      el("div", {class: "cu-inline"}, input, apply));
  }

  // Duplicates
  function duplicateSection(item, files) {
    const parts = [];
    if (item.issues.duplicate === "versions") {
      parts.push(el("p", {class: "cu-muted", text: t("duplicate_versions_hint", {count: item.data?.versions || files.length})}));
    } else {
      parts.push(el("p", {class: "cu-muted", text: t("duplicate_items_hint")}));
    }
    parts.push(el("h4", {text: t("duplicate_this")}), el("ul", {class: "cu-files"}, (files.length ? files : ["—"]).map((file) => el("li", {text: file}))));
    for (const other of item.duplicates || []) {
      parts.push(el("h4", {}, el("button", {type: "button", class: "cu-link-button", text: other.title + (other.year ? ` (${other.year})` : ""),
        onclick: () => openDrawer({library_id: item.library_id, media_id: other.media_id, title: other.title})})),
        el("ul", {class: "cu-files"}, (other.files.length ? other.files : ["—"]).map((file) => el("li", {text: file}))));
    }
    parts.push(el("p", {class: "cu-muted", text: t("duplicate_action_hint")}));
    return section(t("issue.duplicate"), ...parts);
  }

  // ------------------------------------------------------------------ settings
  $$("[data-auto]").forEach((input) => input.addEventListener("change", async () => {
    input.disabled = true;
    try {
      await api("/api/media-curation/settings", {[input.dataset.auto]: input.checked});
      flash("success", t(input.checked ? "auto_enabled" : "auto_disabled"));
    } catch (error) {
      input.checked = !input.checked;
      flash("error", error.message);
    } finally {
      input.disabled = false;
    }
  }));


  loadStatus();
  loadItems();
})();
