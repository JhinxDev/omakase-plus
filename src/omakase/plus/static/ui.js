/* Omakase Plus, next design: menu, room light, stage and small page controls. */
(() => {
  'use strict';
  const root = document.documentElement;
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const save = (key, value) => { try { localStorage.setItem(key, value); } catch (_) { /* Works for this page only. */ } };

  /* Top bar turns solid once something can scroll under it. */
  const onScroll = () => root.classList.toggle('is-scrolled', scrollY > 8);
  addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  /* Menu width: one click, no animation, so the page never slides around. */
  const sideToggle = document.querySelector('[data-side-toggle]');
  if (sideToggle) {
    const narrow = matchMedia('(max-width: 1179px)');
    const isMini = () => (root.dataset.side || (narrow.matches ? 'mini' : 'full')) === 'mini';
    const label = () => {
      const mini = isMini();
      sideToggle.setAttribute('aria-pressed', String(mini));
      sideToggle.title = mini ? 'Expand menu' : 'Collapse menu';
      sideToggle.querySelector('span').textContent = sideToggle.title;
    };
    sideToggle.addEventListener('click', () => {
      root.dataset.side = isMini() ? 'full' : 'mini';
      save('omakase.side', root.dataset.side);
      label();
      dispatchEvent(new Event('resize'));
    });
    narrow.addEventListener('change', label);
    label();
  }

  /* "/" jumps to search from anywhere that is not already a text field. */
  document.addEventListener('keydown', event => {
    if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest?.('input, textarea, select, [contenteditable="true"], dialog[open]')) return;
    const input = document.querySelector('[data-search-input]');
    if (!input || !input.offsetParent) return;
    event.preventDefault();
    input.focus();
    input.select();
  });

  /* Room light: shrink the artwork to a few pixels, even out its brightness, and
   * let the browser stretch it back. The result is soft light with no blur cost. */
  const room = document.querySelector('[data-room]');
  const lamps = room ? [...room.querySelectorAll('canvas')] : [];
  let lamp = 0;
  let litBy = '';
  const scratch = document.createElement('canvas');
  function light(image) {
    if (lamps.length < 2 || !image?.naturalWidth || image.naturalWidth <= 16) return;
    const source = image.currentSrc || image.src;
    if (source === litBy) return;
    litBy = source;
    const next = lamps[lamp ^ 1];
    const { width, height } = next;
    const small = scratch.getContext('2d', { willReadFrequently: true });
    try {
      scratch.width = 12;
      scratch.height = 8;
      small.drawImage(image, 0, 0, 12, 8);
      const pixels = small.getImageData(0, 0, 12, 8);
      const data = pixels.data;
      let mean = 0;
      let peak = 0;
      for (let i = 0; i < data.length; i += 4) {
        const luma = (data[i] * 0.2126 + data[i + 1] * 0.7152 + data[i + 2] * 0.0722) / 255;
        mean += luma / 96;
        peak = Math.max(peak, luma);
      }
      // Same exposure for every picture: bright art is held back, dark art is lifted a little.
      const gain = Math.min(1.7, 0.17 / Math.max(mean, 0.01), 0.27 / Math.max(peak, 0.01));
      for (let i = 0; i < data.length; i += 4) {
        const grey = data[i] * 0.2126 + data[i + 1] * 0.7152 + data[i + 2] * 0.0722;
        for (let c = 0; c < 3; c += 1) data[i + c] = Math.max(0, (grey + (data[i + c] - grey) * 1.3) * gain);
      }
      small.putImageData(pixels, 0, 0);
    } catch (_) { return; }
    const lit = next.getContext('2d');
    lit.imageSmoothingEnabled = true;
    lit.imageSmoothingQuality = 'high';
    lit.clearRect(0, 0, width, height);
    lit.drawImage(scratch, 0, 0, width, height);
    // Two passes over itself smooth the last visible steps away.
    lit.globalAlpha = 0.5;
    lit.drawImage(next, -1, -1, width + 2, height + 2);
    lit.drawImage(next, 1, 1, width - 2, height - 2);
    lit.globalAlpha = 1;
    next.classList.add('is-lit');
    lamps[lamp].classList.remove('is-lit');
    lamp ^= 1;
  }

  /* Stage artwork: try each source in turn, then lay it out by its real shape. */
  function settleArt(panel, onReady) {
    const art = panel.querySelector('[data-stage-art]');
    const image = art?.querySelector('img');
    const finish = fit => {
      panel.dataset.fit = fit;
      if (fit !== 'none') light(image);
      onReady?.();
    };
    if (!image) { finish('none'); return; }
    const queue = (art.dataset.sources || '').split('|').filter(Boolean);
    const next = () => {
      const url = queue.shift();
      if (url) { image.removeAttribute('srcset'); image.src = url; } else finish('none');
    };
    const judge = () => {
      if (image.naturalWidth <= 16) { next(); return; }
      finish(image.naturalWidth / image.naturalHeight >= 1.3 ? 'wide' : 'tall');
    };
    image.addEventListener('load', judge);
    image.addEventListener('error', next);
    if (image.complete && image.src) { if (image.naturalWidth) judge(); else next(); }
  }

  function setUpStage(scope) {
    const stage = scope.querySelector?.('[data-stage]');
    if (!stage) return;
    let current = stage.querySelector('[data-stage-panel]');
    if (current) settleArt(current);
    const rows = [...scope.querySelectorAll('[data-stage-for]')];
    const mark = id => rows.forEach(row => row.classList.toggle('is-on-stage', row.dataset.stageFor === id));
    let wanted = current?.dataset.stagePanel || '';
    let timer = 0;
    // Panels are kept, so a button that was pressed on one still looks pressed later.
    const panels = new Map(current ? [[wanted, current]] : []);
    mark(wanted);

    const show = (id, instant) => {
      if (id === wanted) return;
      const known = panels.get(id);
      const panel = known || scope.querySelector(`template[data-stage-template="${CSS.escape(id)}"]`)?.content.firstElementChild?.cloneNode(true);
      if (!panel) return;
      panels.set(id, panel);
      markSaved(panel);
      wanted = id;
      mark(id);
      const quick = instant || calm.matches;
      panel.classList.remove('is-leaving');
      panel.classList.add('is-waiting');
      stage.append(panel);
      const swap = () => {
        if (wanted !== id) { panel.remove(); return; }
        const old = current;
        current = panel;
        if (quick) { if (old !== panel) old?.remove(); panel.classList.remove('is-waiting'); return; }
        if (old !== panel) old?.classList.add('is-leaving');
        requestAnimationFrame(() => panel.classList.remove('is-waiting'));
        setTimeout(() => { if (old !== current) old?.remove(); }, 420);
      };
      if (known) { light(panel.querySelector('[data-stage-art] img')); swap(); return; }
      if (panel.querySelector('form, .btn-plan, .btn-feedback')) document.dispatchEvent(new CustomEvent('omakase:rows-ready', { detail: panel }));
      settleArt(panel, () => { const image = panel.querySelector('img'); (image?.decode?.() || Promise.resolve()).then(swap, swap); });
    };

    // The title on the stage was dismissed: the next one takes its place.
    const list = rows[0]?.parentElement;
    if (list) new MutationObserver(() => {
      const left = [...list.querySelectorAll('[data-stage-for]')];
      if (left.length && !left.some(row => row.dataset.stageFor === wanted)) show(left[0].dataset.stageFor, true);
    }).observe(list, { childList: true });

    // Preview only for a pointer that rests on a row, never while passing over it.
    if (matchMedia('(hover: hover) and (min-width: 860px)').matches) {
      rows.forEach(row => {
        row.addEventListener('pointerenter', event => {
          if (event.pointerType === 'touch') return;
          clearTimeout(timer);
          timer = setTimeout(() => show(row.dataset.stageFor, false), 170);
        });
        row.addEventListener('pointerleave', () => clearTimeout(timer));
        row.addEventListener('focusin', event => { if (event.target.matches(':focus-visible')) show(row.dataset.stageFor, true); });
      });
    }
  }
  setUpStage(document);
  document.addEventListener('omakase:rows-ready', event => { if (!event.detail?.matches?.('[data-stage-panel]')) setUpStage(event.detail); });

  /* Short messages from the page's own status line, shown for a few seconds. */
  document.querySelectorAll('[data-hub-status]').forEach(status => {
    let timer = 0;
    new MutationObserver(() => {
      if (!status.textContent.trim()) return;
      status.classList.add('is-shown');
      clearTimeout(timer);
      timer = setTimeout(() => status.classList.remove('is-shown'), 6000);
    }).observe(status, { childList: true, characterData: true, subtree: true });
  });

  /* Saving a title from anywhere on the page marks it as saved everywhere on it.
   * The round + on a poster presses that card's own "Save to watchlist". */
  const saved = new Set();
  const savedKey = node => `${node.dataset.kind}:${node.dataset.mediaId}`;
  function markSaved(scope) {
    scope.querySelectorAll('.btn-plan').forEach(button => {
      if (!saved.has(savedKey(button)) || button.disabled) return;
      button.disabled = true;
      button.textContent = 'Saved to watchlist';
    });
    scope.querySelectorAll('[data-save-card]').forEach(plus => {
      if (!saved.has(savedKey(plus)) || plus.classList.contains('is-done')) return;
      plus.disabled = true;
      plus.classList.add('is-done');
      plus.setAttribute('aria-label', plus.dataset.doneLabel);
      plus.title = 'On your watchlist';
    });
  }
  document.addEventListener('click', event => {
    const hub = event.target.closest?.('.discover-hub');
    const plus = event.target.closest?.('[data-save-card]');
    if (plus) {
      const own = plus.closest('[data-hub-item]')?.querySelector('.btn-plan');
      if (own && !plus.disabled) { plus.disabled = true; own.click(); }
      return;
    }
    const button = event.target.closest?.('.btn-plan');
    if (!hub || !button || button.getAttribute('aria-busy') !== 'true') return;
    const key = savedKey(button);
    const watcher = new MutationObserver(() => {
      if (button.isConnected && button.getAttribute('aria-busy') === 'true') return;
      watcher.disconnect();
      const failed = button.isConnected && !button.disabled;
      const status = hub.querySelector('[data-hub-status]');
      if (failed) hub.querySelectorAll('[data-save-card]').forEach(other => { if (savedKey(other) === key) other.disabled = false; });
      else { saved.add(key); markSaved(hub); }
      if (status) status.textContent = failed ? `${button.dataset.title} could not be saved. Try again.` : `${button.dataset.title} is on your watchlist.`;
    });
    watcher.observe(hub, { attributes: true, attributeFilter: ['aria-busy'], childList: true, subtree: true });
  });

  /* A menu item that opens a window closes its menu first, and gets the focus back after. */
  let menuButton = null;
  document.addEventListener('click', event => {
    const menu = event.target.closest?.('details.menu :is([data-track-open], [data-trailer-open])')?.closest('details.menu');
    if (!menu) return;
    menuButton = menu.querySelector('summary');
    menu.open = false;
  });
  document.addEventListener('close', event => {
    if (!event.target.matches?.('dialog') || !menuButton) return;
    const back = menuButton;
    menuButton = null;
    setTimeout(() => { if (back.isConnected && (!document.activeElement || document.activeElement === document.body)) back.focus({ preventScroll: true }); });
  }, true);

  /* Pictures with a fallback list: next source on failure, title text at the end. */
  const settleChain = image => {
    const queue = (image.dataset.chain || '').split('|').filter(Boolean);
    const next = () => {
      const url = queue.shift();
      if (url) image.src = url; else image.hidden = true;
    };
    const judge = () => {
      if (image.naturalWidth <= 16) { next(); return; }
      image.classList.toggle('is-upright', image.naturalHeight > image.naturalWidth);
    };
    image.addEventListener('load', judge);
    image.addEventListener('error', next);
    if (image.complete && image.src) { if (image.naturalWidth) judge(); else next(); }
  };
  document.querySelectorAll('img[data-chain]').forEach(settleChain);
  document.addEventListener('omakase:rows-ready', event => event.detail?.querySelectorAll?.('img[data-chain]').forEach(settleChain));

  /* Any other artwork that should light the room, for example a title page. */
  document.querySelectorAll('img[data-lights-room]').forEach(image => {
    if (image.complete && image.naturalWidth) light(image);
    else image.addEventListener('load', () => light(image), { once: true });
  });

  /* Media type buttons above a list: hide rows in place, nothing reloads. */
  document.querySelectorAll('[data-type-filter]').forEach(group => {
    const items = [...document.querySelectorAll(group.dataset.typeFilter)];
    group.hidden = false;
    group.addEventListener('click', event => {
      const button = event.target.closest('[data-type]');
      if (!button) return;
      group.querySelectorAll('[data-type]').forEach(other => other.setAttribute('aria-pressed', String(other === button)));
      items.forEach(item => { item.hidden = button.dataset.type !== 'all' && item.dataset.domain !== button.dataset.type; });
    });
  });

  /* Posters or rows, remembered for every library page. */
  document.querySelectorAll('[data-view-switch]').forEach(group => {
    const paint = () => group.querySelectorAll('[data-view-to]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.viewTo === (root.dataset.view || 'posters'))));
    group.addEventListener('click', event => {
      const button = event.target.closest('[data-view-to]');
      if (!button) return;
      root.dataset.view = button.dataset.viewTo;
      save('omakase.view', button.dataset.viewTo);
      paint();
    });
    paint();
  });

  /* A filter that is already in use must be visible, so its bar starts open. */
  document.querySelectorAll('[data-filter-toggle]').forEach(button => {
    const bar = button.closest('.bar-end');
    const show = open => { bar.classList.toggle('is-open', open); button.setAttribute('aria-expanded', String(open)); };
    button.addEventListener('click', () => show(!bar.classList.contains('is-open')));
    if ([...bar.querySelectorAll('.pick-one select[name]')].some(select => select.selectedIndex > 0)) show(true);
  });

  /* Sort a grid already on the page. Each card carries data-sort-<key>. */
  document.querySelectorAll('select[data-sort-target]').forEach(select => {
    const grid = document.querySelector(select.dataset.sortTarget);
    if (!grid) return;
    const start = [...grid.children];
    select.addEventListener('change', () => {
      const key = select.value;
      const cards = [...start];
      const read = card => card.dataset['sort' + key[0].toUpperCase() + key.slice(1)] || '';
      if (key !== 'default') cards.sort((a, b) => key === 'title' ? read(a).localeCompare(read(b), undefined, { numeric: true }) : read(b).localeCompare(read(a), undefined, { numeric: true }));
      grid.append(...cards);
    });
  });
})();
