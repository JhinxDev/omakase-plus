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
  function render(payload) {
    let changed = false;
    for (const category of payload.categories || []) {
      const section = screen.querySelector('[data-request-category="' + category.key + '"]');
      if (!section) continue;
      const requests = category.requests || [];
      if (Number(section.dataset.requestCount) !== requests.length) changed = true;
      for (const item of requests) {
        const row = screen.querySelector('[data-request-row="' + item.identity + '"]');
        if (!row || !section.contains(row)) {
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
            const fill = progressWrap.querySelector('[data-request-progress-fill]');
            const bar = progressWrap.querySelector('[role="progressbar"]');
            const txt = progressWrap.querySelector('[data-request-progress-text]');
            if (fill) fill.style.width = item.progress.percent + '%';
            if (bar) {
              bar.setAttribute('aria-valuemax', String(item.progress.expected));
              bar.setAttribute('aria-valuenow', String(item.progress.ready));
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
      nextRead = Date.now() + interval;
    } finally {
      busy = false;
    }
  }
  setInterval(refresh, 10_000);
  document.addEventListener('visibilitychange', refresh);

  const transfersRoot = screen.querySelector('[data-live-transfers]');
  const transfersUrl = transfersRoot?.dataset.transfersUrl;
  if (transfersRoot && transfersUrl) {
    let txBusy = false;
    function renderTransferItem(item) {
      const li = document.createElement('li');
      li.className = 'transfer-item-row';
      li.dataset.transferId = item.id || '';

      const img = document.createElement('img');
      img.className = 'transfer-source-logo';
      img.src = '/plus/static/services/' + encodeURIComponent(item.source || '') + '.png';
      img.alt = '';
      img.width = 28;
      img.height = 28;
      img.onerror = () => { img.style.display = 'none'; };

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
      const bar = document.createElement('div');
      bar.className = 'request-episode-progress-bar';
      const fill = document.createElement('span');
      fill.className = 'request-episode-progress-fill';
      fill.style.width = Math.min(100, Math.max(0, Number(item.percent || 0))) + '%';
      bar.append(fill);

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
      li.append(img, body);
      return li;
    }

    function renderTransfers(data) {
      const summary = data.summary || {};
      const mig = data.migration || {};
      const disk = data.storage?.disk;
      const items = Array.isArray(data.items) ? data.items : [];

      setText(transfersRoot.querySelector('[data-transfers-active-count]'), (summary.active_count ?? 0) + ' active');
      const dot = transfersRoot.querySelector('.transfers-live-dot');
      if (dot) dot.classList.toggle('is-active', Boolean(summary.active_count));
      setText(transfersRoot.querySelector('[data-transfers-dl-speed]'), summary.download_label || '0 B/s');
      setText(transfersRoot.querySelector('[data-transfers-ul-speed]'), summary.upload_label || '0 B/s');
      setText(transfersRoot.querySelector('[data-transfers-mig-speed]'), summary.migration_label || '0 B/s');
      if (disk) {
        setText(transfersRoot.querySelector('[data-transfers-disk]'), disk.free_label + ' free · ' + disk.percent + '% used');
      }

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
          const fill = transfersRoot.querySelector('[data-migration-fill]');
          const bar = transfersRoot.querySelector('[data-migration-bar]');
          if (fill) fill.style.width = Math.min(100, Math.max(0, Number(mig.percent || 0))) + '%';
          if (bar) bar.setAttribute('aria-valuenow', String(Math.round(Number(mig.percent || 0))));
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

      const list = transfersRoot.querySelector('[data-transfers-list]');
      if (list) {
        list.hidden = items.length === 0;
        list.replaceChildren(...items.map(renderTransferItem));
      }
      const idle = transfersRoot.querySelector('[data-transfers-idle]');
      if (idle) idle.hidden = items.length > 0 || Boolean(mig.active);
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
    setInterval(refreshTransfers, 5000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshTransfers(); });
  }
})();
