// Settings > External services as a modal that any admin page can open.
// Open it with an element carrying data-external-services-open (its value names the
// service to focus) or window.vodumExternalServices.open({focus: "tmdb"}).
// After a save, document receives "vodum:external-services-changed" with the new status.
(() => {
  if (window.vodumExternalServices) return;
  const root = () => document.getElementById("vodum-external-services-modal");
  const tones = {
    configured: "bg-emerald-900/40 text-emerald-300", ok: "bg-emerald-900/40 text-emerald-300",
    invalid: "bg-rose-900/40 text-rose-300", unavailable: "bg-amber-900/40 text-amber-300",
    missing: "bg-slate-800 text-slate-400", testing: "bg-slate-800 text-slate-300",
  };
  let opener = null;
  let status = null;

  function csrfHeaders() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return {"Content-Type": "application/json", "Accept": "application/json", "X-CSRF-Token": meta ? meta.content : ""};
  }

  function label(modal, state) {
    return modal.dataset["state" + state.charAt(0).toUpperCase() + state.slice(1)] || state;
  }

  function showState(modal, row, state) {
    const pill = row.querySelector("[data-external-state]");
    pill.className = "px-2 py-0.5 rounded-full text-[11px] " + (tones[state] || tones.missing);
    pill.textContent = label(modal, state);
  }

  function message(modal, text, error = false) {
    const node = modal.querySelector("[data-external-services-message]");
    node.textContent = text || "";
    node.hidden = !text;
    node.className = "mt-4 text-sm " + (error ? "text-rose-300" : "text-emerald-300");
  }

  function render(modal, data) {
    status = data;
    modal.querySelector("[data-external-services-conflict]").hidden = !data.legacy_key_conflict;
    modal.querySelectorAll("[data-external-service]").forEach((row) => {
      const service = data.services[row.dataset.externalService] || {};
      const input = row.querySelector("input");
      input.value = "";
      input.placeholder = service.configured ? "••••••••••••" : "";
      showState(modal, row, service.configured ? "configured" : "missing");
      row.querySelector("[data-external-note]").textContent = service.from_environment
        ? modal.dataset.fromEnvironment : service.configured ? modal.dataset.keepHint : "";
    });
  }

  async function load(modal) {
    const response = await fetch(modal.dataset.statusUrl, {credentials: "same-origin", headers: {"Accept": "application/json"}});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || modal.dataset.failed);
    render(modal, data);
    return data;
  }

  function close() {
    const modal = root();
    if (!modal || modal.classList.contains("hidden")) return;
    modal.querySelectorAll("input").forEach((input) => { input.value = ""; });
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    opener?.focus?.();
    opener = null;
  }

  async function open(options = {}) {
    const modal = root();
    if (!modal) return;
    opener = options.opener || document.activeElement;
    message(modal, "");
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");
    if (window.VodumModal && typeof window.VodumModal.sync === "function") window.VodumModal.sync(modal);
    try {
      await load(modal);
    } catch (error) {
      message(modal, error.message, true);
    }
    const focus = modal.querySelector(`[data-external-service="${options.focus || ""}"] input`) || modal.querySelector("input");
    focus?.focus();
  }

  async function test(modal, row) {
    showState(modal, row, "testing");
    try {
      const response = await fetch(row.dataset.testUrl, {
        method: "POST", credentials: "same-origin", headers: csrfHeaders(),
        body: JSON.stringify({value: row.querySelector("input").value.trim()}),
      });
      const data = await response.json().catch(() => ({}));
      showState(modal, row, response.ok && data.state ? data.state : "unavailable");
    } catch (error) {
      showState(modal, row, "unavailable");
    }
  }

  // Tests every service at once; a service with no key, typed or saved, stays "not configured".
  async function testAll(modal) {
    const button = modal.querySelector("[data-external-test-all]");
    const icon = modal.querySelector("[data-external-test-icon]");
    button.disabled = true;
    icon?.classList.add("animate-spin");
    try {
      await Promise.all(Array.from(modal.querySelectorAll("[data-external-service]")).map((row) => {
        const configured = status?.services?.[row.dataset.externalService]?.configured;
        if (!row.querySelector("input").value.trim() && !configured) {
          showState(modal, row, "missing");
          return null;
        }
        return test(modal, row);
      }));
    } finally {
      icon?.classList.remove("animate-spin");
      button.disabled = false;
    }
  }

  async function save(modal) {
    const form = modal.querySelector("[data-external-services-form]");
    const button = modal.querySelector("[data-external-services-save]");
    const values = Object.fromEntries(Array.from(form.querySelectorAll("input")).map((input) => [input.name, input.value.trim()]));
    button.disabled = true;
    message(modal, "");
    try {
      const response = await fetch(modal.dataset.statusUrl, {
        method: "POST", credentials: "same-origin", headers: csrfHeaders(), body: JSON.stringify(values),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || modal.dataset.failed);
      render(modal, data);
      message(modal, modal.dataset.saved);
      document.dispatchEvent(new CustomEvent("vodum:external-services-changed", {detail: data}));
    } catch (error) {
      message(modal, error.message || modal.dataset.failed, true);
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-external-services-open]");
    if (trigger) {
      event.preventDefault();
      open({focus: trigger.dataset.externalServicesOpen, opener: trigger});
      return;
    }
    const modal = root();
    if (!modal || modal.classList.contains("hidden")) return;
    if (event.target.closest("[data-external-services-close]") || event.target === modal) {
      event.preventDefault();
      close();
      return;
    }
    const testAllButton = event.target.closest("[data-external-test-all]");
    if (testAllButton && modal.contains(testAllButton)) testAll(modal);
  });
  document.addEventListener("submit", (event) => {
    const form = event.target.closest?.("[data-external-services-form]");
    if (!form) return;
    event.preventDefault();
    save(root());
  });
  // Captured first, so Escape closes only this modal and not a drawer or editor under it.
  window.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !root() || root().classList.contains("hidden")) return;
    event.stopPropagation();
    close();
  }, true);

  // The same button as the Jinja macro (templates/partials/external_services_button.html), for page scripts.
  function button(service = "") {
    const node = document.getElementById("vodum-external-services-button")?.content.firstElementChild?.cloneNode(true);
    if (node) node.dataset.externalServicesOpen = service;
    return node || null;
  }

  window.vodumExternalServices = {open, close, button, status: () => status};
})();
