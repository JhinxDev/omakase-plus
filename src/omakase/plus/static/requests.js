(() => {
  'use strict';
  const screen = document.querySelector('[data-requests-screen]');
  if (!screen) return;

  const interval = 60_000;
  const spacing = 16_000;
  const formatter = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  let busy = false;
  let nextRead = Date.now() + interval;

  function setText(node, value) {
    if (node && typeof value === 'string' && node.textContent !== value) node.textContent = value;
  }

  function normTitle(value) {
    return String(value || '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
  }

  // CSP-safe error fallback for transfer source logos rendered server-side.
  for (const img of screen.querySelectorAll('[data-hide-on-error]')) {
    img.addEventListener('error', () => { img.hidden = true; }, { once: true });
  }

  // View mode tablist (By title vs By torrent & file).
  const tabRoot = screen.querySelector('[data-requests-tabs]');
  const tabs = tabRoot ? Array.from(tabRoot.querySelectorAll('[role="tab"]')) : [];
  const panels = tabRoot ? Array.from(tabRoot.querySelectorAll('[role="tabpanel"]')) : [];

  function activateTab(nextTab, { focus = false } = {}) {
    if (!nextTab) return;
    const targetKey = nextTab.dataset.viewTab;
    for (const tab of tabs) {
      const selected = tab === nextTab;
      tab.setAttribute('aria-selected', selected ? 'true' : 'false');
      tab.tabIndex = selected ? 0 : -1;
      tab.toggleAttribute('focusgroupstart', selected);
    }
    for (const panel of panels) {
      const active = panel.dataset.viewPanel === targetKey;
      if (active) {
        panel.removeAttribute('hidden');
        panel.tabIndex = 0;
      } else {
        panel.setAttribute('hidden', 'until-found');
        panel.removeAttribute('tabindex');
      }
    }
    if (focus) nextTab.focus();
  }

  for (const tab of tabs) {
    tab.addEventListener('click', () => activateTab(tab));
    tab.addEventListener('keydown', (event) => {
      const idx = tabs.indexOf(tab);
      if (idx < 0) return;
      let nextIdx = -1;
      if (event.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (event.key === 'Home') nextIdx = 0;
      else if (event.key === 'End') nextIdx = tabs.length - 1;
      if (nextIdx >= 0) {
        event.preventDefault();
        activateTab(tabs[nextIdx], { focus: true });
      }
    });
  }

  for (const panel of panels) {
    panel.addEventListener('beforematch', () => {
      const matchTab = tabs.find((tab) => tab.dataset.viewTab === panel.dataset.viewPanel);
      activateTab(matchTab);
    });
  }

  // Close inline delete confirmation menus on Cancel click or Escape.
  screen.addEventListener('click', (event) => {
    const cancel = event.target.closest('[data-close-delete-menu]');
    if (!cancel) return;
    const menu = cancel.closest('.request-delete-menu');
    if (menu) {
      menu.open = false;
      menu.querySelector('summary')?.focus();
    }
  });

  // Torrent state filter chips inside By torrent & file panel.
  let activeTxFilter = 'all';
  const txFilterButtons = Array.from(screen.querySelectorAll('[data-tx-filter]'));

  function applyTxFilter() {
    const list = screen.querySelector('[data-transfers-list]');
    if (!list) return;
    let visible = 0;
    for (const row of list.querySelectorAll('.transfer-item-row')) {
      const match = activeTxFilter === 'all' || row.dataset.stateCode === activeTxFilter;
      row.hidden = !match;
      if (match) visible += 1;
    }
    const idle = screen.querySelector('[data-transfers-idle]');
    if (idle && list.children.length > 0) {
      idle.hidden = visible > 0;
    }
  }

  for (const btn of txFilterButtons) {
    btn.addEventListener('click', () => {
      activeTxFilter = btn.dataset.txFilter || 'all';
      for (const candidate of txFilterButtons) {
        candidate.setAttribute('aria-pressed', candidate === btn ? 'true' : 'false');
      }
      applyTxFilter();
    });
  }

  function render(payload) {
    let changed = false;
    for (const category of payload.categories || []) {
      const section = screen.querySelector('[data-request-category="' + category.key + '"]');
      if (!section) continue;
      const requests = category.requests || [];
      section.classList.toggle('is-empty', requests.length === 0);
      if (Number(section.dataset.requestCount) !== requests.length) changed = true;
      for (const item of requests) {
        const row = screen.querySelector('[data-request-row="' + item.identity + '"]');
        if (!row || !section.contains(row) || Boolean(row.closest('.req-gone')) !== Boolean(item.removed)) {
          changed = true;
          continue;
        }
        const statusNode = row.querySelector('[data-request-status]');
        setText(statusNode, item.display_label || item.status_label);
        if (statusNode && item.display_tone) {
          statusNode.dataset.statusTone = item.display_tone;
        }
        setText(row.querySelector('[data-request-detail]'), item.display_detail || item.detail);

        const progressWrap = row.querySelector('[data-request-progress]');
        if (progressWrap) {
          if (item.progress && item.progress.expected > 0) {
            progressWrap.hidden = false;
            const bar = progressWrap.querySelector('[data-request-progress-bar]');
            const txt = progressWrap.querySelector('[data-request-progress-text]');
            if (bar) {
              bar.max = Number(item.progress.expected);
              bar.value = Number(item.progress.ready);
            }
            setText(
              txt,
              item.progress.ready + ' / ' + item.progress.expected + ' episodes · ' + item.progress.percent + '%',
            );
          } else {
            progressWrap.hidden = true;
          }
        }

        const sublineWrap = row.querySelector('[data-request-subline-wrap]');
        const subline = row.querySelector('[data-request-subline]');
        const subtext = typeof item.display_subline === 'string' ? item.display_subline : '';
        if (sublineWrap && subline) {
          setText(subline, subtext);
          sublineWrap.hidden = !subtext;
        }

        const checked = row.querySelector('[data-request-checked]');
        const at = Date.parse(item.last_checked_at);
        if (checked && Number.isFinite(at)) {
          checked.textContent = formatter.format(at);
          checked.parentElement.hidden = false;
        }
        const next = row.querySelector('[data-request-next]');
        const label = item.next_action ? item.next_action.label : '';
        if (next && next.tagName === 'BUTTON') {
          const buttonText = next.firstChild;
          if (item.next_action && buttonText?.nodeType === Node.TEXT_NODE && buttonText.nodeValue !== label) {
            buttonText.nodeValue = label;
          }
        } else if (next) {
          setText(next, label || item.manual_note || '');
        }
      }
    }
    if (changed && !screen.contains(document.activeElement)) location.reload();
  }

  async function refresh() {
    const now = Date.now();
    if (busy || document.hidden || now < nextRead) return;
    busy = true;
    nextRead = now + spacing;
    try {
      const response = await fetch(screen.dataset.requestsStatus, {
        credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        signal: AbortSignal.timeout(8000),
      });
      if (response.status === 429) {
        const retryAfter = Number(response.headers.get('Retry-After'));
        const retryMs = retryAfter > 0 ? Math.min(retryAfter * 1000, interval) : spacing;
        nextRead = Math.max(nextRead, Date.now() + retryMs);
      } else if (response.ok) {
        render(await response.json());
        nextRead = Date.now() + interval;
      }
    } catch {
      nextRead = Date.now() + 5_000;
    } finally {
      busy = false;
    }
  }
  let statusTimer = 0;
  const syncStatusTimer = () => {
    if (document.hidden) {
      if (statusTimer) { clearInterval(statusTimer); statusTimer = 0; }
    } else if (!statusTimer) {
      statusTimer = setInterval(refresh, 10_000);
      refresh();
    }
  };
  syncStatusTimer();
  document.addEventListener('visibilitychange', syncStatusTimer);
  window.addEventListener('pagehide', () => { if (statusTimer) { clearInterval(statusTimer); statusTimer = 0; } });
  window.addEventListener('pageshow', event => { if (event.persisted) { nextRead = 0; syncStatusTimer(); } });

  const transfersRoot = screen.querySelector('[data-live-transfers]');
  const transfersUrl = transfersRoot?.dataset.transfersUrl;
  if (transfersRoot && transfersUrl) {
    let txBusy = false;

    function renderTransferItem(item) {
      const li = document.createElement('li');
      li.className = 'transfer-item-row';
      li.dataset.transferId = item.id || '';
      li.dataset.stateCode = item.state_code || 'downloading';
      if (item.seeder_health) li.dataset.seederHealth = item.seeder_health;

      const img = document.createElement('img');
      img.className = 'transfer-source-logo';
      img.src = '/plus/static/services/' + encodeURIComponent(item.source || '') + '.png';
      img.alt = '';
      img.width = 30;
      img.height = 30;
      img.addEventListener('error', () => { img.hidden = true; }, { once: true });

      const body = document.createElement('div');
      body.className = 'transfer-item-body';

      const head = document.createElement('div');
      head.className = 'transfer-item-head';
      const strong = document.createElement('strong');
      strong.className = 'transfer-item-title';
      strong.textContent = item.title || 'Download';
      const pill = document.createElement('span');
      pill.className = 'hub-request-label';
      pill.dataset.statusTone = item.state_tone || 'progress';
      pill.textContent = item.state || 'Active';
      head.append(strong, pill);

      const progWrap = document.createElement('div');
      progWrap.className = 'transfer-item-progress-wrap';
      const bar = document.createElement('progress');
      bar.className = 'om-progress';
      bar.max = 100;
      bar.value = Math.min(100, Math.max(0, Number(item.percent || 0)));

      const metrics = document.createElement('span');
      metrics.className = 'transfer-item-metrics';
      const parts = [
        (item.percent ?? 0) + '%',
        item.total_label ? (item.downloaded_label + ' / ' + item.total_label) : (item.downloaded_label || ''),
      ].filter(Boolean);
      if (item.speed_label) parts.push('↓ ' + item.speed_label);
      if (item.eta_label) parts.push('ETA ' + item.eta_label);
      if (item.meta) parts.push(item.meta);
      metrics.textContent = parts.join(' · ');

      progWrap.append(bar, metrics);
      body.append(head, progWrap);

      const hasPeers = item.seeders_total !== null && item.seeders_total !== undefined;
      const hasLeechs = item.leechers_total !== null && item.leechers_total !== undefined;
      const hasAvail = typeof item.availability === 'number' && item.availability < 0.999;
      if (hasPeers || hasLeechs || hasAvail) {
        const peerRow = document.createElement('div');
        peerRow.className = 'transfer-peer-chips';
        if (hasPeers) {
          const seedChip = document.createElement('span');
          seedChip.className = 'transfer-peer-chip';
          seedChip.dataset.seederHealth = item.seeder_health || 'dead';
          seedChip.textContent = (item.seeders_connected ?? 0) + '/' + item.seeders_total + ' seeders';
          peerRow.append(seedChip);
        }
        if (hasLeechs) {
          const leechChip = document.createElement('span');
          leechChip.className = 'transfer-peer-chip';
          leechChip.dataset.peerKind = 'leechers';
          leechChip.textContent = (item.leechers_connected ?? 0) + '/' + item.leechers_total + ' leechers';
          peerRow.append(leechChip);
        }
        if (hasAvail) {
          const availChip = document.createElement('span');
          availChip.className = 'transfer-peer-chip';
          availChip.dataset.peerKind = 'availability';
          availChip.textContent = Math.round(item.availability * 100) + '% swarm available';
          peerRow.append(availChip);
        }
        body.append(peerRow);
      }

      if (item.problem_reason) {
        const prob = document.createElement('p');
        prob.className = 'transfer-problem-reason';
        prob.dataset.problemTone = item.seeder_health === 'dead' ? 'danger' : 'attention';
        prob.textContent = item.problem_reason;
        body.append(prob);
      }

      li.append(img, body);
      return li;
    }

    function updateTitleSpeedBadges(byTitle) {
      if (!byTitle || typeof byTitle !== 'object') return;
      for (const row of screen.querySelectorAll('[data-request-row]')) {
        const badge = row.querySelector('[data-request-live-speed]');
        if (!badge) continue;
        const hit = byTitle[normTitle(row.dataset.liveTitle)];
        // Nothing can be stuck for a title that is all here, or gone.
        if (!hit || ('complete' in row.dataset && !(hit.speed_bps > 0))) {
          badge.hidden = true;
          badge.textContent = '';
          delete badge.dataset.liveTone;
          continue;
        }
        badge.hidden = false;
        if (hit.speed_bps > 0) {
          badge.dataset.liveTone = 'downloading';
          badge.textContent = '↓ ' + hit.speed_label + ' · ' + hit.downloading + ' downloading' + (hit.queued ? ' · ' + hit.queued + ' queued' : '');
        } else if (hit.zero_seeder > 0) {
          badge.dataset.liveTone = 'danger';
          badge.textContent = hit.zero_seeder + ' stalled (0 seeders)' + (hit.downloading ? ' · ' + hit.downloading + ' active' : '') + (hit.queued ? ' · ' + hit.queued + ' queued' : '');
        } else if (hit.stalled > 0) {
          badge.dataset.liveTone = 'attention';
          badge.textContent = hit.stalled + ' stalled in queue' + (hit.queued ? ' · ' + hit.queued + ' queued' : '');
        } else if (hit.downloading) {
          badge.dataset.liveTone = 'downloading';
          badge.textContent = hit.downloading + ' active in queue' + (hit.queued ? ' · ' + hit.queued + ' queued' : '');
        } else {
          badge.dataset.liveTone = 'queued';
          badge.textContent = hit.count + ' queued in downloader';
        }
      }
    }

    function renderTransfers(data) {
      const summary = data.summary || {};
      const mig = data.migration || {};
      const disk = data.storage?.disk;
      const items = Array.isArray(data.items) ? data.items : [];

      const stalledOnly = (summary.stalled_count ?? 0) > 0 && (summary.download_bps ?? 0) === 0;
      let activeBadge;
      if (stalledOnly) {
        const parts = [summary.stalled_count + ' stalled'];
        if (summary.downloading_count) parts.push(summary.downloading_count + ' downloading');
        if (summary.queued_count) parts.push(summary.queued_count + ' queued');
        activeBadge = parts.join(' · ');
      } else {
        activeBadge = summary.downloading_count
          ? summary.downloading_count + ' downloading · ' + (summary.queued_count ?? 0) + ' queued'
          : (summary.active_count ?? 0) + ' queued';
      }
      setText(transfersRoot.querySelector('[data-transfers-active-count]'), activeBadge);
      const badgeWrap = transfersRoot.querySelector('[data-transfers-badge]');
      if (badgeWrap) badgeWrap.dataset.liveTone = stalledOnly ? 'attention' : (summary.downloading_count ? 'downloading' : 'idle');
      const dot = transfersRoot.querySelector('.transfers-live-dot');
      if (dot) {
        dot.classList.toggle('is-stalled', stalledOnly);
        dot.classList.toggle('is-active', !stalledOnly && Boolean(summary.downloading_count || summary.active_count));
      }
      setText(transfersRoot.querySelector('[data-transfers-dl-speed]'), summary.download_label || '0 B/s');
      setText(transfersRoot.querySelector('[data-transfers-ul-speed]'), summary.upload_label || '0 B/s');
      const totalQueue = summary.active_count ?? items.length;
      setText(transfersRoot.querySelector('[data-transfers-queue-count]'), totalQueue + (totalQueue === 1 ? ' item' : ' items'));
      if (disk) {
        const freePct = Math.round(typeof disk.free_percent === 'number' ? disk.free_percent : Math.max(0, 100 - Number(disk.percent || 0)));
        setText(transfersRoot.querySelector('[data-transfers-disk]'), disk.used_label + ' used · ' + freePct + '% free');
      }

      setText(screen.querySelector('[data-transfers-tab-count]'), String(items.length));
      setText(screen.querySelector('[data-tx-count="all"]'), String(items.length));
      setText(screen.querySelector('[data-tx-count="downloading"]'), String(summary.downloading_count ?? 0));
      setText(screen.querySelector('[data-tx-count="queued"]'), String(summary.queued_count ?? 0));
      setText(screen.querySelector('[data-tx-count="stalled"]'), String(summary.stalled_count ?? 0));

      const migCard = transfersRoot.querySelector('[data-transfers-migration]');
      if (migCard) {
        migCard.hidden = !mig.present;
        if (mig.present) {
          setText(
            transfersRoot.querySelector('[data-migration-counts]'),
            mig.completed_titles + ' / ' + mig.total_titles + ' titles · ' +
            mig.completed_files + ' / ' + mig.total_files + ' files · ' +
            mig.transferred_label + ' / ' + mig.total_label,
          );
          setText(transfersRoot.querySelector('[data-migration-rate]'), (mig.speed_label || '0 B/s') + ' · ' + (mig.percent ?? 0) + '%');
          const bar = transfersRoot.querySelector('[data-migration-bar]');
          if (bar) bar.value = Math.min(100, Math.max(0, Number(mig.percent || 0)));
          const curParts = [];
          if (mig.current_file) {
            curParts.push('Current: ' + (mig.current_title ? mig.current_title + ' · ' : '') + mig.current_file);
          } else if (mig.active) {
            curParts.push('Transferring files to local storage…');
          } else {
            curParts.push('Status: ' + (mig.status || 'idle'));
          }
          if (mig.eta_label) curParts.push('ETA ' + mig.eta_label);
          if (mig.failed_count) curParts.push(mig.failed_count + ' unavailable upstream files skipped');
          setText(transfersRoot.querySelector('[data-migration-current]'), curParts.join(' · '));
        }
      }

      const list = screen.querySelector('[data-transfers-list]');
      if (list) {
        list.hidden = items.length === 0;
        list.replaceChildren(...items.map(renderTransferItem));
      }
      const idle = screen.querySelector('[data-transfers-idle]');
      if (idle) idle.hidden = items.length > 0 || Boolean(mig.active) || Boolean(data.unreachable_message);
      const unreachable = screen.querySelector('[data-transfers-unreachable]');
      if (unreachable) {
        unreachable.hidden = !data.unreachable_message;
        setText(unreachable.querySelector('[data-transfers-unreachable-text]'), data.unreachable_message || '');
      }
      applyTxFilter();
      updateTitleSpeedBadges(data.by_title);
    }

    async function refreshTransfers() {
      if (txBusy || document.hidden) return;
      txBusy = true;
      try {
        const res = await fetch(transfersUrl, {
          credentials: 'same-origin', cache: 'no-store', redirect: 'error',
          signal: AbortSignal.timeout(4000),
        });
        if (res.ok) renderTransfers(await res.json());
      } catch {
        // Retry cleanly on next interval without disrupting UI.
      } finally {
        txBusy = false;
      }
    }
    let txTimer = 0;
    const syncTxTimer = () => {
      if (document.hidden) {
        if (txTimer) { clearInterval(txTimer); txTimer = 0; }
      } else if (!txTimer) {
        refreshTransfers();
        txTimer = setInterval(refreshTransfers, 5000);
      }
    };
    syncTxTimer();
    document.addEventListener('visibilitychange', syncTxTimer);
    window.addEventListener('pagehide', () => { if (txTimer) { clearInterval(txTimer); txTimer = 0; } });
    window.addEventListener('pageshow', event => { if (event.persisted) syncTxTimer(); });
  }
})();
