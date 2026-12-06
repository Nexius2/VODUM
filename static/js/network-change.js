// Reverse proxy settings: countdown before automatic rollback, and the
// "Use this address" shortcut in Settings > Security.
(function () {
  "use strict";

  document.querySelectorAll("[data-network-countdown-root]").forEach(function (root) {
    var counter = root.querySelector("[data-network-countdown]");
    if (!counter) return;
    var remaining = parseInt(counter.textContent, 10) || 0;
    var timer = window.setInterval(function () {
      remaining -= 1;
      if (remaining > 0) {
        counter.textContent = String(remaining);
        return;
      }
      window.clearInterval(timer);
      var text = root.querySelector("[data-network-countdown-text]");
      if (text && root.dataset.revertedText) text.textContent = root.dataset.revertedText;
      root.querySelectorAll("form").forEach(function (form) { form.hidden = true; });
      // The server restores the previous settings; reload to use them.
      window.setTimeout(function () { window.location.reload(); }, 2000);
    }, 1000);
  });

  document.querySelectorAll("[data-use-proxy-address]").forEach(function (button) {
    button.addEventListener("click", function () {
      var field = document.getElementById("web_trusted_proxies");
      if (field) {
        field.value = button.getAttribute("data-use-proxy-address") || "";
        field.focus();
      }
      var trust = document.querySelector('input[name="web_trust_proxy"]');
      if (trust) trust.checked = true;
    });
  });
})();
