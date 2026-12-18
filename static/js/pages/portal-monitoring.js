(function () {
  "use strict";
  document.addEventListener("DOMContentLoaded", function () {
    const tabs = Array.from(document.querySelectorAll("[data-monitoring-tab]"));
    const panels = Array.from(document.querySelectorAll("[data-monitoring-panel]"));
    function select(name) {
      tabs.forEach(function (tab) {
        const active = tab.dataset.monitoringTab === name;
        tab.classList.toggle("bg-slate-900", active);
        tab.classList.toggle("text-cyan-300", active);
        tab.classList.toggle("font-semibold", active);
        tab.classList.toggle("bg-slate-950", !active);
        tab.classList.toggle("text-slate-400", !active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
      });
      panels.forEach(function (panel) {
        panel.classList.toggle("hidden", panel.dataset.monitoringPanel !== name);
      });
      if (window.history && window.history.replaceState) window.history.replaceState(null, "", `#${name}`);
    }
    tabs.forEach(function (tab) { tab.addEventListener("click", function () { select(tab.dataset.monitoringTab); }); });
    const initial = window.location.hash.slice(1);
    if (tabs.some(function (tab) { return tab.dataset.monitoringTab === initial; })) select(initial);

    const lang = document.documentElement.lang || undefined;
    function parseUtc(value) {
      const text = String(value || "").trim().replace(" ", "T");
      if (!text) return null;
      const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
      return Number.isNaN(date.getTime()) ? null : date;
    }
    function capitalize(text) { return text ? text.charAt(0).toUpperCase() + text.slice(1) : text; }
    document.querySelectorAll("[data-portal-date]").forEach(function (node) {
      const date = parseUtc(node.dataset.portalDate);
      if (date) node.textContent = date.toLocaleDateString(lang, {day: "numeric", month: "long", year: "numeric"});
    });

    // History: one block per local day, local times, type filters.
    const journal = document.querySelector("[data-journal]");
    if (journal) {
      const items = Array.from(journal.querySelectorAll("[data-journal-at]"));
      const relative = window.Intl && Intl.RelativeTimeFormat ? new Intl.RelativeTimeFormat(lang, {numeric: "auto"}) : null;
      const today = new Date(); today.setHours(0, 0, 0, 0);
      let lastDay = null;
      items.forEach(function (item) {
        const date = parseUtc(item.dataset.journalAt);
        if (!date) return;
        const time = item.querySelector("[data-journal-time]");
        if (time) time.textContent = date.toLocaleTimeString(lang, {hour: "2-digit", minute: "2-digit"});
        const day = new Date(date); day.setHours(0, 0, 0, 0);
        const key = day.toDateString();
        if (key === lastDay) return;
        lastDay = key;
        const offset = Math.round((day - today) / 86400000);
        const header = document.createElement("li");
        header.className = "portal-journal-day";
        header.dataset.journalDay = key;
        header.textContent = capitalize(relative && offset >= -1
          ? relative.format(offset, "day")
          : date.toLocaleDateString(lang, {weekday: "long", day: "numeric", month: "long"}));
        journal.insertBefore(header, item);
        item.dataset.journalDayKey = key;
      });
      let currentDay = null;
      items.forEach(function (item) { if (item.dataset.journalDayKey) currentDay = item.dataset.journalDayKey; item.dataset.journalDayKey = currentDay || ""; });
      const filters = Array.from(document.querySelectorAll("[data-journal-filter]"));
      const empty = document.querySelector("[data-journal-empty]");
      filters.forEach(function (button) {
        button.addEventListener("click", function () {
          const kind = button.dataset.journalFilter;
          filters.forEach(function (other) {
            other.classList.toggle("is-active", other === button);
            other.setAttribute("aria-pressed", other === button ? "true" : "false");
          });
          const visibleDays = new Set();
          let visible = 0;
          items.forEach(function (item) {
            const show = kind === "all" || item.dataset.journalKind === kind;
            item.hidden = !show;
            if (show) { visible += 1; visibleDays.add(item.dataset.journalDayKey); }
          });
          journal.querySelectorAll("[data-journal-day]").forEach(function (header) { header.hidden = !visibleDays.has(header.dataset.journalDay); });
          if (empty) empty.classList.toggle("hidden", visible > 0);
        });
      });
    }

    const dataNode = document.getElementById("portal-monitoring-chart-data");
    if (!dataNode || !window.Chart) return;
    let data = {};
    try { data = JSON.parse(dataNode.textContent || "{}"); } catch (_) { console.error("[vodum] portal monitoring configuration failed"); return; }
    const palette = ["#3b82f6", "#10b981", "#ef4444", "#a78bfa", "#f59e0b", "#06b6d4"];
    const doughnutOptions = {responsive: true, maintainAspectRatio: false, animation: false, cutout: "70%", plugins: {legend: {display: false}}};
    const lineOptions = {responsive: true, maintainAspectRatio: false, animation: false, normalized: true, plugins: {legend: {labels: {color: "#94a3b8"}}}, scales: {x: {ticks: {color: "#64748b"}, grid: {color: "rgba(148,163,184,.08)"}}, y: {beginAtZero: true, ticks: {color: "#64748b"}, grid: {color: "rgba(148,163,184,.08)"}}}};
    function legend(id, rows, colors) {
      const root = document.getElementById(id); if (!root) return;
      const total = rows.reduce(function (sum, row) { return sum + Number(row.plays || 0); }, 0);
      rows.forEach(function (row, index) {
        const item = document.createElement("div"); item.className = "portal-monitoring-legend-row min-w-0";
        const left = document.createElement("span"); left.className = "flex min-w-0 items-center gap-2";
        const dot = document.createElement("i"); dot.className = "h-2.5 w-2.5 shrink-0 rounded-full"; dot.style.backgroundColor = colors[index];
        const label = document.createElement("span"); label.className = "min-w-0 break-words"; label.textContent = row.label;
        const value = document.createElement("span"); value.className = "shrink-0 whitespace-nowrap text-slate-500"; value.textContent = `${total ? Math.round(Number(row.plays || 0) * 100 / total) : 0}%`;
        left.append(dot, label); item.append(left, value); root.append(item);
      });
    }
    function doughnut(canvasId, legendId, rows) {
      const canvas = document.getElementById(canvasId); if (!canvas || !rows.length) return;
      const colors = rows.map(function (_, index) { return palette[index % palette.length]; });
      new Chart(canvas, {type: "doughnut", data: {labels: rows.map(r => r.label), datasets: [{data: rows.map(r => Number(r.plays || 0)), backgroundColor: colors, borderWidth: 0}]}, options: doughnutOptions});
      legend(legendId, rows, colors);
    }
    function line(canvasId, label, values, color) {
      const canvas = document.getElementById(canvasId); if (!canvas) return;
      new Chart(canvas, {type: "line", data: {labels: (data.daily || []).map(r => r.day), datasets: [{label, data: values, tension: .4, fill: true, borderWidth: 2, pointRadius: 3, borderColor: color, backgroundColor: `${color}18`}]}, options: lineOptions});
    }
    // Viewing hours: rows Monday to Sunday, in the VODUM time zone.
    const heatmap = document.getElementById("portalHeatmap");
    const grid = Array.isArray(data.heatmap) ? data.heatmap : [];
    if (heatmap && grid.length === 7) {
      const monday = new Date(Date.UTC(2024, 0, 1));
      const dayName = function (index, style) { return new Date(monday.getTime() + index * 86400000).toLocaleDateString(lang, {weekday: style, timeZone: "UTC"}); };
      const hourName = function (hour) { return new Date(2024, 0, 1, hour).toLocaleTimeString(lang, {hour: "numeric"}); };
      const max = Math.max(1, ...grid.flat().map(Number));
      const corner = document.createElement("span"); heatmap.append(corner);
      for (let hour = 0; hour < 24; hour += 1) {
        const label = document.createElement("span"); label.className = "is-hour"; label.textContent = hour % 3 ? "" : String(hour); heatmap.append(label);
      }
      let peak = {count: 0, day: 0, hour: 0};
      const totals = grid.map(function (row) { return (row || []).reduce(function (sum, value) { return sum + Number(value || 0); }, 0); });
      grid.forEach(function (row, day) {
        const label = document.createElement("span"); label.className = "is-day"; label.textContent = capitalize(dayName(day, "short")); heatmap.append(label);
        for (let hour = 0; hour < 24; hour += 1) {
          const count = Number((row || [])[hour] || 0);
          const cell = document.createElement("b");
          cell.style.setProperty("--level", count ? (0.18 + 0.82 * count / max).toFixed(2) : "0");
          cell.title = `${dayName(day, "long")} ${hourName(hour)} · ${count}`;
          heatmap.append(cell);
          if (count > peak.count) peak = {count: count, day: day, hour: hour};
        }
      });
      const summary = document.getElementById("portalHeatmapSummary");
      if (summary && peak.count) {
        const busiest = totals.indexOf(Math.max(...totals));
        summary.textContent = `${data.peakLabel || "Peak:"} ${dayName(peak.day, "long")} ${hourName(peak.hour)} · ${data.busiestDayLabel || "Busiest day:"} ${dayName(busiest, "long")}`;
      }
    }

    doughnut("portalChartMediaTypes", "portalLegendMediaTypes", data.mediaTypes || []);
    doughnut("portalChartServers", "portalLegendServers", data.servers || []);
    line("portalChartPlays", data.playsLabel || "Plays", (data.daily || []).map(r => Number(r.plays || 0)), "#10b981");
    line("portalChartWatch", data.hoursLabel || "Hours", (data.daily || []).map(r => Number(r.watch_ms || 0) / 3600000), "#3b82f6");
  });
})();
