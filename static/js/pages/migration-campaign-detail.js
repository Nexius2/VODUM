(function () {
  // Step 3: highlight the chosen card of each radio choice.
  const cards = Array.from(document.querySelectorAll("[data-migration-choice]"));
  function refreshCards() {
    cards.forEach(function (card) {
      const radio = card.querySelector('input[type="radio"]');
      const checked = Boolean(radio && radio.checked);
      card.classList.toggle("border-indigo-500", checked);
      card.classList.toggle("bg-indigo-950/40", checked);
    });
  }
  cards.forEach(function (card) {
    const radio = card.querySelector('input[type="radio"]');
    if (radio) {
      radio.addEventListener("change", refreshCards);
    }
  });
  refreshCards();

  // Step 3: typing the missing e-mail or name ticks the user.
  document.querySelectorAll("[data-migration-fill]").forEach(function (input) {
    input.addEventListener("input", function () {
      const row = input.closest(".py-2");
      const box = row ? row.querySelector("[data-migration-include]") : null;
      if (box && input.value.trim()) {
        box.checked = true;
      }
    });
  });
})();

(function () {
  const modal = document.getElementById("migration-credentials-modal");
  const username = document.getElementById("migration-credential-username");
  const password = document.getElementById("migration-credential-password");
  const error = document.getElementById("migration-credentials-error");
  const closeButton = document.getElementById("migration-credentials-close");

  if (!modal || !username || !password || !error || !closeButton) {
    return;
  }

  function csrfToken() {
    return (
      document.querySelector('input[name="_csrf_token"]')?.value ||
      document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") ||
      ""
    );
  }

  function closeModal() {
    modal.classList.add("hidden");
    modal.classList.remove("flex");
    username.textContent = "";
    password.textContent = "";
    error.classList.add("hidden");
  }

  closeButton.addEventListener("click", closeModal);
  const copyButton = document.getElementById("migration-credentials-copy");
  if (copyButton) {
    copyButton.addEventListener("click", function () {
      const text = username.textContent + "\n" + password.textContent;
      if (navigator.clipboard && text.trim()) {
        navigator.clipboard.writeText(text).catch(function () {
          console.error("[vodum] migration credentials copy failed");
        });
      }
    });
  }
  modal.addEventListener("click", function (event) {
    if (event.target === modal) {
      closeModal();
    }
  });

  document.querySelectorAll(".migration-reveal-credentials").forEach(function (button) {
    button.addEventListener("click", async function () {
      username.textContent = "";
      password.textContent = "";
      error.classList.add("hidden");
      modal.classList.remove("hidden");
      modal.classList.add("flex");

      try {
        const response = await fetch(button.dataset.url, {
          method: "POST",
          headers: { "X-CSRF-Token": csrfToken() },
          credentials: "same-origin",
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          throw new Error(data.error || "request_failed");
        }
        username.textContent = data.username || "";
        password.textContent = data.password || "";
      } catch (requestError) {
        console.error("[vodum] migration credentials load failed");
        error.classList.remove("hidden");
      }
    });
  });
  // Forms with data-confirm are confirmed by the VODUM modal (static/js/confirm-modal.js).
})();
