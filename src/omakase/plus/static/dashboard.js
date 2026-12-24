(() => {
  let loadingTimer = null;
  let loadingStart = 0;
  let navigationTimer = null;
  const busyButtons = new Map();

  const byId = (id) => document.getElementById(id);
  const csrfToken = () =>
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  const jsonHeaders = () => ({
    "Content-Type": "application/json",
    "X-CSRF-Token": csrfToken(),
  });

  function intOrNull(value) {
    const parsed = parseInt(value, 10);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function tickLoading() {
    const elapsed = Math.floor((Date.now() - loadingStart) / 1000);
    const elapsedNode = byId("loading-elapsed");
    const textNode = byId("loading-text");
    if (elapsedNode) elapsedNode.textContent = `${elapsed}s`;
    if (!textNode) return;

    const phases = [
      { at: 0, text: "Finding titles that match your taste…" },
      { at: 15, text: "Your request is working. The shortlist will appear here when ready." },
      { at: 45, text: "Your AI is considering the shortlist. This can take a few minutes." },
      { at: 90, text: "Still working. You can leave this page and return to the same run." },
    ];
    let phase = phases[0];
    for (const nextPhase of phases) {
      if (elapsed >= nextPhase.at) phase = nextPhase;
    }
    textNode.textContent = phase.text;
  }

  function renderResults(data) {
    const container = byId("results-list");
    if (!container || !data || !Array.isArray(data.recommendations)) return;
    container.replaceChildren();
    for (const rec of data.recommendations) {
      const score = Number(rec.predicted_score);
      let scoreClass = "score-mid";
      if (score >= 8) scoreClass = "score-high";
      else if (score < 6) scoreClass = "score-low";

      const card = document.createElement("article");
      card.className = "rec-card";
      const top = document.createElement("div");
      top.className = "rec-card-top";
      const title = document.createElement("h3");
      title.className = "rec-title";
      title.textContent = rec.title || "Untitled recommendation";
      const scoreNode = document.createElement("span");
      scoreNode.className = `score ${scoreClass}`;
      scoreNode.textContent = `${rec.predicted_score}/10`;
      top.append(title, scoreNode);
      card.append(top);
      const reasoning = document.createElement("p");
      reasoning.className = "reasoning";
      reasoning.textContent = rec.reasoning || "";
      card.append(reasoning);
      if (rec.best_match_from_history) {
        const match = document.createElement("p");
        match.className = "match";
        match.append("Pairs with: ");
        const strong = document.createElement("strong");
        strong.textContent = rec.best_match_from_history;
        match.append(strong);
        card.append(match);
      }
      container.append(card);
    }
  }

  function setLoading(active) {
    const button = byId("run-btn");
    const loading = byId("loading");
    if (button) {
      button.disabled = active;
      button.setAttribute("aria-busy", active ? "true" : "false");
    }
    if (loading) loading.hidden = !active;
    if (active) {
      loadingStart = Date.now();
      loadingTimer = window.setInterval(tickLoading, 1000);
      tickLoading();
    } else if (loadingTimer) {
      window.clearInterval(loadingTimer);
      loadingTimer = null;
    }
  }

  function showRunError(message) {
    const error = byId("run-error");
    setLoading(false);
    if (!error) return;
    error.textContent = message;
    error.hidden = false;
    error.tabIndex = -1;
    error.focus();
  }

  async function runRecs(event) {
    event.preventDefault();
    const error = byId("run-error");
    if (error) error.hidden = true;
    setLoading(true);

    const selectedLane = document.querySelector('input[name="lane"]:checked');
    const lane = selectedLane ? selectedLane.value : "best_match";
    const body = JSON.stringify({
      source: byId("run-source").value,
      username: byId("run-username").value,
      mode: byId("run-mode").value,
      count: parseInt(byId("run-count").value, 10),
      temperature: parseFloat(byId("run-temp").value),
      provider: byId("run-provider")?.value || "configured",
      model: byId("run-provider") ? (byId("run-provider").value === "codex" ? byId("run-model").value : "") : byId("run-model").value,
      lane,
      use_planning: lane === "plan_list" || byId("run-planning").checked,
      skip_profile: byId("run-skip").checked,
      max_episodes: parseInt(byId("run-max-episodes")?.value || "0", 10),
      completed_only: byId("run-completed")?.checked || false,
      mood: byId("run-mood")?.value || "",
    });

    let job;
    try {
      const response = await fetch("/plus/api/run", {
        method: "POST",
        headers: jsonHeaders(),
        body,
      });
      job = await response.json();
    } catch (errorStart) {
      showRunError(`Network error starting run: ${errorStart.message}`);
      return;
    }

    if (!job || job.status !== "running" || !job.job_id) {
      showRunError(`Could not start run: ${(job && job.detail) || "unexpected response"}`);
      return;
    }

    pollRun(job);
  }

  function pollRun(job) {
    const deadline = Date.now() + 10 * 60 * 1000;
    let finalCheckDone = false;
    const poll = async () => {
      const timedOut = Date.now() > deadline;
      if (timedOut && finalCheckDone) {
        showRunError("Run is taking unusually long. Refresh the page to check for results.");
        return;
      }
      if (timedOut) finalCheckDone = true;

      let data;
      try {
        const response = await fetch(`/plus/api/run/status/${encodeURIComponent(job.job_id)}`);
        data = await response.json();
      } catch {
        window.setTimeout(poll, 3000);
        return;
      }

      if (data.status === "running") {
        window.setTimeout(poll, 3000);
        return;
      }

      if (data.status === "ok") {
        renderResults(data);
        const successUrl = document.getElementById("run-form")?.dataset.successUrl;
        const runId = intOrNull(data.run_id);
        const destination =
          successUrl === "/plus/discover"
            ? `${successUrl}?run=${encodeURIComponent(runId || "")}`
            : `/plus/discover?run=${encodeURIComponent(runId || "")}`;
        window.location.assign(destination);
        return;
      }

      showRunError(`Recommendation failed: ${data.detail || "unknown error"}`);
    };

    poll();
  }

  function setupRunForm() {
    const form = byId("run-form");
    if (form) {
      form.addEventListener("submit", runRecs);
      if (form.dataset.activeJob) {
        setLoading(true);
        pollRun({ job_id: form.dataset.activeJob });
      }
    }
    const provider = byId("run-provider");
    if (provider) {
      const updateProvider = () => {
        const codex = provider.value === "codex";
        const codexOpts = byId("codex-options");
        const configuredOpts = byId("configured-options");
        if (codexOpts) codexOpts.hidden = !codex;
        if (configuredOpts) configuredOpts.hidden = codex;
      };
      provider.addEventListener("change", updateProvider);
      updateProvider();
    }
  }

  function setupFeedback(root = document) {
    root.querySelectorAll(".btn-feedback").forEach((button) => {
      button.addEventListener("click", async () => {
        const group = button.closest(".feedback-actions");
        if (!group) return;
        const original = button.textContent;
        const scoreNode = group.querySelector("[data-feedback-score]");
        const score =
          button.dataset.feedback === "already_watched" && scoreNode
            ? scoreNode.value || null
            : null;
        button.disabled = true;
        setButtonBusy(button, "Saving…");
        try {
          const response = await fetch("/plus/api/feedback", {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify({
              feedback_type: button.dataset.feedback,
              title: group.dataset.title,
              source: group.dataset.source || "anilist",
              media_id: intOrNull(group.dataset.mediaId),
              imdb_id: group.dataset.imdbId || null,
              run_id: intOrNull(group.dataset.runId),
              score,
            }),
          });
          const data = await response.json();
          if (!response.ok || !data || data.status !== "ok") throw new Error();
          const synced = data.tracker_status === "synced";
          clearButtonBusy(button);
          button.textContent = synced ? "Added to AniList" : "Saved";
          group.dataset.saved = button.dataset.feedback;
          const confirmation =
            data.detail ||
            (synced
              ? "Marked watched on your AniList account."
              : "This signal will shape future recommendations.");
          const resultArea = byId("results-list");
          if (resultArea) {
            resultArea.className = "product-notice";
            resultArea.setAttribute("role", "status");
            resultArea.textContent = confirmation;
          }
          const hub = group.closest(".discover-hub");
          if (hub) {
            const status = hub.querySelector("[data-hub-status]");
            const targetId = String(group.dataset.mediaId || "");
            const targetSource = String(group.dataset.source || "");
            for (const card of hub.querySelectorAll("[data-hub-item], [data-hub-anime]")) {
              const cardId = String(card.dataset.hubItem || card.dataset.hubAnime || "");
              const cardSource = String(card.dataset.hubSource || "anilist");
              if (cardId === targetId && (!targetSource || cardSource === targetSource)) {
                card.remove();
              }
            }
            if (status) {
              status.textContent = confirmation;
              status.focus({ preventScroll: true });
            }
          } else {
            group.closest("article")?.remove();
            if (!resultArea) showActionStatus(group, confirmation, "success");
          }
        } catch {
          clearButtonBusy(button);
          button.disabled = false;
          button.textContent = original;
          showActionStatus(group, "Could not save this action. Try again.", "error");
        }
      });
    });
  }

  function showActionStatus(group, message, state) {
    let status = group.querySelector(".feedback-status");
    if (!status) {
      status = document.createElement("p");
      status.className = "feedback-status";
      status.setAttribute("role", "status");
      group.append(status);
    }
    status.dataset.state = state;
    status.textContent = message;
  }

  function setButtonBusy(button, label) {
    if (!busyButtons.has(button)) busyButtons.set(button, button.textContent);
    button.setAttribute("aria-busy", "true");
    button.classList.add("is-busy");
    button.textContent = label;
  }

  function clearButtonBusy(button, restore = false) {
    button.removeAttribute("aria-busy");
    button.classList.remove("is-busy");
    if (restore && busyButtons.has(button)) button.textContent = busyButtons.get(button);
    busyButtons.delete(button);
  }

  function showNavigationLoading(label = "Loading…") {
    if (navigationTimer !== null) window.clearTimeout(navigationTimer);
    navigationTimer = window.setTimeout(() => {
      const loading = byId("navigation-loading");
      if (!loading) return;
      loading.querySelector(".navigation-loading-label").textContent = label;
      loading.hidden = false;
    }, 140);
  }

  function clearNavigationLoading() {
    window.clearTimeout(navigationTimer);
    navigationTimer = null;
    const loading = byId("navigation-loading");
    if (loading) loading.hidden = true;
  }

  function setupNavigationLoading() {
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest("a[href]");
      if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
      const url = new URL(link.href, location.href);
      if (url.origin !== location.origin || (url.pathname === location.pathname && url.search === location.search)) return;
      showNavigationLoading();
    });
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (event.defaultPrevented || form.id === "run-form" || (form.target && form.target !== "_self")) return;
      if (new URL(form.action, location.href).origin !== location.origin) return;
      if (form.dataset.pendingSubmit) { event.preventDefault(); return; }
      form.dataset.pendingSubmit = "true";
      const button = event.submitter;
      const label = button?.dataset.busyLabel || (form.method.toLowerCase() === "get" ? "Loading…" : "Saving…");
      if (button) {
        // Keep the native submitter enabled so its name/value is still submitted.
        button.setAttribute("aria-disabled", "true");
        setButtonBusy(button, label);
      }
      showNavigationLoading(label);
    });
    const resetNavigationState = () => {
      clearNavigationLoading();
      document.querySelectorAll("form[data-pending-submit]").forEach(form => { delete form.dataset.pendingSubmit; });
      for (const button of Array.from(busyButtons.keys())) {
        button.removeAttribute("aria-disabled");
        button.disabled = false;
        clearButtonBusy(button, true);
      }
    };
    window.addEventListener("pagehide", clearNavigationLoading);
    window.addEventListener("pageshow", resetNavigationState);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) resetNavigationState();
    });
  }

  function setupPlanButtons(root = document) {
    root.querySelectorAll(".btn-plan").forEach((button) => {
      button.addEventListener("click", async () => {
        const original = button.textContent;
        const group = button.closest(".feedback-actions, .pick-actions");
        const kind = (button.dataset.kind || "anime").toLowerCase();
        button.disabled = true;
        setButtonBusy(button, "Saving…");
        try {
          let data;
          if (kind === "movie" || kind === "tv") {
            data = await submitTrackPayload({
              kind,
              media_id: intOrNull(button.dataset.mediaId),
              imdb_id: button.dataset.imdbId || null,
              title: button.dataset.title || "",
              status: "planned",
            });
            const hub = button.closest(".discover-hub");
            applyDiscoverPlanBadge(hub, kind, String(button.dataset.mediaId || button.dataset.imdbId || ""));
          } else {
            const response = await fetch("/plus/api/plan", {
              method: "POST",
              headers: jsonHeaders(),
              body: JSON.stringify({
                anilist_id: intOrNull(button.dataset.mediaId),
                title: button.dataset.title,
                status: "PLANNING",
              }),
            });
            data = await response.json();
            if (
              !response.ok ||
              !data ||
              !["ok", "already_planned"].includes(data.status)
            ) {
              throw new Error(data?.detail || "Could not add to plan");
            }
          }
          clearButtonBusy(button);
          button.textContent = data.status === "already_planned" ? "Already saved" : "Saved to watchlist";
          if (group) showActionStatus(group, data.detail || "Saved for later in your watchlist.", "success");
        } catch (error) {
          clearButtonBusy(button);
          button.disabled = false;
          button.textContent = original;
          if (group) showActionStatus(group, error.message, "error");
        }
      });
    });
  }

  let busyFormsPageshowBound = false;
  function setupBusyForms(root = document) {
    root.querySelectorAll("[data-busy-form]").forEach((form) => {
      form.addEventListener("submit", (event) => {
        if (event.defaultPrevented) return;
        const button = form.querySelector("button[type='submit']");
        if (!button) return;
        if (form.hasAttribute("data-single-flight")) {
          if (form.dataset.submitting === "true") { event.preventDefault(); return; }
          form.dataset.submitting = "true";
          button.disabled = true;
        }
        const busyLabel = button.dataset.busyLabel;
        if (busyLabel) setButtonBusy(button, busyLabel);
      });
    });
    if (!busyFormsPageshowBound) {
      busyFormsPageshowBound = true;
      window.addEventListener("pageshow", (event) => {
        if (!event.persisted) return;
        document.querySelectorAll('form[data-single-flight][data-submitting="true"]').forEach((form) => {
          delete form.dataset.submitting;
          const button = form.querySelector("button[type='submit']");
          if (button) { button.disabled = false; clearButtonBusy(button, true); }
        });
      });
    }
  }

  function setupPosterFallbacks(root = document) {
    root.querySelectorAll("[data-poster]").forEach((image) => {
      const unavailable = () => {
        const fallback = image.dataset.posterFallback;
        if (fallback && fallback !== image.getAttribute("src")) {
          delete image.dataset.posterFallback;
          image.src = fallback;
          return;
        }
        image.hidden = true;
        image.closest(".poster-frame")?.classList.add("poster-unavailable");
      };
      image.addEventListener("error", unavailable);
      const checkLoaded = () => {
        if (!image.naturalWidth || (image.dataset.posterFallback && image.naturalWidth < 16)) unavailable();
      };
      image.addEventListener("load", checkLoaded);
      if (image.complete) checkLoaded();
    });
  }

  function setupAccountMenu() {
    document.querySelectorAll("[data-account-menu], [data-library-context]").forEach((menu) => {
      document.addEventListener("click", (event) => {
        if (menu.open && !menu.contains(event.target)) menu.open = false;
      });
      menu.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        menu.open = false;
        menu.querySelector("summary")?.focus();
      });
      menu.addEventListener("focusout", (event) => {
        if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
      });
      window.addEventListener("pagehide", () => { menu.open = false; });
      document.addEventListener("visibilitychange", () => { if (document.hidden) menu.open = false; });
    });
  }

  function setupCompletedSelection() {
    const form = document.querySelector(".completed-cleanup-selection");
    if (!form) return;
    const choices = Array.from(form.querySelectorAll('input[data-cleanup-select], input[name="monitor_id"]'));
    const button = form.querySelector('button[type="submit"]');
    const toggleAll = form.querySelector('[data-cleanup-select-all]');
    if (!button || choices.length === 0) return;
    const idleLabel = button.textContent;
    const update = () => {
      const count = choices.filter((choice) => choice.checked).length;
      button.disabled = count === 0;
      button.textContent = count
        ? `Clean up ${count} selected title${count === 1 ? "" : "s"}`
        : idleLabel;
      if (toggleAll) {
        toggleAll.textContent = count === choices.length ? "Clear selection" : "Select all";
      }
    };
    choices.forEach((choice) => choice.addEventListener("change", update));
    if (toggleAll) {
      toggleAll.addEventListener("click", () => {
        const selectAll = choices.some((choice) => !choice.checked);
        choices.forEach((choice) => {
          choice.checked = selectAll;
        });
        update();
      });
    }
    update();
  }

  function setupBulkChoices() {
    const status = byId("bulk-selection-status");
    const choices = Array.from(document.querySelectorAll(".choice-option input[type='radio']"));
    if (!status || choices.length === 0) return;
    const update = () => {
      const groups = new Set(choices.map((choice) => choice.name));
      const resolved = new Set(choices.filter((choice) => choice.checked).map((choice) => choice.name));
      status.textContent =
        resolved.size === groups.size
          ? "Every uncertain request now has an exact title. Ready to confirm."
          : `${groups.size - resolved.size} ambiguous request${groups.size - resolved.size === 1 ? "" : "s"} still need a choice.`;
    };
    choices.forEach((choice) => choice.addEventListener("change", update));
    update();
  }

  function setupLocalDateTimes(root = document) {
    const formatter = new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      second: "2-digit",
      timeZoneName: "short",
    });
    const compact = new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    const day = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
    root.querySelectorAll("[data-local-datetime]").forEach((node) => {
      const raw = node.dataset.localDatetime?.trim();
      if (!raw) return;
      const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw);
      const isoValue = hasTimezone ? raw : `${raw.replace(" ", "T")}Z`;
      const date = new Date(isoValue);
      if (Number.isNaN(date.getTime())) return;
      node.dateTime = date.toISOString();
      const format = node.hasAttribute("data-local-datetime-day") ? day
        : node.hasAttribute("data-local-datetime-compact") ? compact : formatter;
      node.textContent = format.format(date);
      node.title = `${formatter.format(date)} · ${date.toISOString().replace(".000Z", "Z")} · shown in your local timezone`;
    });
  }

  document.addEventListener("omakase:rows-ready", ({ detail }) => setupLocalDateTimes(detail));

  function removeDiscoverCards(hub, source, targetId) {
    if (!hub) return;
    for (const card of hub.querySelectorAll("[data-hub-item], [data-hub-anime]")) {
      const cardId = String(card.dataset.hubItem || card.dataset.hubAnime || "");
      const cardSource = String(card.dataset.hubSource || "anilist");
      if (cardId === targetId && (!source || cardSource === source)) {
        card.remove();
      }
    }
  }

  function applyDiscoverPlanBadge(hub, source, targetId) {
    if (!hub) return;
    for (const card of hub.querySelectorAll("[data-hub-item], [data-hub-anime]")) {
      const cardId = String(card.dataset.hubItem || card.dataset.hubAnime || "");
      const cardSource = String(card.dataset.hubSource || "anilist");
      if (cardId !== targetId || (source && cardSource !== source)) continue;
      const poster = card.querySelector(".hub-poster");
      if (poster && !poster.querySelector(".hub-badge")) {
        const badge = document.createElement("span");
        badge.className = "hub-badge";
        badge.textContent = "Saved";
        poster.append(badge);
      }
      card.querySelector(".btn-plan")?.remove();
    }
  }

  async function submitTrackPayload(payload) {
    const response = await fetch("/plus/api/discover/track", {
      method: "POST",
      headers: jsonHeaders(),
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data || data.status !== "ok") {
      throw new Error(data?.detail || "Could not save tracking update.");
    }
    return data;
  }

  function setupTrackControls() {
    const modal = document.querySelector("[data-track-modal]");
    const form = modal?.querySelector("[data-track-modal-form]");
    const heading = modal?.querySelector("[data-track-heading]");
    const kindLabel = modal?.querySelector("[data-track-kind-label]");
    const statusSelect = modal?.querySelector("[data-track-status]");
    const progressField = modal?.querySelector("[data-track-progress-field]");
    const progressInput = modal?.querySelector("[data-track-progress]");
    const capLabel = modal?.querySelector("[data-track-episode-cap]");
    const scoreInput = modal?.querySelector("[data-track-score]");
    const statusMsg = modal?.querySelector("[data-track-status-message]");
    const saveBtn = modal?.querySelector("[data-track-save]");
    const dismissBtn = modal?.querySelector("[data-track-dismiss]");
    const cancelBtn = modal?.querySelector("[data-track-cancel]");
    const closeBtn = modal?.querySelector("[data-track-close]");

    let activeState = null;

    function closeModal() {
      if (!modal) return;
      if (typeof modal.close === "function" && modal.open) modal.close();
      else modal.removeAttribute("open");
      if (activeState?.trigger && typeof activeState.trigger.focus === "function") {
        activeState.trigger.focus({ preventScroll: true });
      }
      activeState = null;
    }

    function setModalMessage(text, error = false) {
      if (!statusMsg) return;
      statusMsg.textContent = text;
      statusMsg.dataset.state = error ? "error" : "success";
      statusMsg.hidden = !text;
    }

    function populateStatusOptions(kind, selectedStatus) {
      if (!statusSelect) return;
      const options = kind === "anime"
        ? [
            ["completed", "Completed"],
            ["watching", "Watching"],
            ["planned", "Plan to Watch"],
            ["paused", "Paused"],
            ["dropped", "Dropped"],
          ]
        : [
            ["completed", "Completed"],
            ["watching", "Watching"],
            ["planned", "Plan to Watch"],
            ["dropped", "Dropped"],
          ];
      statusSelect.replaceChildren();
      for (const [value, label] of options) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        if (value === selectedStatus) option.selected = true;
        statusSelect.append(option);
      }
      if (!selectedStatus && statusSelect.options.length) {
        statusSelect.value = "completed";
      }
      window.omakaseSyncSelect?.(statusSelect);
    }

    function syncCompletedProgress(total) {
      if (!statusSelect || !progressInput) return;
      if (statusSelect.value === "completed" && total && (!progressInput.value || progressInput.value === "0")) {
        progressInput.value = String(total);
      }
    }

    document.addEventListener("click", (event) => {
      const trigger = event.target.closest?.("[data-track-open]");
      if (!trigger || !modal || !form) return;
      event.preventDefault();
      const kind = trigger.dataset.kind || "anime";
      const total = intOrNull(trigger.dataset.episodes);
      activeState = {
        kind,
        media_id: intOrNull(trigger.dataset.mediaId),
        imdb_id: trigger.dataset.imdbId || null,
        title: trigger.dataset.title || "",
        episode_total: total,
        trigger,
        hub: trigger.closest(".discover-hub"),
      };
      if (kindLabel) {
        kindLabel.textContent = kind === "anime" ? "AniList & Omakase" : (kind === "movie" ? "Movies" : "TV Shows");
      }
      if (heading) heading.textContent = activeState.title || "Track & rate";
      populateStatusOptions(kind, trigger.dataset.status || "completed");
      if (progressField) progressField.hidden = kind !== "anime";
      if (progressInput) {
        progressInput.value = trigger.dataset.progress || (statusSelect?.value === "completed" && total ? String(total) : "0");
        if (total) progressInput.max = String(total);
        else progressInput.removeAttribute("max");
      }
      if (capLabel) capLabel.textContent = total ? `/ ${total}` : "";
      if (scoreInput) {
        scoreInput.value = trigger.dataset.score || "";
        window.omakaseSyncRating?.(scoreInput);
      }
      setModalMessage("");
      if (saveBtn) { saveBtn.disabled = false; clearButtonBusy(saveBtn); saveBtn.textContent = "Save"; }
      if (dismissBtn) { dismissBtn.disabled = false; clearButtonBusy(dismissBtn); dismissBtn.textContent = "Not interested"; }
      if (typeof modal.showModal === "function") modal.showModal();
      else modal.setAttribute("open", "");
    });

    if (statusSelect) {
      statusSelect.addEventListener("change", () => {
        if (activeState?.kind === "anime") syncCompletedProgress(activeState.episode_total);
      });
    }

    if (form) {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!activeState) return;
        const statusVal = statusSelect ? statusSelect.value : "completed";
        const progressVal = activeState.kind === "anime" && progressInput ? intOrNull(progressInput.value) : null;
        const scoreVal = scoreInput && scoreInput.value !== "" ? parseFloat(scoreInput.value) : null;
        if (saveBtn) { saveBtn.disabled = true; setButtonBusy(saveBtn, "Saving…"); }
        setModalMessage("");
        try {
          const data = await submitTrackPayload({
            kind: activeState.kind,
            media_id: activeState.media_id,
            imdb_id: activeState.imdb_id,
            title: activeState.title,
            status: statusVal,
            progress: progressVal,
            episode_total: activeState.episode_total,
            score: Number.isFinite(scoreVal) ? scoreVal : null,
          });
          const source = activeState.kind === "anime" ? "anilist" : activeState.kind;
          const targetId = String(activeState.media_id || activeState.imdb_id || "");
          if (data.remove_from_for_you) {
            removeDiscoverCards(activeState.hub, source, targetId);
          } else if (data.saved_to_watchlist) {
            applyDiscoverPlanBadge(activeState.hub, source, targetId);
          }
          const hubStatus = activeState.hub?.querySelector("[data-hub-status]");
          if (hubStatus) {
            hubStatus.textContent = data.detail || "Saved.";
            hubStatus.focus({ preventScroll: true });
          }
          closeModal();
        } catch (err) {
          setModalMessage(err.message || "Could not save tracking update.", true);
          if (saveBtn) { saveBtn.disabled = false; clearButtonBusy(saveBtn); saveBtn.textContent = "Save"; }
        }
      });
    }

    if (dismissBtn) {
      dismissBtn.addEventListener("click", async () => {
        if (!activeState) return;
        dismissBtn.disabled = true;
        setButtonBusy(dismissBtn, "Saving…");
        setModalMessage("");
        try {
          const data = await submitTrackPayload({
            kind: activeState.kind,
            media_id: activeState.media_id,
            imdb_id: activeState.imdb_id,
            title: activeState.title,
            status: "not_for_me",
          });
          const source = activeState.kind === "anime" ? "anilist" : activeState.kind;
          removeDiscoverCards(activeState.hub, source, String(activeState.media_id));
          const hubStatus = activeState.hub?.querySelector("[data-hub-status]");
          if (hubStatus) {
            hubStatus.textContent = data.detail || "Hidden from For You.";
            hubStatus.focus({ preventScroll: true });
          }
          closeModal();
        } catch (err) {
          setModalMessage(err.message || "Could not hide title.", true);
          dismissBtn.disabled = false;
          clearButtonBusy(dismissBtn);
          dismissBtn.textContent = "Not interested";
        }
      });
    }

    if (cancelBtn) cancelBtn.addEventListener("click", closeModal);
    if (closeBtn) closeBtn.addEventListener("click", closeModal);
    modal?.addEventListener("cancel", (event) => { event.preventDefault(); closeModal(); });
    modal?.addEventListener("click", (event) => { if (event.target === modal) closeModal(); });

    document.querySelectorAll("[data-catalog-track-form]").forEach((inlineForm) => {
      const inlineSelect = inlineForm.querySelector('select[name="status"]');
      const inlineProgress = inlineForm.querySelector('input[name="progress"]');
      const total = intOrNull(inlineForm.dataset.episodeTotal);
      inlineSelect?.addEventListener("change", () => {
        if (inlineSelect.value === "completed" && inlineProgress && total && (!inlineProgress.value || inlineProgress.value === "0")) {
          inlineProgress.value = String(total);
        }
      });
      inlineForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = inlineForm.querySelector('button[type="submit"]');
        const statusVal = inlineSelect ? inlineSelect.value : "watching";
        const progressVal = inlineProgress ? intOrNull(inlineProgress.value) : null;
        const scoreEl = inlineForm.querySelector('input[name="score"]');
        const scoreVal = scoreEl && scoreEl.value !== "" ? parseFloat(scoreEl.value) : null;
        if (button) { button.disabled = true; setButtonBusy(button, "Saving…"); }
        try {
          const data = await submitTrackPayload({
            kind: inlineForm.dataset.kind || "anime",
            media_id: intOrNull(inlineForm.dataset.mediaId),
            title: inlineForm.dataset.title || "",
            status: statusVal,
            progress: progressVal,
            episode_total: total,
            score: Number.isFinite(scoreVal) ? scoreVal : null,
          });
          const summary = document.querySelector("[data-catalog-watch-summary]");
          if (summary) {
            const labelMap = {
              watching: "Watching",
              completed: "Completed",
              planned: "Planned",
              paused: "Paused",
              dropped: "Dropped",
            };
            let text = labelMap[statusVal] || statusVal;
            if (progressVal !== null && progressVal > 0) {
              text += ` ${progressVal}${total ? `/${total}` : ""}`;
            }
            if (Number.isFinite(scoreVal)) text += ` · Rating ${scoreVal}/10`;
            summary.textContent = text;
          }
          showActionStatus(inlineForm, data.detail || "Saved.", "success");
        } catch (err) {
          showActionStatus(inlineForm, err.message || "Could not save.", "error");
        } finally {
          if (button) { button.disabled = false; clearButtonBusy(button); button.textContent = "Save"; }
        }
      });
    });

    document.querySelectorAll("[data-detail-dismiss]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        setButtonBusy(btn, "Saving…");
        const kind = btn.dataset.kind || "anime";
        try {
          await submitTrackPayload({
            kind,
            media_id: intOrNull(btn.dataset.mediaId),
            imdb_id: btn.dataset.imdbId || null,
            title: btn.dataset.title || "",
            status: "not_for_me",
          });
          clearButtonBusy(btn);
          btn.textContent = "Hidden from For You";
          const tab = kind === "movie" ? "movies" : kind;
          window.setTimeout(() => {
            window.location.assign(`/plus/discover?kind=${encodeURIComponent(tab)}&message=${encodeURIComponent("Hidden from For You.")}`);
          }, 250);
        } catch {
          btn.disabled = false;
          clearButtonBusy(btn, true);
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll('[data-open-details]').forEach((link) => {
      link.addEventListener('click', () => {
        const panel = document.getElementById(link.hash.slice(1));
        if (panel instanceof HTMLDetailsElement) {
          panel.open = true;
          panel.querySelector('summary')?.focus({ preventScroll: true });
        }
      });
    });
    if (location.hash === '#watch-tracking') {
      const panel = document.getElementById('watch-tracking');
      if (panel) panel.open = true;
    }
    setupRunForm();
    setupFeedback();
    setupTrackControls();
    setupPlanButtons();
    setupBusyForms();
    setupNavigationLoading();
    setupPosterFallbacks();
    setupAccountMenu();
    setupCompletedSelection();
    setupBulkChoices();
    setupLocalDateTimes();
    setupLiveCollectionFilter();
  });

  function setupLiveCollectionFilter() {
    document.querySelectorAll("[data-collection-live-form]").forEach((form) => {
      const input = form.querySelector("[data-collection-live-input]");
      const submitBtn = form.querySelector("[data-collection-live-submit]");
      const grid = document.querySelector(".catalog-poster-grid");
      if (!input || !grid) return;

      const cards = Array.from(grid.querySelectorAll(".catalog-card"));
      if (!cards.length) return;

      const kind = form.dataset.collectionKind || "anime";
      const nounMap = {
        anime: ["title", "titles"],
        movies: ["movie", "movies"],
        tv: ["show", "shows"],
      };
      const nouns = nounMap[kind] || ["result", "results"];
      const liveCount = form.querySelector("[data-collection-live-count]");
      const sectionCount = document.querySelector(".movie-result-count");
      const typeSelect = form.querySelector('select[name="content_type"]');
      const stateSelect = form.querySelector('select[name="state"]');
      const lifecycleSelect = form.querySelector('select[name="lifecycle"]');
      const providerSelect = form.querySelector('select[name="provider"]');
      const applyBtn = form.querySelector('.watchlist-extra-filters button[type="submit"]');

      // Hide the secondary apply button when live JS filtering handles changes;
      // keep the primary search button intact for full-collection server queries and keyboard order.
      if (applyBtn) applyBtn.hidden = true;

      let emptyBox = document.querySelector("[data-collection-filter-empty]");
      if (!emptyBox) {
        emptyBox = document.createElement("p");
        emptyBox.className = "collection-filter-empty";
        emptyBox.dataset.collectionFilterEmpty = "1";
        emptyBox.textContent = "No matching titles in this view.";
        emptyBox.hidden = true;
        grid.after(emptyBox);
      }

      const canClientFilterFilters = () =>
        (!lifecycleSelect || lifecycleSelect.value === "all") &&
        (!providerSelect || providerSelect.value === "all");

      const applyLive = () => {
        const needle = input.value.trim().toLowerCase();
        const typeVal = typeSelect ? typeSelect.value : "all";
        const stateVal = stateSelect ? stateSelect.value : "all";
        let visible = 0;

        for (const card of cards) {
          const text = (card.dataset.collectionSearch || card.textContent || "").toLowerCase();
          const cardType = card.dataset.collectionType || "all";
          const cardState = card.dataset.collectionState || "all";

          const matchesQuery = !needle || text.includes(needle);
          const matchesType = !typeSelect || typeVal === "all" || cardType === typeVal;
          const matchesState = !stateSelect || stateVal === "all" || cardState === stateVal;
          const show = matchesQuery && matchesType && matchesState;
          card.hidden = !show;
          if (show) visible += 1;
        }

        if (liveCount) {
          liveCount.textContent = `${visible} ${visible === 1 ? "result" : "results"}`;
        }
        if (sectionCount) {
          sectionCount.textContent = `${visible} ${visible === 1 ? nouns[0] : nouns[1]}`;
        }
        emptyBox.hidden = visible > 0;
      };

      input.addEventListener("input", applyLive);
      if (typeSelect) {
        typeSelect.addEventListener("change", () => {
          if (canClientFilterFilters()) {
            applyLive();
          } else {
            form.submit();
          }
        });
      }
      if (stateSelect) {
        stateSelect.addEventListener("change", () => {
          if (canClientFilterFilters()) {
            applyLive();
          } else {
            form.submit();
          }
        });
      }
      if (lifecycleSelect) {
        lifecycleSelect.addEventListener("change", () => form.submit());
      }
      if (providerSelect) {
        providerSelect.addEventListener("change", () => form.submit());
      }
    });
  }

  document.addEventListener('omakase:rows-ready', event => {
    setupFeedback(event.detail);
    setupPlanButtons(event.detail);
    setupBusyForms(event.detail);
    setupPosterFallbacks(event.detail);
  });

  window.runRecs = runRecs;
})();
