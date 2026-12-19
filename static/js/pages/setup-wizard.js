(function vodumSetupWizard() {
  // Server step: keep browser password managers out of the address/key fields.
  const url = document.getElementById("wizard_server_url");
  const token = document.getElementById("wizard_server_token");

  if (url && token) {
    const unlock = (field) => {
      field.readOnly = false;
      if (field === url && field.value.includes("@")) {
        field.value = "";
        token.value = "";
      }
    };

    [url, token].forEach((field) => {
      field.addEventListener("pointerdown", () => unlock(field), { once: true });
      field.addEventListener("focus", () => unlock(field), { once: true });
    });

    const clearCredentialAutofill = () => {
      if (url.value.includes("@") || (
        url.value && !url.value.startsWith("http://") && !url.value.startsWith("https://")
      )) {
        url.value = "";
        token.value = "";
      }
    };

    [50, 250, 750, 1500].forEach((delay) => window.setTimeout(clearCredentialAutofill, delay));
  }

  // Localization step: preselect the browser time zone the first time.
  const timezone = document.querySelector("[data-wizard-timezone][data-detect='1']");
  if (timezone) {
    try {
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (detected && Array.from(timezone.options).some((option) => option.value === detected)) {
        timezone.value = detected;
        timezone.dispatchEvent(new Event("change", { bubbles: true }));
      }
    } catch (error) {
      // Keep the saved value.
    }
  }

  // Administrator step: show the QR code only when 2FA is ticked.
  const totpToggle = document.querySelector("[data-wizard-totp-toggle]");
  const totpFields = document.querySelector("[data-wizard-totp-fields]");
  if (totpToggle && totpFields) {
    let rendered = false;
    const syncTotp = () => {
      totpFields.classList.toggle("hidden", !totpToggle.checked);
      const code = totpFields.querySelector("[name='totp_code']");
      if (code) code.required = totpToggle.checked && !totpToggle.disabled;
      const container = document.getElementById("wizard-totp-qr");
      const uri = (document.getElementById("wizard-totp-uri")?.textContent || "").trim();
      if (totpToggle.checked && !rendered && container && uri && window.QRCode) {
        container.innerHTML = "";
        new window.QRCode(container, { text: uri, width: 180, height: 180, correctLevel: window.QRCode.CorrectLevel.M });
        rendered = true;
      }
    };
    totpToggle.addEventListener("change", syncTotp);
    syncTotp();
  }

  // Communications step: only the fields of the ticked channels.
  const channels = Array.from(document.querySelectorAll("[data-wizard-channel]"));
  if (channels.length) {
    const authSelect = document.querySelector("[data-wizard-smtp-auth-select]");
    const syncChannels = () => {
      const ticked = new Set(channels.filter((box) => box.checked).map((box) => box.dataset.wizardChannel));
      document.querySelectorAll("[data-wizard-channel-fields]").forEach((element) => {
        const target = element.dataset.wizardChannelFields;
        const visible = target === "both" ? ticked.size > 1 : ticked.has(target);
        element.classList.toggle("hidden", !visible);
      });
      const method = authSelect ? authSelect.value : "password";
      document.querySelectorAll("[data-wizard-smtp-auth]").forEach((element) => {
        element.classList.toggle("hidden", element.dataset.wizardSmtpAuth !== method);
      });
    };
    channels.forEach((box) => box.addEventListener("change", syncChannels));
    authSelect?.addEventListener("change", syncChannels);
    syncChannels();
  }

  // Plans step: no duration for a lifetime plan.
  document.querySelectorAll("[data-wizard-plan-form]").forEach((form) => {
    const lifetime = form.querySelector("[data-wizard-lifetime]");
    const duration = form.querySelector("[data-wizard-duration]");
    if (!lifetime || !duration) return;
    const syncDuration = () => duration.classList.toggle("hidden", lifetime.checked);
    lifetime.addEventListener("change", syncDuration);
    syncDuration();
  });

  // Assignment step: select every user at once.
  const selectAll = document.querySelector("[data-wizard-select-all]");
  if (selectAll) {
    selectAll.addEventListener("change", () => {
      document.querySelectorAll("input[name='user_ids']").forEach((box) => {
        box.checked = selectAll.checked;
      });
    });
  }
})();
