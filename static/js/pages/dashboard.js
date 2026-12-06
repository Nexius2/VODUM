(function vodumDashboardPage() {
  const initialNotice = document.querySelector('[data-initial-sync-remaining]');
  if (initialNotice) {
    const remaining = Number(initialNotice.dataset.initialSyncRemaining);
    if (Number.isFinite(remaining) && remaining > 0) {
      window.setTimeout(() => initialNotice.remove(), Math.min(remaining, 86400) * 1000);
    } else {
      initialNotice.remove();
    }
  }

  function navigateTo(url) {
    if (!url) return;
    window.vodumShowMobileNavigationLoader?.();
    window.location.href = url;
  }

  document.addEventListener("htmx:beforeSwap", function (event) {
    const target = (event.detail && event.detail.target) || event.target;
    if (!target || !target.dataset || target.dataset.stableSwap !== "now-playing") return;

    const current = target.querySelector("[data-now-playing-fragment]");
    const nextHtml = String((event.detail && event.detail.serverResponse) || "").trim();
    if (!current || !nextHtml) return;

    const template = document.createElement("template");
    template.innerHTML = nextHtml;
    const next = template.content.querySelector("[data-now-playing-fragment]");
    if (!next) return;

    if (current.dataset.state === next.dataset.state && current.dataset.key === next.dataset.key) {
      event.preventDefault();
      // Retry off-screen at most once per minute; never replace a healthy text card.
      if (current.dataset.artworkFailed === "1" && current.dataset.state === "idle") {
        const now = Date.now();
        const lastRetry = Number(current.dataset.artworkRetryAt || 0);
        const nextImage = next.querySelector(".js-quote-artwork");
        const slot = current.querySelector("[data-quote-artwork-slot]");
        if (nextImage && slot && now - lastRetry >= 60000) {
          current.dataset.artworkRetryAt = String(now);
          const probe = new Image();
          probe.onload = () => {
            if (!current.isConnected || probe.naturalWidth === 0) return;
            const image = nextImage.cloneNode(true);
            image.src = probe.src;
            image.classList.remove("opacity-0");
            slot.replaceChildren(image);
            delete current.dataset.artworkFailed;
          };
          const source = new URL(nextImage.src, window.location.href);
          source.searchParams.set("vodum_retry", String(Math.floor(now / 60000)));
          probe.src = source.href;
        }
      }
    }
  });

  const serverRetries = new WeakMap();

  function scheduleServerRetry(widget, notice) {
    if (serverRetries.has(widget)) return;
    const timer = window.setTimeout(() => {
      serverRetries.delete(widget);
      if (!widget.isConnected || notice.hidden) return;
      if (document.hidden) {
        scheduleServerRetry(widget, notice);
        return;
      }
      widget.querySelector("[data-dashboard-server-retry]")?.click();
    }, 5000);
    serverRetries.set(widget, timer);
  }

  function showWidgetFallback(event) {
    const target = (event.detail && event.detail.target) || event.target;
    const serverWidget = target?.closest?.('[data-dashboard-refresh="servers"]');
    if (serverWidget) {
      const notice = serverWidget.querySelector('[data-dashboard-refresh-error]');
      if (notice) {
        notice.hidden = false;
        scheduleServerRetry(serverWidget, notice);
      }
      return;
    }
    if (!target?.dataset?.dashboardWidgetFallback) return;

    // Keep the last successful snapshot during a transient refresh failure.
    if (target.dataset.dashboardLoaded === "1") return;

    // A slow or failed first load is not "no data": keep the loading state and retry.
    scheduleWidgetRetry(target);
  }

  const widgetRetries = new WeakMap();

  function scheduleWidgetRetry(target, keepDelay) {
    if (widgetRetries.has(target)) return;
    let attempt = Number(target.dataset.dashboardRetryCount || 0);
    if (!keepDelay) attempt += 1;
    target.dataset.dashboardRetryCount = String(attempt);
    const timer = window.setTimeout(() => {
      widgetRetries.delete(target);
      if (!target.isConnected || target.dataset.dashboardLoaded === "1") return;
      if (document.hidden) {
        scheduleWidgetRetry(target, true);
        return;
      }
      window.htmx?.trigger(target, "dashboard-retry");
    }, Math.min(5000 * Math.max(attempt, 1), 30000));
    widgetRetries.set(target, timer);
  }

  document.addEventListener("htmx:afterSwap", function (event) {
    const target = event.detail?.target || event.target;
    if (target?.dataset?.dashboardWidgetFallback) target.dataset.dashboardLoaded = "1";
  });

  document.addEventListener("htmx:beforeRequest", function (event) {
    // Background dashboard polling need not compete with the visible page.
    const elt = event.detail?.elt;
    if (document.hidden && elt?.hasAttribute?.("data-dashboard-widget-fallback")) {
      event.preventDefault();
      // A first load skipped in a background tab runs once the tab is visible.
      if (elt.dataset.dashboardLoaded !== "1") scheduleWidgetRetry(elt, true);
    }
  });

  ["htmx:timeout", "htmx:sendError", "htmx:responseError"].forEach((eventName) => {
    document.addEventListener(eventName, showWidgetFallback);
  });

  document.addEventListener("click", function (event) {
    const closeButton = event.target.closest("[data-dashboard-modal-close]");
    if (closeButton) {
      const modal = document.getElementById(closeButton.dataset.dashboardModalClose || "");
      if (modal) {
        modal.classList.add("hidden");
      }
      return;
    }

    if (event.target.closest("a, button, input, select, textarea")) return;
    const link = event.target.closest("[data-dashboard-link]");
    if (link) {
      navigateTo(link.dataset.dashboardLink);
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;

    if (event.target.closest("a, button, input, select, textarea")) return;
    const link = event.target.closest("[data-dashboard-link]");
    if (!link) return;

    event.preventDefault();
    navigateTo(link.dataset.dashboardLink);
  });
})();
