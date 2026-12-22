(() => {
  'use strict';
  const interval = 60_000;
  const requestSpacing = 16_000;
  const selector = '[data-request-refresh]';
  const formatter = new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
  let busy = false;
  let nextRead = 0;

  function text(container, selector, value) {
    const node = container.querySelector(selector);
    if (node && typeof value === 'string' && node.textContent !== value) node.textContent = value;
  }

  function renderTimeline(timeline, entries) {
    if (timeline && Array.isArray(entries)) {
      const steps = entries.slice(0, 8).map((step, index, all) => {
        const item = document.createElement('li');
        if (index === all.length - 1) item.setAttribute('aria-current', 'step');
        const dot = document.createElement('span');
        dot.className = 'request-timeline-dot';
        dot.setAttribute('aria-hidden', 'true');
        const label = document.createElement('span');
        label.className = 'request-timeline-label';
        label.textContent = step.label;
        item.append(dot, label);
        const date = Date.parse(step.occurred_at);
        if (Number.isFinite(date)) {
          const time = document.createElement('time');
          time.dateTime = new Date(date).toISOString();
          time.textContent = formatter.format(date);
          item.append(time);
        }
        return item;
      });
      timeline.replaceChildren(...steps);
    }
  }

  function renderTime(node, value, fallback) {
    if (!node) return;
    const date = Date.parse(value);
    if (!Number.isFinite(date)) {
      node.textContent = fallback;
      return;
    }
    const time = document.createElement('time');
    time.dateTime = new Date(date).toISOString();
    time.textContent = formatter.format(date);
    node.replaceChildren(time);
  }

  function renderDetail(container, payload) {
    const identity = container.dataset.requestIdentity;
    const entries = payload.identity ? [payload]
      : (payload.categories || []).flatMap(category => category.requests || []);
    const status = entries.find(item => item.identity === identity);
    if (!status) return;

    const node = selector => container.querySelector(selector);
    const labelNode = node('[data-request-label]');
    if (labelNode) {
      labelNode.textContent = status.display_label || status.status_label || '';
      if (status.display_tone) labelNode.dataset.statusTone = status.display_tone;
    }
    text(container, '[data-request-detail]', status.display_detail || status.detail);
    text(container, '[data-request-manual]', status.manual_note);
    const sublineWrap = node('[data-request-subline-wrap]');
    const subline = node('[data-request-subline]');
    if (sublineWrap && subline) {
      const subtext = typeof status.display_subline === 'string' ? status.display_subline : '';
      subline.textContent = subtext;
      sublineWrap.hidden = !subtext;
    }
    const progressWrap = node('[data-request-progress]');
    const progressBar = node('[data-request-progress-bar]');
    const progressText = node('[data-request-progress-text]');
    if (progressWrap && progressBar && progressText && status.progress) {
      const maxVal = Number(status.progress.expected || 100);
      const curVal = Number(status.progress.ready || 0);
      progressBar.max = maxVal > 0 ? maxVal : 100;
      progressBar.value = curVal;
      const pct = Number(status.progress.percent || 0);
      const aired = Number(status.progress.aired || 0);
      progressText.textContent = status.progress.is_movie
        ? `${curVal} / 1 film · ${pct}%`
        : `${curVal} / ${status.progress.expected} episodes · ${pct}%` +
          (aired > 0 && aired < Number(status.progress.expected || 0) ? ` (${aired} aired)` : '');
      progressWrap.hidden = false;
    }
    renderTime(node('[data-request-checked]'), status.last_checked_at, 'Not yet');
    renderTime(node('[data-request-confirmed]'), status.last_confirmed_at, 'Not yet');
    const searchPanel = node('[data-request-search]');
    if (searchPanel) {
      const transfer = node('[data-request-transfer]');
      transfer.hidden = !status.fallback_transfer?.headline;
      transfer.textContent = status.fallback_transfer?.headline || '';
      if (status.fallback_search) {
        const search = status.fallback_search;
        text(searchPanel, '[data-request-search-headline]', search.headline);
        renderTime(node('[data-request-search-checked]'), search.checked_at, '');
        node('[data-request-search-time]').hidden = !search.checked_at;
        const changed = (search.checked_at || '') !== searchPanel.dataset.requestEvidenceAt;
        const releaseList = searchPanel.querySelector('.requests-evidence');
        if (releaseList && !releaseList.contains(document.activeElement)) releaseList.hidden = changed;
        node('[data-request-evidence-reload]').hidden = !changed;
      }
    }
    for (const stage of status.stages || []) {
      const item = [...container.querySelectorAll('[data-stage]')]
        .find(item => item.dataset.stage === stage.stage);
      if (!item) continue;
      item.dataset.state = stage.state;
      if (stage.state === 'current') item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
      text(item, '.request-timeline-label', stage.label);
      const fallback = {pending: 'not yet', unknown: 'not confirmed'};
      renderTime(item.querySelector('[data-request-stage-time]'), stage.occurred_at, fallback[stage.state] || '');
    }

    const stop = node('[data-stopped-at]');
    stop.hidden = !status.stopped_at;
    stop.dataset.stoppedAt = status.stopped_at || '';
    text(stop, '[data-request-stop-label]', status.stage_label);
    const reason = stop.querySelector('[data-request-stop-reason]');
    reason.textContent = (status.unknown_reason ? status.reason_text : status.reason) || '';
    reason.classList.toggle('requests-unknown', Boolean(status.unknown_reason));
    reason.toggleAttribute('data-unknown-reason', Boolean(status.unknown_reason));
    reason.toggleAttribute('data-verified-reason', !status.unknown_reason);
    const rejections = stop.querySelector('[data-request-rejections]');
    const count = status.candidates_rejected;
    rejections.hidden = !count;
    rejections.textContent = count
      ? 'The acquisition service rejected ' + count + ' candidate' + (count === 1 ? '' : 's') + ' before it stopped.'
      : '';

    node('[data-request-check]').hidden = !status.can_check;
    node('[data-request-retry]').hidden = !status.can_retry;
    node('[data-request-no-action]').hidden = status.can_check || status.can_retry;
    const next = node('[data-request-next]');
    next.hidden = !status.next_action || status.next_action.kind === 'check';
    next.querySelector('[data-request-next-text]').textContent = status.next_action
      ? [status.next_action.label, status.next_action.reason].filter(Boolean).join(' · ')
      : '';
    const milestones = node('[data-request-milestones]');
    milestones.hidden = !status.timeline?.length;
    renderTimeline(milestones.querySelector('.request-timeline'), status.timeline);
    if (status.category === 'history') delete container.dataset.requestRefresh;
  }

  function render(container, status) {
    if (container.dataset.requestIdentity) {
      renderDetail(container, status);
      return;
    }
    text(container, '[data-request-label]', status.label);
    text(container, '[data-request-detail]', status.detail);
    const availability = container.querySelector('[data-movie-availability]');
    if (availability && status.availability) {
      text(availability, '[data-availability-label]', status.availability.label);
      text(availability, '[data-availability-detail]', status.availability.detail);
      availability.dataset.statusTone = status.availability.tone;
    }
    renderTimeline(container.querySelector('.request-timeline'), status.timeline);
    if (status.can_check === false) {
      delete container.dataset.requestRefresh;
      const check = container.querySelector('[data-request-check]');
      if (check && !check.contains(document.activeElement)) check.hidden = true;
      const actions = container.closest('.movie-detail-copy')?.querySelector('[data-request-play-slot]');
      if (actions && typeof status.play_url === 'string' && /^\/plus\/watch\/title\/movie\/tt\d+\?play=1$/.test(status.play_url)) {
        const play = document.createElement('a');
        play.className = 'button button-primary';
        play.href = status.play_url;
        play.textContent = 'Play movie';
        actions.prepend(play);
        container.querySelector('.movie-detail-status')?.setAttribute('data-status-tone', 'ready');
      }
    }
  }

  async function refresh() {
    const now = Date.now();
    if (busy || document.hidden || now < nextRead) return;
    const dueAt = item => Number(item.dataset.requestNext || 0);
    const [container] = Array.from(document.querySelectorAll(selector)).filter(item => {
      const disclosure = item.querySelector('.request-progress');
      return (item.dataset.requestIdentity || !disclosure || disclosure.open) && dueAt(item) <= now;
    }).sort((a, b) => dueAt(a) - dueAt(b));
    if (!container) return;
    busy = true;
    nextRead = now + requestSpacing;
    container.dataset.requestNext = String(now + interval);
    try {
      const response = await fetch(container.dataset.requestRefresh, {
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(8000),
      });
      if (response.status === 429) {
        const retryAfter = Number(response.headers.get('Retry-After'));
        const retryMs = retryAfter > 0 ? Math.min(retryAfter * 1000, interval) : requestSpacing;
        nextRead = Math.max(nextRead, Date.now() + retryMs);
        container.dataset.requestNext = String(nextRead);
      }
      if ([401, 403, 404].includes(response.status)) delete container.dataset.requestRefresh;
      if (response.ok && container.isConnected) render(container, await response.json());
    } catch {
      // Short retry backoff after transient wake/network errors instead of 60s lockout.
      container.dataset.requestNext = String(Date.now() + 5_000);
      nextRead = Math.min(nextRead, Date.now() + 5_000);
    } finally {
      busy = false;
    }
  }

  for (const detail of document.querySelectorAll('[data-request-refresh][data-request-identity]')) {
    detail.dataset.requestNext = String(Date.now() + interval);
  }
  let refreshTimer = 0;
  const hasPendingRefresh = () => Boolean(document.querySelector('[data-request-refresh][data-request-identity]'));
  const syncRefreshTimer = () => {
    if (document.hidden || !hasPendingRefresh()) {
      if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = 0; }
    } else if (!refreshTimer) {
      refreshTimer = setInterval(() => {
        if (!hasPendingRefresh()) { clearInterval(refreshTimer); refreshTimer = 0; return; }
        refresh();
      }, 10_000);
      refresh();
    }
  };
  syncRefreshTimer();
  document.addEventListener('visibilitychange', syncRefreshTimer);
  window.addEventListener('pagehide', () => { if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = 0; } });
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    nextRead = 0;
    document.querySelectorAll(selector).forEach(item => { item.dataset.requestNext = '0'; });
    syncRefreshTimer();
  });
  document.addEventListener('toggle', event => {
    if (event.target.matches('.request-progress[open]')) refresh();
  }, true);

  const liveTransfersBox = document.querySelector('[data-request-live-transfers]');
  if (liveTransfersBox) {
    const transfersUrl = liveTransfersBox.dataset.transfersUrl || '/plus/api/transfers/live';
    const rawAliases = [
      liveTransfersBox.dataset.liveTitle || '',
      ...String(liveTransfersBox.dataset.liveAliases || '').split('|'),
    ];
    const normTitle = value => String(value || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const looseTitle = value => normTitle(value).replace(/(.)\1+/g, '$1');
    const aliasPairs = [...new Set(rawAliases.map(normTitle).filter(key => key.length >= 3))]
      .map(key => ({ key, loose: looseTitle(key) }));

    const matchesRequestTitle = itemName => {
      if (!aliasPairs.length) return false;
      const candidate = normTitle(itemName);
      const candidateLoose = looseTitle(itemName);
      return aliasPairs.some(({ key, loose }) => (
        candidate.startsWith(key + ' ') ||
        candidate === key ||
        candidate.includes(key) ||
        (loose.length >= 3 && (candidateLoose.startsWith(loose + ' ') || candidateLoose.includes(loose)))
      ));
    };

    const el = (tag, cls, textValue) => {
      const n = document.createElement(tag);
      if (cls) n.className = cls;
      if (textValue !== undefined) n.textContent = textValue;
      return n;
    };

    const renderTransfers = payload => {
      const allItems = Array.isArray(payload?.items) ? payload.items : [];
      const matching = allItems.filter(row => matchesRequestTitle(row.title) || matchesRequestTitle(row.name));
      if (!matching.length) {
        liveTransfersBox.hidden = true;
        liveTransfersBox.replaceChildren();
        return;
      }
      const fragment = document.createDocumentFragment();
      const head = el('div', 'request-live-transfers-head');
      head.append(el('strong', '', 'Active download' + (matching.length > 1 ? 's' : '') + ` (${matching.length})`));
      fragment.append(head);
      for (const tx of matching.slice(0, 6)) {
        const card = el('div', 'request-live-transfer-row');
        const top = el('div', 'request-live-transfer-top');
        const stateLabel = String(tx.state || tx.state_label || 'Downloading');
        top.append(
          el('span', 'request-live-transfer-name', String(tx.title || tx.name || 'Downloading')),
          el('span', 'request-live-transfer-state', stateLabel + (Number.isFinite(Number(tx.percent)) ? ` · ${Math.round(Number(tx.percent))}%` : ''))
        );
        const bar = document.createElement('progress');
        bar.className = 'om-progress';
        bar.max = 100;
        bar.value = Math.max(0, Math.min(100, Number(tx.percent || 0)));
        const sizeParts = tx.downloaded_label && tx.total_label
          ? `${tx.downloaded_label} / ${tx.total_label}`
          : (tx.size_label || '');
        const speedPart = tx.speed_label && tx.speed_label !== '0 B/s' ? tx.speed_label : '';
        const seedersPart = Number.isFinite(tx.seeders_total)
          ? `${tx.seeders_connected ?? 0}/${tx.seeders_total} seeders`
          : '';
        const metaParts = [
          sizeParts,
          speedPart,
          tx.eta_label ? `ETA ${tx.eta_label}` : '',
          seedersPart,
          tx.problem_reason || '',
          tx.meta,
        ].filter(Boolean);
        card.append(top, bar);
        if (metaParts.length) card.append(el('div', 'request-live-transfer-meta', metaParts.join(' · ')));
        fragment.append(card);
      }
      liveTransfersBox.replaceChildren(fragment);
      liveTransfersBox.hidden = false;
    };

    const pollTransfers = async () => {
      if (document.hidden) return;
      try {
        const res = await fetch(transfersUrl, { credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(6000) });
        if (res.ok && liveTransfersBox.isConnected) renderTransfers(await res.json());
      } catch {
        // Keep last live transfer readout until next poll.
      }
    };
    let pollTimer = 0;
    const syncPollTimer = () => {
      if (document.hidden || !liveTransfersBox.isConnected) {
        if (pollTimer) { clearInterval(pollTimer); pollTimer = 0; }
      } else if (!pollTimer) {
        void pollTransfers();
        pollTimer = setInterval(pollTransfers, 5_000);
      }
    };
    syncPollTimer();
    document.addEventListener('visibilitychange', syncPollTimer);
    window.addEventListener('pagehide', () => { if (pollTimer) { clearInterval(pollTimer); pollTimer = 0; } });
    window.addEventListener('pageshow', event => { if (event.persisted) syncPollTimer(); });
  }
})();
