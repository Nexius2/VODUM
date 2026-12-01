// ===========================================================
// VODUM Front-End JS
// Gestion onglets, auto-refresh intelligent, actions AJAX
// + compat HTMX (Monitoring tabs)
// ===========================================================

// Artwork is also injected by HTMX, so handle failures at document level.
// This prevents broken-image icons or alt text from shifting a media card.

// ------------ MOBILE MENU ---------------------------------

function initMobileMenu() {
  const menu = document.getElementById("mobileMenu");
  const openBtn = document.getElementById("mobileMenuOpen");
  const closeBtn = document.getElementById("mobileMenuClose");
  const backdrop = document.getElementById("mobileMenuBackdrop");
  const mobileNav = document.getElementById("mobileMenuNav");
  const desktopNav = document.querySelector("#desktopSidebar nav");

  if (!menu || !openBtn || !closeBtn || !backdrop || !mobileNav || !desktopNav) return;

  if (menu.dataset.bound) return;
  menu.dataset.bound = "1";
  mobileNav.innerHTML = desktopNav.innerHTML;
  const dockButton = document.getElementById("adminDockMenu");
  const triggers = [openBtn, dockButton].filter(Boolean);
  const dialog = menu.querySelector('[role="dialog"]');
  const mobile = window.matchMedia("(max-width: 767px)");
  let previousFocus;
  let previousOverflow;

  function closeMenu() {
    if (menu.classList.contains("hidden")) return;
    menu.classList.add("hidden");
    document.body.style.overflow = previousOverflow;
    triggers.forEach(button => button.setAttribute("aria-expanded", "false"));
    previousFocus?.focus();
  }

  function openMenu() {
    if (!menu.classList.contains("hidden")) return closeMenu();
    previousFocus = document.activeElement;
    previousOverflow = document.body.style.overflow;
    menu.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    triggers.forEach(button => button.setAttribute("aria-expanded", "true"));
    closeBtn.focus();
  }

  triggers.forEach(button => button.addEventListener("click", openMenu));
  closeBtn.addEventListener("click", closeMenu);
  backdrop.addEventListener("click", closeMenu);
  // Mobile only: a group title expands or collapses its sub-items instead of opening
  // a page, so the menu stays open until a final page is chosen.
  mobileNav.querySelectorAll(".vodum-nav-group").forEach(group => {
    group.setAttribute("role", "button");
    group.setAttribute("data-no-navigation-loader", "");
    group.addEventListener("click", (event) => {
      event.preventDefault();
      const section = group.closest(".vodum-nav-section");
      const items = section?.querySelector(".vodum-nav-items");
      if (!section || !items) return;
      const open = items.hidden;
      items.hidden = !open;
      section.classList.toggle("is-open", open);
      group.setAttribute("aria-expanded", open ? "true" : "false");
    });
    group.addEventListener("keydown", (event) => {
      if (event.key === " ") { event.preventDefault(); group.click(); }
    });
  });
  mobileNav.querySelectorAll("a:not(.vodum-nav-group)").forEach(link => link.addEventListener("click", closeMenu));
  mobile.addEventListener("change", () => { if (!mobile.matches) closeMenu(); });
  document.addEventListener("keydown", (event) => {
    if (menu.classList.contains("hidden")) return;
    if (event.key === "Escape") closeMenu();
    if (event.key !== "Tab") return;
    const items = [...dialog.querySelectorAll('a[href], button:not([disabled])')].filter(el => el.getClientRects().length);
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first?.focus();
    }
  });
}

document.addEventListener("DOMContentLoaded", initMobileMenu);



document.addEventListener("load", (event) => {
  const image = event.target;
  if (image instanceof HTMLImageElement && image.classList.contains("js-quote-artwork")) {
    image.classList.remove("opacity-0");
  }
}, true);

document.addEventListener("error", (event) => {
  const image = event.target;
  if (image instanceof HTMLImageElement && image.classList.contains("js-artwork-image")) {
    const fragment = image.closest("[data-now-playing-fragment]");
    if (fragment) fragment.dataset.artworkFailed = "1";
    image.remove();
  }
}, true);

function reconcileQuoteArtwork() {
  document.querySelectorAll(".js-quote-artwork").forEach((image) => {
    if (!image.complete) return;
    if (image.naturalWidth > 0) {
      image.classList.remove("opacity-0");
    } else {
      const fragment = image.closest("[data-now-playing-fragment]");
      if (fragment) fragment.dataset.artworkFailed = "1";
      image.remove();
    }
  });
}
document.addEventListener("DOMContentLoaded", reconcileQuoteArtwork);
document.addEventListener("htmx:afterSwap", reconcileQuoteArtwork);


window.__vodumDebounceSubmit = window.__vodumDebounceSubmit || (() => {
  let timer = null;
  return (form) => {
    if (!form) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => form.submit(), 500);
  };
})();

function initUserNotificationOrder() {
  const checkbox = document.getElementById("use_global_notifications_order_cb");
  const layer = document.getElementById("user_notif_order_layer");
  const list = document.getElementById("user-notif-order-list");
  const hidden = document.getElementById("user_notifications_order_hidden");
  if (!checkbox || !layer || !list || !hidden || list.dataset.vodumBound === "1") return;
  list.dataset.vodumBound = "1";

  function updateHidden() {
    const items = Array.from(list.querySelectorAll("li[data-channel]"));
    hidden.value = items.map((item) => item.dataset.channel).filter(Boolean).join(",");
  }

  function moveItem(item, direction) {
    if (!item) return;
    if (direction === "up" && item.previousElementSibling) {
      list.insertBefore(item, item.previousElementSibling);
    }
    if (direction === "down" && item.nextElementSibling) {
      list.insertBefore(item.nextElementSibling, item);
    }
    updateHidden();
  }

  function syncLayerState() {
    layer.classList.toggle("opacity-50", checkbox.checked);
    layer.classList.toggle("pointer-events-none", checkbox.checked);
  }

  list.addEventListener("click", (event) => {
    const item = event.target.closest("li[data-channel]");
    if (!item) return;
    if (event.target.closest(".order-up")) moveItem(item, "up");
    if (event.target.closest(".order-down")) moveItem(item, "down");
  });

  checkbox.addEventListener("change", syncLayerState);
  updateHidden();
  syncLayerState();
}

document.addEventListener("DOMContentLoaded", initUserNotificationOrder);
document.addEventListener("htmx:load", initUserNotificationOrder);
// ------------ UTILITAIRES ---------------------------------

async function apiGet(url) {
  const response = await fetch(url, { cache: "no-cache" });

  const contentType = response.headers.get("content-type") || "";
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`GET ${url} -> HTTP ${response.status}\n${text}`);
  }
  if (!contentType.includes("application/json")) {
    const text = await response.text().catch(() => "");
    throw new Error(`GET ${url} -> Expected JSON, got ${contentType}\n${text}`);
  }
  return response.json();
}

async function apiPost(url, body = {}) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });

  const contentType = response.headers.get("content-type") || "";
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`POST ${url} -> HTTP ${response.status}\n${text}`);
  }
  if (!contentType.includes("application/json")) {
    const text = await response.text().catch(() => "");
    throw new Error(`POST ${url} -> Expected JSON, got ${contentType}\n${text}`);
  }
  return response.json();
}

function qs(sel) { return document.querySelector(sel); }
function qsa(sel) { return document.querySelectorAll(sel); }

function htmlEscape(str) {
  return String(str ?? "").replace(/[&<>"']/g, (m) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[m]));
}

function vodumParseDate(value) {
  if (!value) return null;

  const raw = String(value).trim();
  if (!raw || raw === "-" || raw === "—") return null;

  if (/^\d+$/.test(raw)) {
    let ts = Number(raw);
    if (ts > 1000000000000) {
      ts = Math.floor(ts / 1000);
    }
    return new Date(ts * 1000);
  }

  if (raw.endsWith("Z") || /[+-]\d{2}:\d{2}$/.test(raw)) {
    return new Date(raw);
  }

  return new Date(raw.replace(" ", "T") + "Z");
}

function vodumFormatDateTime(value, mode = "datetime") {
  const date = vodumParseDate(value);
  if (!date || Number.isNaN(date.getTime())) {
    return value || "-";
  }

  if (mode === "date_or_time") {
    const today = new Date();
    const sameDay = date.getFullYear() === today.getFullYear()
      && date.getMonth() === today.getMonth() && date.getDate() === today.getDate();
    return sameDay
      ? date.toLocaleTimeString(undefined, {hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"})
      : date.toLocaleDateString(undefined, {year: "numeric", month: "2-digit", day: "2-digit"});
  }

  if (mode === "short") {
    return date.toLocaleString(undefined, {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit"
    });
  }

  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
}

function vodumRefreshBrowserDateTimes(root = document) {
  root.querySelectorAll("[data-vodum-datetime]").forEach((el) => {
    const value = el.dataset.vodumDatetime;
    const mode = el.dataset.vodumDatetimeMode || "datetime";
    el.textContent = vodumFormatDateTime(value, mode);
    if (mode === "date_or_time") el.title = vodumFormatDateTime(value);
  });
}

window.vodumParseDate = vodumParseDate;
window.vodumFormatDateTime = vodumFormatDateTime;
window.vodumRefreshBrowserDateTimes = vodumRefreshBrowserDateTimes;

// ------------ ONGLET ACTIF (pages legacy avec .tab/.tab-content) --------

function activateTab(tabName) {
  if (!tabName) return;

  const tabEl = document.getElementById(`tab-${tabName}`);
  const viewEl = document.getElementById(`view-${tabName}`);

  // Si pas d’onglets sur cette page, on sort (évite crash)
  if (!tabEl || !viewEl) return;

  document.querySelectorAll(".tab").forEach(t => t?.classList?.remove("active"));
  document.querySelectorAll(".tab-content").forEach(v => v?.classList?.add("hidden"));

  tabEl.classList.add("active");
  viewEl.classList.remove("hidden");

  localStorage.setItem("vodum_active_tab", tabName);
}

function initTabs() {
  const tabs = qsa(".tab");
  const views = qsa(".tab-content");

  // Si la page n'a pas le système d'onglets, ne rien faire.
  if (!tabs.length || !views.length) return;

  tabs.forEach(tab => {
    tab.addEventListener("click", () => {
      const name = tab.dataset.tab;
      if (!name) return;
      activateTab(name);
    });
  });

  const saved = localStorage.getItem("vodum_active_tab");
  if (saved && qs(`#tab-${saved}`) && qs(`#view-${saved}`)) {
    activateTab(saved);
    return;
  }

  if (qs("#tab-users") && qs("#view-users")) {
    activateTab("users");
    return;
  }

  const first = tabs[0]?.dataset?.tab;
  if (first && qs(`#tab-${first}`) && qs(`#view-${first}`)) {
    activateTab(first);
  }
}

// ------------ AUTO-REFRESH INTELLIGENT (pages legacy) -------------------

let refreshIntervals = {
  users: 15000,
  servers: 15000,
  libraries: 30000,
  tasks: 5000,
  logs: 8000
};

async function refreshActiveTab() {
  const active = localStorage.getItem("vodum_active_tab");
  if (!active) return;

  // Si la vue n’existe pas sur cette page → stop
  if (!document.getElementById(`view-${active}`)) return;

  try {
    switch (active) {
      case "users":      await refreshUsers(); break;
      case "servers":    await refreshServers(); break;
      case "libraries":  await refreshLibraries(); break;
      case "tasks":      await refreshTasks(); break;
      case "logs":       await refreshLogs(); break;
    }
  } catch (e) {
    console.error("[vodum] refresh failed:", e);
  }

  const delay = refreshIntervals[active] ?? 15000;
  setTimeout(refreshActiveTab, delay);
}

// ------------ RENDUS (legacy tables) ------------------------------------

async function refreshUsers() {
  const tbody = qs("#users-table-body");
  if (!tbody) return;

  const data = await apiGet("/api/users");
  tbody.innerHTML = data.map(u => `
    <tr>
      <td>${htmlEscape(u.title || u.username)}</td>
      <td>${htmlEscape(u.email || "")}</td>
      <td>${Number(u.libraries_count ?? 0)}</td>
      <td>${Number(u.servers_count ?? 0)}</td>
      <td>${htmlEscape(u.status ?? "")}</td>
    </tr>
  `).join("");
}

async function refreshServers() {
  const tbody = qs("#servers-table-body");
  if (!tbody) return;

  const data = await apiGet("/api/servers");
  tbody.innerHTML = data.map(s => `
    <tr>
      <td>${htmlEscape(s.name ?? "")}</td>
      <td>${htmlEscape(s.type ?? "")}</td>
      <td>${htmlEscape(s.status ?? "")}</td>
      <td>${htmlEscape(s.libraries ?? "")}</td>
    </tr>
  `).join("");
}

async function refreshLibraries() {
  const tbody = qs("#libraries-table-body");
  if (!tbody) return;

  const data = await apiGet("/api/libraries");
  tbody.innerHTML = data.map(lib => `
    <tr>
      <td>${htmlEscape(lib.title ?? "")}</td>
      <td>${htmlEscape(lib.type ?? "")}</td>
      <td>${htmlEscape(lib.server_name ?? "")}</td>
      <td>${Number(lib.user_count ?? 0)}</td>
    </tr>
  `).join("");
}

async function refreshTasks() {
  const tbody = qs("#tasks-table-body");
  if (!tbody) return;

  const data = await apiGet("/api/tasks");
  tbody.innerHTML = data.map(t => `
    <tr>
      <td>${htmlEscape(t.name ?? "")}</td>
      <td>${htmlEscape(t.status ?? "")}</td>
      <td>${htmlEscape(vodumFormatDateTime(t.last_run || "-"))}</td>
      <td>${htmlEscape(vodumFormatDateTime(t.next_run || "-"))}</td>
      <td>
        <button onclick="runTask(${Number(t.id)})">Run</button>
      </td>
    </tr>
  `).join("");
}

async function refreshLogs() {
  const tbody = qs("#logs-table-body");
  if (!tbody) return;

  const data = await apiGet("/api/logs?limit=200");
  tbody.innerHTML = data.map(log => `
    <tr>
      <td>${htmlEscape(vodumFormatDateTime(log.date ?? log.created_at ?? ""))}</td>
      <td>${htmlEscape(log.level ?? "")}</td>
      <td>${htmlEscape(log.message ?? "")}</td>
    </tr>
  `).join("");
}

// ------------ ACTIONS ---------------------------------------

async function runTask(id) {
  try {
    await apiPost(`/tasks/run/${id}`);
    await refreshTasks();
  } catch (e) {
    console.error("[vodum] runTask failed:", e);
  }
}


function initUserMediaInfoToggles() {
  function wire(boxId, fadeId, btnId) {
    const box = document.getElementById(boxId);
    const fade = document.getElementById(fadeId);
    const btn = document.getElementById(btnId);
    if (!box || !btn) return;

    const labelMore = btn.dataset.more || btn.textContent || "Show more";
    const labelLess = btn.dataset.less || "Show less";

    // état initial = replié
    let expanded = false;
    btn.textContent = labelMore;

    btn.addEventListener("click", () => {
      expanded = !expanded;

      if (expanded) {
        box.classList.remove("max-h-48");
        box.classList.add("max-h-none");
        if (fade) fade.classList.add("hidden");
        btn.textContent = labelLess;
      } else {
        box.classList.remove("max-h-none");
        box.classList.add("max-h-48");
        if (fade) fade.classList.remove("hidden");
        btn.textContent = labelMore;
      }
    });
  }

  wire("plexBox", "plexFade", "plexToggle");
  wire("jellyfinBox", "jellyfinFade", "jellyfinToggle");
}

// ------------ INIT -------------------------------------------

window.addEventListener("DOMContentLoaded", () => {
  // Legacy tabs
  try { initTabs(); } catch (e) { console.error("[vodum] initTabs failed:", e); }
  try { refreshActiveTab(); } catch (e) { console.error("[vodum] refreshActiveTab failed:", e); }
  try { initUserMediaInfoToggles(); } catch (e) { console.error("[vodum] initUserMediaInfoToggles failed:", e); }
  try { vodumRefreshBrowserDateTimes(document); } catch (e) { console.error("[vodum] browser datetime failed:", e); }


  // Monitoring Activity charts (si la page est chargée directement sur Activity)
  try {
    if (typeof window.vodumInitMonitoringActivity === "function") {
      window.vodumInitMonitoringActivity(document);
    }
  } catch (e) {
    console.error("[vodum] init monitoring activity failed:", e);
  }
});

// ------------ HTMX HOOKS (Monitoring tabs) -------------------
// IMPORTANT: quand HTMX injecte un onglet, DOMContentLoaded ne se déclenche pas.
// Donc on relance les init JS ici.

document.body.addEventListener("htmx:afterSwap", function (event) {
  try { vodumRefreshBrowserDateTimes(event.target || document); } catch (e) { console.error("[vodum] htmx datetime failed:", e); }
});

// ------------ INDICATEUR ACTIVITÉ TASKS ----------------------

(function taskActivityIndicator() {
  const box = document.getElementById("taskActivity");
  const textEl = document.getElementById("taskActivityText");
  if (!box || !textEl) return;

  const idleDelayMs = 15000;
  const activeDelayMs = 2500;
  let timer = null;
  let lastHadActivity = false;
  let inFlight = false;
  let activityFailures = 0;

  function schedule(delayMs) {
    if (timer) window.clearTimeout(timer);
    timer = window.setTimeout(refresh, delayMs);
  }

  async function refresh() {
    if (inFlight) return;
    window.clearTimeout(timer);
    if (document.hidden) {
      schedule(idleDelayMs);
      return;
    }

    inFlight = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 10000);
    try {
      const r = await fetch("/api/tasks/activity", { cache: "no-store", signal: controller.signal });
      if (!r.ok) {const error = new Error("bad status");error.status = r.status;throw error;}
      const data = await r.json();
      const running = Number(data.running || 0);
      const queued = Number(data.queued || 0);
      const n = running + queued;
      lastHadActivity = n > 0;
      activityFailures = 0;

      if (lastHadActivity) {
        const parts = [];
        if (running > 0) parts.push(`${running} running`);
        if (queued > 0) parts.push(`${queued} queued`);
        const label = textEl.dataset.label || "Tasks";
        textEl.textContent = `${label}: ${parts.join(" - ")}`;
        box.classList.remove("hidden");
      } else {
        box.classList.add("hidden");
      }
    } catch (error) {
      activityFailures += 1;
      const transient = error.name === 'AbortError' || error instanceof TypeError || error.status >= 500;
      if (activityFailures === 1) {
        (transient ? console.warn : console.error)("[vodum] task activity refresh failed",error);
      }
    } finally {
      window.clearTimeout(timeout);
      inFlight = false;
    }

    schedule(activityFailures ? Math.min(60000,idleDelayMs * 2 ** Math.min(activityFailures-1,3)) : lastHadActivity ? activeDelayMs : idleDelayMs);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });

  document.addEventListener('vodum:task-activity-changed', refresh);
  refresh();
})();




// -----------------------------------------------------------
// Flash banners (client-side) - same style as server flash()
// -----------------------------------------------------------
const vodumStaticBaseUrl = (() => {
  const script = document.currentScript;
  if (!script || !script.src) return "/static/";
  return new URL("../", script.src).href;
})();

function vodumStaticUrl(path) {
  return new URL(path.replace(/^\/+/, ""), vodumStaticBaseUrl).href;
}

window.vodumFlash = function(category, message, autoHideMs = 4000) {
  const box = document.getElementById("clientFlash");
  if (!box) return;

  const div = document.createElement("div");
  div.className = "text-xs px-3 py-2 rounded-lg";

  if (category === "success") {
    div.classList.add("bg-emerald-900/40", "text-emerald-100");
  } else if (category === "error") {
    div.classList.add("bg-rose-900/40", "text-rose-100");
  } else {
    div.classList.add("bg-slate-800", "text-slate-100");
  }

  div.textContent = message;

  box.classList.remove("hidden");
  box.appendChild(div);

  if (autoHideMs && autoHideMs > 0) {
    setTimeout(() => {
      div.remove();
      if (!box.children.length) box.classList.add("hidden");
    }, autoHideMs);
  }
};

// ------------ GLOBAL PAGE NAVIGATION FEEDBACK ----------------------------
(function vodumNavigationLoader() {
  const loader = document.getElementById("vodumNavigationLoader");
  if (!loader) return;

  let showTimer = null;
  let safetyTimer = null;
  const mobileLayout = () => window.matchMedia("(max-width: 767px)").matches;
  const foregroundRequests = new Set();

  // Cards and other JS navigations do not necessarily dispatch an anchor click.
  window.vodumShowMobileNavigationLoader = () => {
    if (mobileLayout()) show(0);
  };

  function reveal() {
    loader.hidden = false;
    document.documentElement.setAttribute("aria-busy", "true");
    clearTimeout(safetyTimer);
    safetyTimer = setTimeout(hide, 15000);
  }

  function navigationDelay() {
    const touchNavigation = navigator.maxTouchPoints > 0
      || window.matchMedia("(hover: none) and (pointer: coarse)").matches;
    return touchNavigation ? 0 : 180;
  }

  function show(delay = navigationDelay()) {
    clearTimeout(showTimer);
    if (delay <= 0) {
      showTimer = null;
      reveal();
      return;
    }
    showTimer = setTimeout(() => {
      if (document.visibilityState === "hidden") return;
      reveal();
    }, delay);
  }

  function hide() {
    clearTimeout(showTimer);
    clearTimeout(safetyTimer);
    showTimer = null;
    safetyTimer = null;
    loader.hidden = true;
    document.documentElement.removeAttribute("aria-busy");
  }

  // Only user-triggered HTMX requests should show feedback; polling stays quiet.
  document.addEventListener("htmx:beforeSend", (event) => {
    const detail = event.detail || {};
    const trigger = detail.requestConfig?.triggeringEvent;
    if (!mobileLayout() || !trigger || !["click", "submit", "change", "input", "keydown"].includes(trigger.type)) return;
    if (detail.elt?.closest("[data-no-navigation-loader]")) return;
    foregroundRequests.add(detail.xhr);
    show(0);
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    if (!foregroundRequests.delete(event.detail?.xhr)) return;
    if (!foregroundRequests.size) hide();
  });

  // Also covers scripted redirects, native form.submit() and reloads on mobile.
  window.addEventListener("beforeunload", () => {
    if (mobileLayout()) show(0);
  });

  function isHtmxManaged(element) {
    if (!element) return false;
    if (element.matches("[hx-get], [hx-post], [hx-put], [hx-patch], [hx-delete], [data-hx-get], [data-hx-post], [data-hx-put], [data-hx-patch], [data-hx-delete]")) {
      return true;
    }
    const boostedParent = element.closest("[hx-boost], [data-hx-boost]");
    if (!boostedParent) return false;
    return (boostedParent.getAttribute("hx-boost") || boostedParent.getAttribute("data-hx-boost") || "").toLowerCase() !== "false";
  }

  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("a[href]");
    if (!link || link.target === "_blank" || link.hasAttribute("download") || link.hasAttribute("data-no-navigation-loader")) return;
    if (isHtmxManaged(link)) return;

    let destination;
    try { destination = new URL(link.href, window.location.href); } catch (_) { return; }
    if (destination.origin !== window.location.origin) return;
    if (destination.pathname === window.location.pathname && destination.search === window.location.search && destination.hash) return;
    show();
  }, true);

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.hasAttribute("data-no-navigation-loader")) return;
    if (isHtmxManaged(form)) return;
    show();
  }, true);

  window.addEventListener("pageshow", () => {
    foregroundRequests.clear();
    hide();
  });
  window.addEventListener("pagehide", () => clearTimeout(showTimer));
})();

// ------------ DATE PICKERS (Flatpickr lazy loader) -----------------------
// Loads Flatpickr only on pages/fragments that expose input.vodum-date.
(function vodumDatePickers() {
  const flatpickrCssUrl = vodumStaticUrl("vendor/flatpickr/flatpickr.min.css");
  const flatpickrJsUrl = vodumStaticUrl("vendor/flatpickr/flatpickr.min.js");
  let flatpickrPromise = null;
  let localePromise = null;

  function loadStyleOnce(id, href) {
    if (document.getElementById(id)) return;
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = href;
    document.head.appendChild(link);
  }

  function loadScriptOnce(id, src) {
    const existing = document.getElementById(id);
    if (existing) {
      return existing.dataset.loaded === "1"
        ? Promise.resolve()
        : new Promise((resolve, reject) => {
            existing.addEventListener("load", resolve, { once: true });
            existing.addEventListener("error", reject, { once: true });
          });
    }

    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.id = id;
      script.src = src;
      script.async = true;
      script.onload = () => {
        script.dataset.loaded = "1";
        resolve();
      };
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  function getBaseLang() {
    const raw = (document.documentElement.getAttribute("lang") || "en").toLowerCase();
    return raw.split("-", 1)[0] || "en";
  }

  function ensureFlatpickr() {
    if (window.flatpickr) return Promise.resolve();
    if (!flatpickrPromise) {
      loadStyleOnce("vodum-flatpickr-css", flatpickrCssUrl);
      flatpickrPromise = loadScriptOnce("vodum-flatpickr-js", flatpickrJsUrl);
    }
    return flatpickrPromise;
  }

  function ensureLocale(base) {
    if (base === "en") return Promise.resolve();
    if (window.flatpickr && window.flatpickr.l10ns && window.flatpickr.l10ns[base]) {
      return Promise.resolve();
    }
    if (!localePromise) {
      localePromise = loadScriptOnce("vodum-flatpickr-locale-" + base, vodumStaticUrl(`vendor/flatpickr/l10n/${base}.js`))
        .catch(() => undefined);
    }
    return localePromise;
  }

  async function initVodumDatePickers(root) {
    const scope = root && root.querySelectorAll ? root : document;
    const inputs = Array.from(scope.querySelectorAll("input.vodum-date"));
    if (!inputs.length) return;

    await ensureFlatpickr();
    if (!window.flatpickr) return;

    const base = getBaseLang();
    await ensureLocale(base);

    const locale =
      (window.flatpickr.l10ns && window.flatpickr.l10ns[base])
        ? window.flatpickr.l10ns[base]
        : window.flatpickr.l10ns.default;

    inputs.forEach((el) => {
      if (el._vodumFlatpickr) return;
      el._vodumFlatpickr = flatpickr(el, {
        allowInput: true,
        dateFormat: "Y-m-d",
        locale: locale,
        disableMobile: true
      });
    });
  }

  window.vodumInitDatePickers = initVodumDatePickers;

  document.addEventListener("DOMContentLoaded", () => initVodumDatePickers(document));
  document.addEventListener("htmx:load", (event) => initVodumDatePickers(event.target));
})();

// ------------ CSRF FOR DYNAMIC POST FORMS / HTMX -------------------------
(function vodumCsrf() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = meta ? meta.getAttribute("content") : "";
  if (!csrfToken) return;

  function ensureCsrfField(form) {
    if (!form || form.querySelector('input[name="_csrf_token"]')) return;

    const input = document.createElement("input");
    input.type = "hidden";
    input.name = "_csrf_token";
    input.value = csrfToken;
    form.appendChild(input);
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll('form[method="post"], form[method="POST"]').forEach(ensureCsrfField);
  });

  document.addEventListener("submit", function (event) {
    const form = event.target;
    if (form && form.tagName === "FORM") {
      const method = (form.getAttribute("method") || "get").toLowerCase();
      if (method === "post") {
        ensureCsrfField(form);
      }
    }
  });

  document.body.addEventListener("htmx:configRequest", function (event) {
    event.detail.headers["X-CSRF-Token"] = csrfToken;
  });
})();

// ------------ MOBILE TABLES ---------------------------------------------
(function vodumMobileTables() {
  function shouldSkip(table) {
    return table.matches(".admin-users-table, .admin-card-table") || table.closest(".vodum-mobile-table-scroll, .overflow-x-auto, .table-responsive, .cl-table-wrap");
  }

  function enhanceMobileTables(root = document) {
    const scope = root && root.querySelectorAll ? root : document;
    const selector = scope === document ? "main table" : "table";
    const tables = Array.from(scope.querySelectorAll(selector));
    if (scope.matches && scope.matches("table")) {
      tables.unshift(scope);
    }

    tables.forEach((table) => {
      if (!table.closest("main") || shouldSkip(table) || !table.parentNode) return;

      const wrapper = document.createElement("div");
      wrapper.className = "vodum-mobile-table-scroll";
      wrapper.dataset.vodumMobileTable = "1";
      wrapper.tabIndex = 0;
      table.parentNode.insertBefore(wrapper, table);
      wrapper.appendChild(table);
    });
  }

  window.vodumEnhanceMobileTables = enhanceMobileTables;
  document.addEventListener("DOMContentLoaded", () => enhanceMobileTables(document));
  document.addEventListener("htmx:load", (event) => enhanceMobileTables(event.target));
})();
