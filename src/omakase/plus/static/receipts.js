(function () {
  "use strict";

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    const decimals = idx >= 2 ? 2 : 0;
    return `${val.toFixed(decimals)} ${units[idx]}`;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const form = document.querySelector("[data-receipts-form]");
    if (!form) return;

    const domainSelect = form.querySelector("[data-receipts-domain]");
    const statusSelect = form.querySelector("[data-receipts-status]");
    const searchInput = form.querySelector("[data-receipts-search]");
    const submitBtn = form.querySelector("[data-receipts-submit]");
    const resetLink = form.querySelector("[data-receipts-reset]");
    const countLabel = document.querySelector("[data-receipts-count]");
    const emptyState = document.querySelector("[data-receipts-empty]");
    const cards = Array.from(document.querySelectorAll(".receipt-card[data-receipt-domain]"));
    if (!cards.length) return;

    // Live JS filtering takes over cleanly without requiring Filter button clicks.
    if (submitBtn) submitBtn.hidden = true;

    const totalCards = cards.length;

    const applyFilter = () => {
      const domain = domainSelect ? domainSelect.value : "all";
      const status = statusSelect ? statusSelect.value : "all";
      const needle = searchInput ? searchInput.value.trim().toLowerCase() : "";

      let visible = 0;
      let visibleBytes = 0;

      for (const card of cards) {
        const cardDomain = card.dataset.receiptDomain || "";
        const cardStatus = card.dataset.receiptStatus || "";
        const haystack = card.dataset.receiptSearch || "";
        const sizeBytes = Number(card.dataset.receiptBytes || 0);

        const matchDomain = domain === "all" || cardDomain === domain;
        const matchStatus = status === "all" || cardStatus === status;
        const matchQuery = !needle || haystack.includes(needle);
        const show = matchDomain && matchStatus && matchQuery;

        card.hidden = !show;
        if (show) {
          visible += 1;
          visibleBytes += sizeBytes;
        }
      }

      const filtered = domain !== "all" || status !== "all" || needle !== "";
      if (countLabel) {
        const noun = visible === 1 ? "receipt" : "receipts";
        const prefix = filtered ? `${visible} of ${totalCards} ${noun}` : `${visible} ${noun}`;
        countLabel.textContent = `${prefix} · ${formatBytes(visibleBytes)}`;
      }
      if (emptyState) {
        emptyState.hidden = visible > 0;
      }
    };

    if (searchInput) searchInput.addEventListener("input", applyFilter);
    if (domainSelect) domainSelect.addEventListener("change", applyFilter);
    if (statusSelect) statusSelect.addEventListener("change", applyFilter);
    if (resetLink) {
      resetLink.addEventListener("click", (event) => {
        if (!window.location.search) {
          event.preventDefault();
          if (domainSelect) domainSelect.value = "all";
          if (statusSelect) statusSelect.value = "all";
          if (searchInput) searchInput.value = "";
          applyFilter();
        }
      });
    }
  });
})();
