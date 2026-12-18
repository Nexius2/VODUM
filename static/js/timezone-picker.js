// Time zone field with built-in search (Settings > General and setup wizard).
// The original <select> stays in the form, hidden, and is the submitted value,
// so only a listed zone can be sent. Without JavaScript the plain list remains.
(function () {
  "use strict";

  const normalize = (value) => String(value || "").toLowerCase().replace(/[\s_]+/g, " ").trim();
  let counter = 0;

  const browserZone = () => {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    } catch (error) {
      return "";
    }
  };

  const bind = (picker) => {
    const select = picker.querySelector("[data-timezone-select]");
    if (!select || picker.dataset.timezonePickerBound === "1") return;
    picker.dataset.timezonePickerBound = "1";
    const zones = Array.from(select.options).map((option) => option.value);
    counter += 1;
    const listId = `timezone-picker-list-${counter}`;

    const wrapper = document.createElement("div");
    wrapper.className = "relative";
    const input = document.createElement("input");
    input.type = "text";
    input.id = `${select.id || "timezone-picker"}-input`;
    input.className = select.className;
    input.style.paddingRight = "2rem";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.placeholder = picker.dataset.searchPlaceholder || "";
    input.value = select.value;
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", listId);
    const chevron = document.createElement("span");
    chevron.setAttribute("aria-hidden", "true");
    chevron.textContent = "▾";
    chevron.style.cssText = "position:absolute;right:.75rem;top:50%;transform:translateY(-50%);pointer-events:none;opacity:.7;";
    const list = document.createElement("ul");
    list.id = listId;
    list.setAttribute("role", "listbox");
    list.hidden = true;
    list.className = "absolute left-0 right-0 z-30 mt-1 overflow-y-auto rounded border border-slate-700 bg-slate-800 py-1 text-sm shadow-lg";
    list.style.maxHeight = "16rem";
    wrapper.append(input, chevron, list);
    select.hidden = true;
    select.tabIndex = -1;
    select.after(wrapper);
    const label = select.id ? picker.querySelector(`label[for="${select.id}"]`) : null;
    if (label) label.htmlFor = input.id;

    let shown = [];
    let active = -1;

    const highlight = (index) => {
      active = index;
      Array.from(list.children).forEach((item, position) => {
        const on = position === index;
        item.classList.toggle("bg-slate-700", on);
        item.setAttribute("aria-selected", on ? "true" : "false");
        if (on) {
          input.setAttribute("aria-activedescendant", item.id);
          item.scrollIntoView({ block: "nearest" });
        }
      });
      if (index < 0) input.removeAttribute("aria-activedescendant");
    };

    const render = (query) => {
      const needle = normalize(query);
      // Cities starting with the text first ("tok" gives Asia/Tokyo first), then the rest.
      const rank = (zone) => {
        const parts = normalize(zone).split("/");
        if (parts[parts.length - 1].startsWith(needle)) return 0;
        return parts.some((part) => part.startsWith(needle)) ? 1 : 2;
      };
      shown = needle
        ? zones.filter((zone) => normalize(zone).includes(needle)).sort((a, b) => rank(a) - rank(b))
        : zones.slice();
      list.replaceChildren(...shown.map((zone, index) => {
        const item = document.createElement("li");
        item.id = `${listId}-${index}`;
        item.setAttribute("role", "option");
        item.className = "cursor-pointer px-3 py-1 hover:bg-slate-700";
        item.textContent = zone;
        item.addEventListener("mousedown", (event) => event.preventDefault());
        item.addEventListener("click", () => choose(zone));
        return item;
      }));
      if (!shown.length) {
        const empty = document.createElement("li");
        empty.className = "px-3 py-1 text-slate-500";
        empty.textContent = "—";
        list.append(empty);
      }
      const current = shown.indexOf(select.value);
      highlight(needle ? (shown.length ? 0 : -1) : current);
    };

    const open = (query) => {
      render(query);
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      if (active >= 0) list.children[active].scrollIntoView({ block: "nearest" });
    };

    const close = () => {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.value = select.value;
    };

    const choose = (zone) => {
      if (zones.includes(zone) && zone !== select.value) {
        select.value = zone;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
      close();
    };

    input.addEventListener("focus", () => {
      open("");
      input.select();
    });
    input.addEventListener("click", () => {
      if (list.hidden) open("");
    });
    input.addEventListener("input", () => open(input.value));
    input.addEventListener("blur", () => {
      const exact = zones.find((zone) => normalize(zone) === normalize(input.value));
      if (exact) choose(exact);
      else close();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (list.hidden) open("");
        if (!shown.length) return;
        const step = event.key === "ArrowDown" ? 1 : -1;
        highlight(Math.min(shown.length - 1, Math.max(0, active + step)));
      } else if (event.key === "Enter") {
        if (!list.hidden) {
          event.preventDefault();
          if (active >= 0) choose(shown[active]);
          else close();
        }
      } else if (event.key === "Escape") {
        if (!list.hidden) {
          event.preventDefault();
          close();
        }
      }
    });
    // Another script (wizard browser detection, "Use it" link) may change the value.
    select.addEventListener("change", () => {
      if (list.hidden) input.value = select.value;
    });

    const hint = picker.querySelector("[data-timezone-browser]");
    const detected = browserZone();
    if (!hint || !detected || !zones.includes(detected)) return;
    const hintLabel = hint.querySelector("[data-timezone-browser-label]");
    if (hintLabel) hintLabel.textContent = String(hintLabel.dataset.template || "").replace("{zone}", detected);
    const sync = () => { hint.hidden = select.value === detected; };
    select.addEventListener("change", sync);
    const use = hint.querySelector("[data-timezone-use-browser]");
    if (use) use.addEventListener("click", () => choose(detected));
    sync();
  };

  const init = () => document.querySelectorAll("[data-timezone-picker]").forEach(bind);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
