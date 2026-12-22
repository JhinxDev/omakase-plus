(() => {
  'use strict';
  const root = document.querySelector('[data-notifications]');
  if (!root) return;
  const toggle = root.querySelector('[data-notification-toggle]');
  const panel = root.querySelector('[data-notification-panel]');
  const closeButton = root.querySelector('[data-notification-close]');
  const badge = root.querySelector('[data-notification-badge]');
  const summary = root.querySelector('[data-notification-summary]');
  const content = root.querySelector('[data-notification-content]');
  const feedback = root.querySelector('[data-notification-feedback]');
  const endpoint = '/plus/api/notifications';
  let feed = null;
  let pending = null;
  let failure = false;
  let opened = false;
  let mutationQueue = Promise.resolve();
  let operationGeneration = 0;
  let appliedGeneration = -1;
  let lastLoadedAt = 0;
  const STALE_MS = 30000;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function internalHref(value, item, actionKind) {
    if (typeof value !== 'string') return null;
    if (item.kind === 'request_issue' || actionKind === 'review_issue') {
      return item.kind === 'request_issue' && actionKind === 'review_issue'
        && /^\/plus\/requests(?:#requests-attention)?$/.test(value) ? value : null;
    }
    if (item.kind === 'household_request' || actionKind === 'review_request') {
      return item.kind === 'household_request' && actionKind === 'review_request'
        && /^\/plus\/settings\/household#request-[0-9a-f]{32}$/.test(value) ? value : null;
    }
    const reviewPatterns = [
      /^\/plus\/library\/[1-9]\d*\/remove$/,
      /^\/plus\/movies\/tt[0-9]{7,10}\/remove$/,
      /^\/plus\/tv\/[1-9]\d*\/remove$/,
    ];
    const ratePatterns = [
      /^\/plus\/library\/[1-9]\d*#watch-tracking$/,
      /^\/plus\/movies\/tt\d+#movie-rating$/,
      /^\/plus\/tv\/[1-9]\d*#tv-history$/,
    ];
    const patterns = (actionKind ? actionKind === 'review_media' : item.kind === 'removal_reminder')
      ? reviewPatterns
      : ratePatterns;
    return patterns.some(pattern => pattern.test(value)) ? value : null;
  }
  function artworkHref(value, item) {
    if (typeof value !== 'string') return null;
    const patterns = {
      anime: /^\/plus\/media\/([1-9]\d*)\/poster$/,
      movie: /^\/plus\/movies\/tt[0-9]{7,10}\/artwork$/,
      tv: /^\/plus\/tv\/([1-9]\d*)\/artwork$/,
    };
    const match = patterns[item.media_type]?.exec(value);
    return match && (item.media_type === 'movie' || Number(match[1]) <= 2147483647) ? value : null;
  }
  function normalize(data) {
    if (!data || !Array.isArray(data.items) || !Number.isInteger(data.unread_count) || data.unread_count < 0 || data.unread_count > 100) throw new Error('Invalid notification response');
    const items = data.items.slice(0, 20).filter(item => item && typeof item.id === 'string' && item.id.length > 0 && item.id.length <= 300 && ['completed_unrated', 'removal_reminder', 'household_request', 'request_issue'].includes(item.kind) && ['anime', 'movie', 'tv'].includes(item.media_type) && typeof item.title === 'string');
    return { items, unread_count: data.unread_count, count_capped: data.count_capped === true };
  }
  async function request(url, options = {}) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(url, { ...options, credentials: 'same-origin', signal: controller.signal, headers: { Accept: 'application/json', ...options.headers } });
      if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'session' : 'request');
      return normalize(await response.json());
    } finally { window.clearTimeout(timeout); }
  }
  function enqueueMutation(item, action, options) {
    const generation = ++operationGeneration;
    const operation = mutationQueue.then(async () => {
      const data = await request(`${endpoint}/${encodeURIComponent(item.id)}/${action}`, options);
      // Serialized writes plus generations prevent stale reads/responses restoring items.
      if (generation >= appliedGeneration) {
        appliedGeneration = generation;
        feed = data;
        updateBadge();
      }
    });
    mutationQueue = operation.catch(() => {}); // One failure must not strand later actions.
    return operation;
  }
  function notice(message) { feedback.textContent = message; feedback.hidden = false; }
  function state(title, message, retry) {
    const box = element('div', 'notification-state');
    box.setAttribute('role', 'status');
    box.append(element('strong', '', title), element('span', '', message));
    if (retry) {
      const button = element('button', 'notification-retry', 'Try again');
      button.type = 'button';
      button.addEventListener('click', () => { failure = false; load(); });
      box.append(element('br'), button);
    }
    content.replaceChildren(box);
  }
  function updateBadge() {
    if (!feed) return; // Unknown/loading/error is never shown as zero unread.
    badge.hidden = feed.unread_count === 0;
    badge.textContent = feed.unread_count > 99 ? '99+' : String(feed.unread_count);
    toggle.setAttribute('aria-label', `Notifications, ${feed.unread_count > 99 ? '99 or more' : feed.unread_count} unread`);
    summary.textContent = feed.count_capped ? 'Latest reminders - more may be available' : `${feed.unread_count} unread`;
  }
  async function mutate(item, action, button) {
    if (button.disabled) return;
    button.disabled = true;
    feedback.hidden = true;
    try {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
      if (!csrf) throw new Error('session');
      await enqueueMutation(item, action, { method: 'POST', headers: { 'X-CSRF-Token': csrf } });
      render();
      if (opened) {
        const replacement = [...content.querySelectorAll('[data-notification-id]')].find(node => node.dataset.notificationId === item.id);
        (replacement?.querySelector('a,button') || content.querySelector('a,button') || closeButton).focus();
      }
    } catch (error) {
      button.disabled = false;
      notice(error.message === 'session' ? 'Your session needs attention. Refresh this page and sign in before changing reminders.' : 'Could not confirm this change. Refresh or try again.');
    }
  }
  function acknowledge(item) {
    if (item.read === true) return;
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
    if (!csrf) return; // Navigation still works; a missing token never grants a write.
    void enqueueMutation(item, 'read', { method: 'POST', keepalive: true, headers: { 'X-CSRF-Token': csrf } }).then(() => {
      const row = [...content.querySelectorAll('[data-notification-id]')].find(node => node.dataset.notificationId === item.id);
      if (row) row.dataset.read = 'true';
    }).catch(() => { if (opened) notice('Could not confirm this reminder was marked as read. The title link still works.'); });
  }
  function itemNode(item) {
    const row = element('li', 'notification-item');
    row.dataset.notificationId = item.id;
    row.dataset.read = String(item.read === true);
    const art = element('span', 'notification-art', { anime: 'AN', movie: 'MV', tv: 'TV' }[item.media_type]);
    art.setAttribute('aria-hidden', 'true');
    const artwork = artworkHref(item.artwork_url, item);
    if (artwork) {
      // Rows exist only while the panel is open: the idle feed never loads posters.
      const image = document.createElement('img');
      image.alt = '';
      image.width = 46;
      image.height = 64;
      image.loading = 'lazy';
      image.decoding = 'async';
      image.referrerPolicy = 'no-referrer';
      const fallback = () => { art.textContent = { anime: 'AN', movie: 'MV', tv: 'TV' }[item.media_type]; };
      image.addEventListener('error', fallback, { once: true });
      image.addEventListener('load', () => {
        // Existing artwork routes return this tiny transparent SVG when unavailable.
        if (image.naturalWidth <= 2 && image.naturalHeight <= 3) fallback();
      }, { once: true });
      art.replaceChildren(image);
      image.src = artwork;
    }
    const copy = element('div', 'notification-item-copy');
    const labels = { completed_unrated: 'Finished watching', removal_reminder: 'Media review', household_request: 'Household request', request_issue: 'Request issue' };
    copy.append(element('div', 'notification-kind', labels[item.kind]), element('h3', '', item.title.slice(0, 250)));
    copy.append(element('p', 'notification-message', typeof item.message === 'string' ? item.message.slice(0, 500) : 'Review your saved title.'));
    const rating = typeof item.rating === 'number' && Number.isFinite(item.rating) && item.rating >= 0 && item.rating <= 10 ? `Your rating ${item.rating}/10` : 'Not rated yet';
    if (item.kind !== 'household_request' && item.kind !== 'request_issue') copy.append(element('p', 'notification-rating', rating));
    const actions = element('div', 'notification-item-actions');
    const candidates = Array.isArray(item.actions) ? item.actions.slice(0, 2) : [{ kind: item.kind === 'removal_reminder' ? 'review_media' : 'rate', href: item.href }];
    const destinations = new Set();
    const actionLabels = { rate: 'Rate title', review_media: 'Review media', review_request: 'Review request', review_issue: 'Open in Requests' };
    for (const action of candidates) {
      if (!action || !Object.hasOwn(actionLabels, action.kind)) continue;
      const href = internalHref(action.href, item, action.kind);
      if (!href || destinations.has(href)) continue;
      const link = element('a', destinations.size ? 'notification-secondary' : 'notification-primary', actionLabels[action.kind]);
      destinations.add(href);
      link.href = href;
      link.setAttribute('aria-label', `${link.textContent}: ${item.title}`);
      link.addEventListener('click', () => acknowledge(item));
      actions.append(link);
    }
    if (!destinations.size) copy.append(element('p', 'notification-message', 'Open this title from your library to continue.'));
    const dismiss = element('button', 'notification-dismiss', '\u00d7');
    dismiss.type = 'button';
    dismiss.title = 'Dismiss reminder';
    dismiss.setAttribute('aria-label', `Dismiss ${item.title}`);
    dismiss.addEventListener('click', () => mutate(item, 'dismiss', dismiss));
    actions.append(dismiss);
    copy.append(actions);
    row.append(art, copy);
    return row;
  }
  function render() {
    updateBadge();
    if (!opened) return;
    if (!feed) {
      summary.textContent = failure ? 'Reminders unavailable' : 'Checking your reminders';
      state(failure === 'session' ? 'Sign in to view notifications' : failure ? 'Could not load notifications' : 'Loading notifications...', failure === 'session' ? 'Refresh this page and sign in to your own account.' : failure ? 'Check your connection or try again.' : 'Your saved reminders will appear here.', failure);
      return;
    }
    if (!feed.items.length) { state('You are all caught up', 'No pending reminders or request issues right now.'); return; }
    const list = element('ul', 'notification-list');
    list.setAttribute('aria-label', 'Saved notifications');
    list.append(...feed.items.map(itemNode));
    content.replaceChildren(list);
  }
  function load(force = false) {
    if (pending || (!force && (feed || failure))) return pending;
    render();
    const generation = operationGeneration;
    pending = request(endpoint).then(data => {
      if (generation === operationGeneration && generation >= appliedGeneration) { feed = data; failure = false; lastLoadedAt = Date.now(); }
    }).catch(error => { if (generation === operationGeneration) failure = error.message === 'session' ? 'session' : true; }).finally(() => { pending = null; render(); });
    return pending;
  }
  function refreshIfStale() {
    if (!pending && feed && failure !== 'session' && Date.now() - lastLoadedAt >= STALE_MS) load(true);
  }
  function close(returnFocus = true) {
    if (!opened) return;
    opened = false;
    panel.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
    if (returnFocus) toggle.focus();
  }
  toggle.addEventListener('click', () => {
    if (opened) { close(); return; }
    document.querySelector('[data-account-menu]')?.removeAttribute('open');
    document.querySelector('[data-mobile-browse]')?.removeAttribute('open');
    opened = true;
    panel.hidden = false;
    toggle.setAttribute('aria-expanded', 'true');
    render();
    closeButton.focus();
    if (!feed && !failure) load();
    else refreshIfStale();
  });
  closeButton.addEventListener('click', () => close());
  window.addEventListener('pageshow', event => { if (event.persisted) refreshIfStale(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshIfStale(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && opened) { event.preventDefault(); close(); } });
  document.addEventListener('pointerdown', event => { if (opened && !root.contains(event.target)) close(false); });
  document.addEventListener('focusin', event => { if (opened && !root.contains(event.target)) close(false); });
  window.addEventListener('pagehide', () => close(false));
  // One deferred local-DB read per page; opening reuses it. No polling or providers.
  if ('requestIdleCallback' in window) window.requestIdleCallback(() => load(), { timeout: 1500 });
  else window.setTimeout(() => load(), 700);
})();
