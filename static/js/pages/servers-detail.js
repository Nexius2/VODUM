(function () {
  function requestSubmit(form) {
    if (!form) return;
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  }

  function initTokenToggle() {
    const input = document.getElementById("server_token");
    const btn = document.getElementById("toggle_server_token");
    if (!input || !btn || btn.dataset.vodumBound === "1") return;
    btn.dataset.vodumBound = "1";

    btn.addEventListener("click", async () => {
      if (!input.value && input.type === "password" && btn.dataset.tokenUrl) {
        btn.disabled = true;
        const error = document.getElementById("server_token_error");
        if (error) error.textContent = "";
        try {
          const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
          const response = await fetch(btn.dataset.tokenUrl, {
            method: "POST", credentials: "same-origin", cache: "no-store",
            headers: {"X-CSRF-Token": csrf, "Accept": "application/json"}
          });
          if (!response.ok || response.redirected) throw new Error("Token unavailable");
          const data = await response.json();
          if (typeof data.token !== "string") throw new Error("Token unavailable");
          // Do not overwrite a replacement typed while the request was running.
          if (!input.value) input.value = data.token;
        } catch (_) {
          console.error("[vodum] server saved credential load failed");
          if (error) error.textContent = btn.dataset.loadError || "Unable to load the saved API key. Reload the page and try again.";
          return;
        } finally {
          btn.disabled = false;
        }
      }
      input.type = input.type === "password" ? "text" : "password";
      btn.setAttribute("aria-pressed", input.type === "text" ? "true" : "false");
    });
  }

  function initDeleteModal() {
    const deleteForm = document.getElementById("delete_form");
    const deleteButton = document.querySelector('button[form="delete_form"]');
    const deleteModal = document.getElementById("deleteServerConfirmModal");
    const deleteCancel = document.getElementById("deleteServerConfirmCancel");
    const deleteOk = document.getElementById("deleteServerConfirmOk");

    if (!deleteForm || !deleteButton || !deleteModal || !deleteCancel || !deleteOk || deleteModal.dataset.vodumBound === "1") return;
    deleteModal.dataset.vodumBound = "1";

    let allowDeleteSubmit = false;

    function openDeleteModal() {
      deleteModal.classList.remove("hidden");
      deleteModal.setAttribute("aria-hidden", "false");
    }

    function closeDeleteModal() {
      deleteModal.classList.add("hidden");
      deleteModal.setAttribute("aria-hidden", "true");
    }

    function cancelDelete() {
      allowDeleteSubmit = false;
      closeDeleteModal();
    }

    deleteButton.addEventListener("click", (event) => {
      event.preventDefault();
      openDeleteModal();
    });

    deleteCancel.addEventListener("click", cancelDelete);

    deleteOk.addEventListener("click", () => {
      allowDeleteSubmit = true;
      closeDeleteModal();
      requestSubmit(deleteForm);
    });

    deleteForm.addEventListener("submit", (event) => {
      if (allowDeleteSubmit) {
        allowDeleteSubmit = false;
        return;
      }
      event.preventDefault();
      openDeleteModal();
    });

    deleteModal.addEventListener("click", (event) => {
      if (event.target === deleteModal || event.target?.classList?.contains("bg-black/70")) cancelDelete();
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !deleteModal.classList.contains("hidden")) cancelDelete();
    });
  }

  function updateRoutingCount() {
    const counter = document.querySelector('[data-routing-count]');
    if (!counter || !counter.dataset.template) return;
    const linked = document.querySelectorAll('[data-routing-card] [data-routing-active]:checked').length;
    counter.textContent = counter.dataset.template.replace('{count}', String(linked));
  }

  function initRoutingCards() {
    document.querySelectorAll('[data-routing-card]').forEach((card) => {
      if (card.dataset.vodumBound === "1") return;
      card.dataset.vodumBound = "1";
      const activation = card.querySelector('[data-routing-active]');
      const details = card.querySelector('[data-routing-details]');
      if (!details || !activation) return;
      const order = card.querySelector('[data-arr-order]');
      const orderBlock = card.querySelector('[data-arr-order-block]');
      const status = card.querySelector('[data-routing-status]');
      function updateOrder() {
        if (!order) return;
        const rows = Array.from(order.querySelectorAll('[data-arr-row]')).filter((row) => !row.classList.contains('hidden'));
        // The order only matters when several ARR are linked to the library.
        if (orderBlock) orderBlock.classList.toggle('hidden', rows.length < 2);
        rows.forEach((row, index) => {
          row.querySelector('[data-arr-rank]').textContent = index + 1;
          row.querySelector('[data-arr-up]').disabled = index === 0;
          row.querySelector('[data-arr-down]').disabled = index === rows.length - 1;
        });
      }
      if (order) order.addEventListener('click', (event) => {
        const button = event.target.closest('[data-arr-up], [data-arr-down]');
        if (!button || button.disabled) return;
        const row = button.closest('[data-arr-row]');
        const rows = Array.from(order.querySelectorAll('[data-arr-row]')).filter((item) => !item.classList.contains('hidden'));
        const index = rows.indexOf(row);
        if (button.hasAttribute('data-arr-up') && index > 0) order.insertBefore(row, rows[index - 1]);
        if (button.hasAttribute('data-arr-down') && index < rows.length - 1) order.insertBefore(rows[index + 1], row);
        updateOrder();
        button.focus();
      });
      function sync() {
        if (order) {
          const current = order.querySelector('[data-current-arr="1"]');
          if (current) {
            current.classList.toggle('hidden', !activation.checked);
            current.querySelector('input').disabled = !activation.checked;
          }
        }
        updateOrder();
        details.classList.toggle('hidden', !activation.checked);
        if (status) status.classList.toggle('hidden', activation.checked);
        const linkedBadge = card.querySelector('[data-routing-linked]');
        if (linkedBadge) linkedBadge.classList.toggle('hidden', !activation.checked);
        card.classList.toggle('border-indigo-700', activation.checked);
        card.classList.toggle('border-slate-800', !activation.checked);
      }
      activation.addEventListener('change', () => {
        sync();
        updateRoutingCount();
      });
      sync();
    });
  }

  // Profile pictures: drop a broken image so the letter shows again.
  function bindProviderAvatars() {
    document.querySelectorAll("[data-provider-avatar]").forEach((image) => {
      if (image.dataset.fallbackBound === "1") return;
      image.dataset.fallbackBound = "1";
      const fallback = () => image.remove();
      image.addEventListener("error", fallback, { once: true });
      if (image.complete && image.naturalWidth === 0) fallback();
    });
  }

  function initServerDetail() {
    bindProviderAvatars();
    initRoutingCards();
    initTokenToggle();
    initDeleteModal();
  }

  document.addEventListener("DOMContentLoaded", initServerDetail);
  document.addEventListener("htmx:load", initServerDetail);
})();
