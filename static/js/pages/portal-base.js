(function vodumPortalBase() {
  const header = document.querySelector("[data-portal-header]");
  const menuToggle = header?.querySelector("[data-portal-menu-toggle]");
  if (menuToggle) {
    const mobile = window.matchMedia("(max-width: 767px)");
    const menu = header.querySelector("#portal-navigation");
    const menuIsOpen = () => menuToggle.getAttribute("aria-expanded") === "true";
    const setMenuOpen = (open) => {
      header.toggleAttribute("data-portal-menu-open", open);
      menuToggle.setAttribute("aria-expanded", String(open));
    };
    menuToggle.addEventListener("click", () => {
      setMenuOpen(!menuIsOpen());
      if (menuIsOpen()) {
        const activeLink = menu.querySelector('[aria-current="page"]:not([data-portal-primary])');
        (activeLink || menu.querySelector("a:not([data-portal-primary]), button"))?.focus();
      }
    });
    header.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mobile.matches && menuIsOpen()) {
        event.preventDefault();
        setMenuOpen(false);
        menuToggle.focus();
      }
    });
    document.addEventListener("pointerdown", (event) => {
      if (menuIsOpen() && !header.contains(event.target)) setMenuOpen(false);
    });
    mobile.addEventListener("change", (event) => {
      if (!event.matches) setMenuOpen(false);
    });
    header.setAttribute("data-portal-menu-ready", "");
  }

  // Header profile bubble: one menu open at a time, closed by Escape or a tap outside.
  const account = document.querySelector("[data-portal-account]");
  if (account) {
    account.addEventListener("toggle", () => {
      if (account.open) menuToggle?.getAttribute("aria-expanded") === "true" && menuToggle.click();
    });
    menuToggle?.addEventListener("click", () => {
      if (menuToggle.getAttribute("aria-expanded") === "true") account.open = false;
    });
    document.addEventListener("pointerdown", (event) => {
      if (account.open && !account.contains(event.target)) account.open = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && account.open) {
        account.open = false;
        account.querySelector("summary")?.focus();
      }
    });
  }
  document.querySelectorAll("[data-portal-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(button.dataset.portalCopy || "");
        const label = button.textContent;
        button.textContent = button.dataset.copiedLabel || "✓";
        window.setTimeout(() => { button.textContent = label; }, 1500);
      } catch { /* clipboard refused: the name stays readable */ }
    });
  });

  // Avatar or poster missing or unreachable: keep the initials or the icon underneath.
  document.querySelectorAll("img[data-portal-avatar], img[data-journal-poster]").forEach((image) => {
    const hide = () => image.remove();
    if (image.complete && image.naturalWidth === 0) hide();
    else image.addEventListener("error", hide, { once: true });
  });

  // Invite a friend window (Home and Subscription).
  const inviteDialog = document.querySelector("[data-invite-dialog]");
  if (inviteDialog && typeof inviteDialog.showModal === "function") {
    document.querySelectorAll("[data-invite-open]").forEach((button) => {
      button.addEventListener("click", () => {
        inviteDialog.showModal();
        inviteDialog.querySelector('input[name="email"]')?.focus();
      });
    });
    inviteDialog.querySelectorAll("[data-invite-close]").forEach((button) => {
      button.addEventListener("click", () => inviteDialog.close());
    });
    inviteDialog.addEventListener("click", (event) => {
      if (event.target === inviteDialog) inviteDialog.close();
    });
  }

  document.querySelectorAll("[data-admin-preview] form").forEach((form) => {
    form.addEventListener("submit", (event) => event.preventDefault());
  });

  // Closed banners stay hidden in this browser until the admin edits them.
  const bannerKey = (banner) => `vodum.portal.banner.${banner.dataset.portalBanner}`;
  const readStorage = (key) => { try { return window.localStorage.getItem(key); } catch { return null; } };
  const writeStorage = (key, value) => { try { window.localStorage.setItem(key, value); } catch { /* private mode */ } };
  document.querySelectorAll("[data-portal-banner]").forEach((banner) => {
    const close = banner.querySelector("[data-portal-banner-close]");
    if (!close) return;
    const version = banner.dataset.portalBannerVersion || "";
    if (readStorage(bannerKey(banner)) === version) banner.hidden = true;
    close.addEventListener("click", () => {
      writeStorage(bannerKey(banner), version);
      banner.hidden = true;
    });
  });

  const modal = document.querySelector("[data-payment-modal]");
  const openButton = document.querySelector("[data-payment-open]");
  if (!modal || !openButton) return;

  const closeButton = modal.querySelector("[data-payment-close]");
  const show = () => {
    modal.classList.remove("hidden");
    modal.classList.add("flex");
    closeButton?.focus();
  };
  const hide = () => {
    modal.classList.add("hidden");
    modal.classList.remove("flex");
    openButton.focus();
  };

  openButton.addEventListener("click", show);
  modal.querySelectorAll("[data-payment-close]").forEach((button) => {
    button.addEventListener("click", hide);
  });
  modal.addEventListener("click", (event) => {
    if (event.target === modal) hide();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !modal.classList.contains("hidden")) hide();
  });
})();
