/* Omakase Plus shared product behaviour.
 *
 * Shared Home, artwork and navigation controls:
 *   1. Edit Home: reorder, hide and add shelves in the dialog, then send one
 *      ordered submission. Servers still receive a plain form, so the same
 *      controls work with scripting disabled.
 *   2. Artwork: when a wide image fails, keep the card layout honest by
 *      falling back to the poster, then to the neutral gradient tile.
 */
(function () {
  'use strict';

  var MISSING = 'is-artwork-missing';
  var dimArtworkKey = 'omakase.dim-artwork';
  var dimArtwork = document.documentElement.hasAttribute('data-dim-artwork');

  function wireArtworkPreference() {
    var option = document.querySelector('[data-dim-artwork-option]');
    var toggle = option?.querySelector('input');
    if (!toggle) return;
    option.hidden = false;
    toggle.checked = dimArtwork;
    toggle.addEventListener('change', function () {
      document.documentElement.toggleAttribute('data-dim-artwork', toggle.checked);
      try {
        window.localStorage.setItem(dimArtworkKey, toggle.checked ? '1' : '0');
      } catch (_) { /* The switch still works for this page. */ }
    });
  }

  function rowsField(form) {
    return form.querySelector('[data-edit-home-order]');
  }

  function rowItems(form) {
    var list = form.querySelector('[data-edit-home-rows]');
    return list ? Array.prototype.slice.call(list.querySelectorAll('[data-row-id]')) : [];
  }

  function syncOrder(form) {
    var field = rowsField(form);
    if (!field) return;
    var rows = rowItems(form);
    field.value = rows
      .map(function (item) {
        return item.getAttribute('data-row-id');
      })
      .join(',');
    // Hidden shelves travel as repeated hidden inputs so the same submission
    // works with and without scripting.
    Array.prototype.slice
      .call(form.querySelectorAll('input[data-hidden-row]'))
      .forEach(function (input) {
        input.remove();
      });
    rows.forEach(function (item) {
      if (!item.classList.contains('is-hidden')) return;
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'hidden';
      input.value = item.getAttribute('data-row-id');
      input.setAttribute('data-hidden-row', '');
      form.appendChild(input);
    });
    rows.forEach(function (item, index) {
      var up = item.querySelector('button[value="move-up"]');
      var down = item.querySelector('button[value="move-down"]');
      if (up) up.disabled = index === 0;
      if (down) down.disabled = index === rows.length - 1;
    });
  }

  function setHidden(item, hidden) {
    item.classList.toggle('is-hidden', hidden);
    var name = item.querySelector('.edit-home-name');
    if (name) {
      var note = name.querySelector('small');
      if (hidden && !note) {
        note = document.createElement('small');
        note.textContent = 'Hidden';
        name.appendChild(note);
      } else if (!hidden && note) {
        note.remove();
      }
    }
    var remove = item.querySelector('button[value="remove"]');
    var add = item.querySelector('button[value="add"]');
    if (remove) remove.hidden = hidden;
    if (add) add.hidden = !hidden;
  }

  function wireEditHome(dialog) {
    var form = dialog.querySelector('[data-edit-home-form]');
    if (!form) return;
    var close = dialog.querySelector('[data-edit-home-close]');

    form.addEventListener('submit', function (event) {
      var submitter = event.submitter;
      var value = submitter ? submitter.value : 'save';
      if (value === 'move-up' || value === 'move-down' || value === 'remove' || value === 'add') {
        event.preventDefault();
        var item = submitter.closest('[data-row-id]');
        if (!item) return;
        if (value === 'move-up' && item.previousElementSibling) {
          item.parentNode.insertBefore(item, item.previousElementSibling);
        } else if (value === 'move-down' && item.nextElementSibling) {
          item.parentNode.insertBefore(item.nextElementSibling, item);
        } else if (value === 'remove') {
          setHidden(item, true);
        } else if (value === 'add') {
          setHidden(item, false);
        }
        syncOrder(form);
      }
    });

    if (close) {
      close.addEventListener('click', function () {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.removeAttribute('open');
      });
    }
    dialog.addEventListener('click', function (event) {
      if (event.target === dialog && typeof dialog.close === 'function') dialog.close();
    });
    syncOrder(form);
  }

  function openEditHome() {
    var dialog = document.querySelector('[data-edit-home]');
    if (!dialog) return;
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    var first = dialog.querySelector('.edit-home-row button:not(:disabled):not([hidden])');
    if (first) first.focus({ preventScroll: true });
  }

  function wireOpeners() {
    var openers = document.querySelectorAll('[data-edit-home-open]');
    Array.prototype.forEach.call(openers, function (button) {
      button.addEventListener('click', function (event) {
        event.preventDefault();
        openEditHome();
      });
    });
  }

  function wireArtwork() {
    document.querySelectorAll('img[data-hide-on-error]').forEach(function (image) {
      if (image.complete && !image.naturalWidth) image.hidden = true;
    });
    document.addEventListener(
      'error',
      function (event) {
        var image = event.target;
        if (image && image.tagName === 'IMG' && image.hasAttribute('data-hide-on-error')) {
          image.hidden = true;
          return;
        }
        if (!image || image.tagName !== 'IMG' || !image.hasAttribute('data-artwork')) return;
        if (image.getAttribute('data-artwork') === 'done') return;
        var mode = image.getAttribute('data-fallback');
        var banner = image.getAttribute('data-banner');
        var poster = image.getAttribute('data-poster');
        if (banner && mode === 'banner' && image.src !== banner) {
          image.setAttribute('data-fallback', poster ? 'poster' : 'none');
          image.src = banner;
          return;
        }
        if (poster && (mode === 'poster' || mode === 'banner') && image.src !== poster) {
          image.setAttribute('data-fallback', 'none');
          image.classList.add('om-card-art--poster');
          image.src = poster;
          return;
        }
        image.setAttribute('data-artwork', 'done');
        var cover = image.closest('.om-card-cover');
        if (cover && !cover.querySelector('[data-artwork-missing]')) {
          var tile = document.createElement('span');
          tile.className = 'om-card-art om-card-art--empty';
          tile.setAttribute('data-artwork-missing', '');
          tile.setAttribute('aria-hidden', 'true');
          image.replaceWith(tile);
        }
        var heroBanner = image.closest('[data-home-banner]');
        if (heroBanner) heroBanner.classList.add('home-banner--no-art');
      },
      true
    );
  }

  function wireMobilePanels() {
    var panels = document.querySelectorAll('details[data-mobile-browse], details[data-mobile-more]');
    panels.forEach(function (panel) {
      panel.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape' || !panel.open) return;
        event.preventDefault();
        panel.open = false;
        panel.querySelector('summary').focus();
      });
    });
    document.addEventListener('click', function (event) {
      Array.prototype.forEach.call(panels, function (panel) {
        if (!panel.open) return;
        if (!panel.contains(event.target)) panel.open = false;
      });
    });
    window.addEventListener('pagehide', function () {
      Array.prototype.forEach.call(panels, function (panel) { panel.open = false; });
    });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) return;
      Array.prototype.forEach.call(panels, function (panel) { panel.open = false; });
    });
  }

  function wireHomeFeature() {
    var feature = document.querySelector('[data-home-feature]');
    var controls = feature?.querySelector('[data-home-feature-controls]');
    if (!controls) return;
    var panels = Array.from(feature.querySelectorAll('[data-home-feature-panel]'));
    var buttons = Array.from(controls.querySelectorAll('[data-feature-select]'));
    if (!panels.length || !buttons.length) return;
    controls.hidden = false;
    controls.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('[data-feature-select]') : null;
      if (!btn) return;
      var domain = btn.dataset.featureSelect;
      var match = panels.find(function (panel) {
        return panel.dataset.homeFeaturePanel === domain;
      });
      if (!match) return;
      var currentBanner = feature.querySelector('[data-home-banner]');
      if (currentBanner) currentBanner.replaceWith(match.content.cloneNode(true));
      buttons.forEach(function (candidate) {
        candidate.setAttribute('aria-pressed', candidate === btn ? 'true' : 'false');
      });
      document.dispatchEvent(new Event('omakase:hero-replaced'));
      var csrfMeta = document.querySelector('meta[name="csrf-token"]');
      var csrfToken = csrfMeta ? csrfMeta.getAttribute('content') || '' : '';
      if (domain && csrfToken && typeof window.fetch === 'function') {
        var body = new URLSearchParams();
        body.set('domain', domain);
        body.set('csrf_token', csrfToken);
        fetch('/plus/home/spotlight', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' },
          body: body.toString(),
        }).catch(function () {
          /* Preference persistence failure must not block manual tab switching. */
        });
      }
    });
  }

  function wireHomeCardMenus() {
    var opened = null;
    function closeMenu(menu, restoreFocus) {
      var panel = menu.querySelector('.om-card-menu-panel');
      if (panel.matches(':popover-open')) panel.hidePopover();
      menu.open = false;
      if (opened === menu) opened = null;
      if (restoreFocus) menu.querySelector('summary').focus({ preventScroll: true });
    }
    document.addEventListener('toggle', function (event) {
      var menu = event.target;
      if (!menu.matches?.('details.om-card-menu')) return;
      var panel = menu.querySelector('.om-card-menu-panel');
      if (typeof panel.showPopover !== 'function') return;
      if (!menu.open) {
        closeMenu(menu, false);
        return;
      }
      if (opened && opened !== menu) closeMenu(opened, false);
      opened = menu;
      panel.setAttribute('popover', 'manual');
      panel.showPopover();
      var anchor = menu.querySelector('summary').getBoundingClientRect();
      var bounds = panel.getBoundingClientRect();
      var below = anchor.bottom + 4;
      var top = below + bounds.height <= window.innerHeight - 8 ? below : anchor.top - bounds.height - 4;
      var left = menu.dataset.align === 'start' ? anchor.left : anchor.right - bounds.width;
      panel.style.left = Math.max(8, Math.min(left, window.innerWidth - bounds.width - 8)) + 'px';
      panel.style.top = Math.max(8, top) + 'px';
    }, true);
    document.addEventListener('click', function (event) {
      if (opened && !opened.contains(event.target)) closeMenu(opened, false);
    });
    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape' || !opened) return;
      event.preventDefault();
      closeMenu(opened, true);
    }, true);
    window.addEventListener('resize', function () { if (opened) closeMenu(opened, false); }, { passive: true });
    document.addEventListener('scroll', function (event) {
      if (opened && !(event.target instanceof Node && opened.contains(event.target))) closeMenu(opened, false);
    }, { passive: true, capture: true });
  }

  function wireTrailerModal() {
    var modal = document.querySelector('[data-trailer-modal]');
    if (!modal) return;
    var heading = modal.querySelector('[data-trailer-heading]');
    var external = modal.querySelector('[data-trailer-external]');
    var frame = modal.querySelector('[data-trailer-frame]');
    var closeBtn = modal.querySelector('[data-trailer-close]');
    var lastTrigger = null;

    function closeModal() {
      if (frame) frame.replaceChildren();
      if (typeof modal.close === 'function' && modal.open) modal.close();
      else modal.removeAttribute('open');
      if (lastTrigger && typeof lastTrigger.focus === 'function') {
        lastTrigger.focus({ preventScroll: true });
      }
      lastTrigger = null;
    }

    function openTrailer(videoId, title, trigger) {
      if (!/^[A-Za-z0-9_-]{11}$/.test(videoId || '')) return;
      lastTrigger = trigger || null;
      var label = title ? title + ' Trailer' : 'Trailer';
      if (heading) heading.textContent = label;
      if (external) external.href = 'https://www.youtube.com/watch?v=' + encodeURIComponent(videoId);
      if (frame) {
        var iframe = document.createElement('iframe');
        iframe.src = 'https://www.youtube-nocookie.com/embed/' + encodeURIComponent(videoId) + '?autoplay=1&rel=0';
        iframe.title = label;
        iframe.setAttribute('allow', 'autoplay; encrypted-media; picture-in-picture; fullscreen');
        iframe.setAttribute('allowfullscreen', '');
        iframe.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
        frame.replaceChildren(iframe);
      }
      if (typeof modal.showModal === 'function') modal.showModal();
      else modal.setAttribute('open', '');
      if (closeBtn) closeBtn.focus({ preventScroll: true });
    }

    document.addEventListener('click', function (event) {
      var trigger = event.target.closest ? event.target.closest('[data-trailer-open]') : null;
      if (!trigger) return;
      event.preventDefault();
      openTrailer(trigger.dataset.trailerId, trigger.dataset.trailerTitle, trigger);
    });
    if (closeBtn) closeBtn.addEventListener('click', closeModal);
    modal.addEventListener('cancel', function (event) {
      event.preventDefault();
      closeModal();
    });
    modal.addEventListener('click', function (event) {
      if (event.target === modal) closeModal();
    });
    window.addEventListener('pagehide', function () {
      if (modal.open || modal.hasAttribute('open')) closeModal();
    });
  }

  function wireCleanInputs(root) {
    var scope = root || document;
    if (!document.body || !document.body.classList.contains('product-body')) return;
    Array.prototype.forEach.call(
      scope.querySelectorAll('input[type="search"], input[type="text"]'),
      function (input) {
        if (input.hasAttribute('data-allow-autocomplete')) return;
        if (!input.getAttribute('autocomplete')) input.setAttribute('autocomplete', 'off');
        if (!input.hasAttribute('spellcheck')) input.setAttribute('spellcheck', 'false');
      }
    );
  }

  function wireSettingsNavScroll() {
    var nav = document.querySelector('[data-settings-nav]');
    if (!nav) return;
    var keyY = 'omakase.settings-nav-scroll';
    var keyX = 'omakase.settings-nav-scroll-x';
    var save = function () {
      try {
        window.sessionStorage.setItem(keyY, String(nav.scrollTop));
        window.sessionStorage.setItem(keyX, String(nav.scrollLeft));
      } catch (_err) {
        /* ignore private storage limits */
      }
    };
    try {
      var savedY = Number(window.sessionStorage.getItem(keyY));
      var savedX = Number(window.sessionStorage.getItem(keyX));
      if (Number.isFinite(savedY) && savedY > 0) nav.scrollTop = savedY;
      if (Number.isFinite(savedX) && savedX > 0) nav.scrollLeft = savedX;
    } catch (_err) {
      /* ignore private storage limits */
    }
    var current = nav.querySelector('[aria-current="page"]');
    if (current && typeof current.scrollIntoView === 'function') {
      var navRect = nav.getBoundingClientRect();
      var itemRect = current.getBoundingClientRect();
      var clippedY = itemRect.top < navRect.top || itemRect.bottom > navRect.bottom;
      var clippedX = itemRect.left < navRect.left || itemRect.right > navRect.right;
      if (clippedY || clippedX) {
        current.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
    }
    nav.addEventListener('scroll', save, { passive: true });
    nav.addEventListener('click', function (event) {
      if (event.target && event.target.closest('a')) save();
    });
    var subtabs = document.querySelector('.settings-subtabs');
    if (subtabs) {
      subtabs.addEventListener('click', function (event) {
        if (event.target && event.target.closest('a')) save();
      });
    }
  }

  function wireDownloadConfirm() {
    var modal = document.querySelector('[data-download-confirm-modal]');
    if (!modal) return;
    var heading = modal.querySelector('[data-confirm-heading]');
    var kindEl = modal.querySelector('[data-confirm-kind]');
    var metaEl = modal.querySelector('[data-confirm-meta]');
    var posterEl = modal.querySelector('[data-confirm-poster]');
    var noteEl = modal.querySelector('[data-confirm-note]');
    var submitBtn = modal.querySelector('[data-confirm-submit]');
    var cancelBtn = modal.querySelector('[data-confirm-cancel]');
    var pending = null;

    function close() {
      if (typeof modal.close === 'function' && modal.open) modal.close();
      else modal.removeAttribute('open');
      if (pending && pending.trigger && typeof pending.trigger.focus === 'function') {
        pending.trigger.focus({ preventScroll: true });
      }
      pending = null;
    }

    document.addEventListener('submit', function (event) {
      var form = event.target;
      if (!form || !form.hasAttribute || !form.hasAttribute('data-download-confirm')) return;
      if (form.dataset.confirmApproved === '1') {
        delete form.dataset.confirmApproved;
        return;
      }
      event.preventDefault();
      var submitter = event.submitter || form.querySelector('button[type="submit"]');
      pending = { form: form, submitter: submitter, trigger: submitter || form };
      var title = form.getAttribute('data-confirm-title') || 'Confirm download';
      var kind = form.getAttribute('data-confirm-kind') || 'Download';
      var meta = form.getAttribute('data-confirm-meta') || '';
      var poster = form.getAttribute('data-confirm-poster') || '';
      var action = form.getAttribute('data-confirm-action') || 'Download';
      if (heading) heading.textContent = title;
      if (kindEl) kindEl.textContent = kind;
      if (metaEl) {
        metaEl.textContent = meta;
        metaEl.hidden = !meta;
      }
      if (posterEl) {
        if (poster) {
          posterEl.src = poster;
          posterEl.hidden = false;
        } else {
          posterEl.removeAttribute('src');
          posterEl.hidden = true;
        }
      }
      if (noteEl) {
        noteEl.textContent =
          kind === 'Request title'
            ? 'Send this title to the household owner for review.'
            : 'Omakase will add this title and start looking for media using your connected services.';
      }
      if (submitBtn) {
        submitBtn.textContent = action;
        submitBtn.disabled = false;
      }
      if (typeof modal.showModal === 'function') modal.showModal();
      else modal.setAttribute('open', '');
      if (submitBtn) submitBtn.focus({ preventScroll: true });
    }, true);

    if (submitBtn) {
      submitBtn.addEventListener('click', function () {
        if (!pending) return;
        var form = pending.form;
        var submitter = pending.submitter;
        submitBtn.disabled = true;
        form.dataset.confirmApproved = '1';
        pending = null;
        if (typeof modal.close === 'function' && modal.open) modal.close();
        else modal.removeAttribute('open');
        if (typeof form.requestSubmit === 'function') {
          if (submitter && form.contains(submitter)) form.requestSubmit(submitter);
          else form.requestSubmit();
        } else {
          form.submit();
        }
      });
    }
    if (cancelBtn) cancelBtn.addEventListener('click', close);
    modal.addEventListener('cancel', function (event) {
      event.preventDefault();
      close();
    });
    modal.addEventListener('click', function (event) {
      if (event.target === modal) close();
    });
  }

  function formatRatingValue(raw) {
    if (!raw) return '';
    var num = parseFloat(raw);
    if (!Number.isFinite(num) || num <= 0) return '';
    return Number.isInteger(num) ? String(num) : String(num);
  }

  function syncRatingPicker(picker) {
    if (!picker) return;
    var input = picker.querySelector('[data-rating-value]');
    var display = picker.querySelector('[data-rating-display]');
    var placeholder = picker.getAttribute('data-rating-placeholder') || 'Rate 1 to 10';
    var halfBtn = picker.querySelector('[data-rating-half]');
    var raw = formatRatingValue(input ? input.value : '');
    var num = raw ? parseFloat(raw) : 0;
    var base = raw ? Math.floor(num) : 0;
    var isHalf = raw ? Math.abs(num - base - 0.5) < 0.01 : false;
    if (display) display.textContent = raw ? raw + ' / 10' : placeholder;
    if (halfBtn) {
      halfBtn.setAttribute('aria-pressed', isHalf ? 'true' : 'false');
      halfBtn.classList.toggle('is-active', isHalf);
      halfBtn.disabled = !raw || base >= 10;
    }
    picker.querySelectorAll('[data-rating-option]').forEach(function (btn) {
      var val = parseInt(btn.getAttribute('data-rating-option'), 10);
      var selected = raw && base === val;
      btn.classList.toggle('is-selected', !!selected);
      btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
    });
  }

  window.omakaseSyncRating = function (inputEl) {
    var picker = inputEl && inputEl.closest ? inputEl.closest('[data-rating-picker]') : null;
    if (picker) syncRatingPicker(picker);
  };

  function closeAllRatingPanels(except) {
    document.querySelectorAll('[data-rating-picker]').forEach(function (picker) {
      if (picker === except) return;
      var panel = picker.querySelector('[data-rating-panel]');
      var trigger = picker.querySelector('[data-rating-trigger]');
      if (panel) panel.hidden = true;
      if (trigger) trigger.setAttribute('aria-expanded', 'false');
    });
  }

  function wireRatingPickers() {
    document.querySelectorAll('[data-rating-picker]').forEach(syncRatingPicker);
    document.addEventListener('click', function (event) {
      var picker = event.target.closest ? event.target.closest('[data-rating-picker]') : null;
      if (!picker) {
        closeAllRatingPanels(null);
        return;
      }
      var trigger = event.target.closest('[data-rating-trigger]');
      var option = event.target.closest('[data-rating-option]');
      var halfBtn = event.target.closest('[data-rating-half]');
      var clearBtn = event.target.closest('[data-rating-clear]');
      var input = picker.querySelector('[data-rating-value]');
      var panel = picker.querySelector('[data-rating-panel]');
      var triggerBtn = picker.querySelector('[data-rating-trigger]');
      if (trigger && panel) {
        event.preventDefault();
        var open = panel.hidden;
        closeAllRatingPanels(picker);
        panel.hidden = !open;
        trigger.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) {
          var target = panel.querySelector('.rating-pill.is-selected') || panel.querySelector('[data-rating-option="1"]');
          if (target) target.focus({ preventScroll: true });
        }
        return;
      }
      if (option && input) {
        event.preventDefault();
        var val = parseInt(option.getAttribute('data-rating-option'), 10);
        input.value = String(val);
        input.dispatchEvent(new Event('change', { bubbles: true }));
        syncRatingPicker(picker);
        if (panel) panel.hidden = true;
        if (triggerBtn) {
          triggerBtn.setAttribute('aria-expanded', 'false');
          triggerBtn.focus({ preventScroll: true });
        }
        return;
      }
      if (halfBtn && input) {
        event.preventDefault();
        var cur = parseFloat(input.value);
        if (Number.isFinite(cur) && cur >= 1 && cur < 10) {
          var baseVal = Math.floor(cur);
          var hasHalf = Math.abs(cur - baseVal - 0.5) < 0.01;
          input.value = hasHalf ? String(baseVal) : String(baseVal + 0.5);
          input.dispatchEvent(new Event('change', { bubbles: true }));
          syncRatingPicker(picker);
        }
        return;
      }
      if (clearBtn && input) {
        event.preventDefault();
        input.value = '';
        input.dispatchEvent(new Event('change', { bubbles: true }));
        syncRatingPicker(picker);
        if (panel) panel.hidden = true;
        if (triggerBtn) {
          triggerBtn.setAttribute('aria-expanded', 'false');
          triggerBtn.focus({ preventScroll: true });
        }
      }
    });
    document.addEventListener('keydown', function (event) {
      var picker = event.target.closest ? event.target.closest('[data-rating-picker]') : null;
      if (!picker) return;
      var panel = picker.querySelector('[data-rating-panel]');
      var trigger = picker.querySelector('[data-rating-trigger]');
      if (!panel || panel.hidden) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        panel.hidden = true;
        if (trigger) {
          trigger.setAttribute('aria-expanded', 'false');
          trigger.focus({ preventScroll: true });
        }
        return;
      }
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        var pills = Array.prototype.slice.call(panel.querySelectorAll('[data-rating-option]'));
        var idx = pills.indexOf(document.activeElement);
        if (idx !== -1) {
          event.preventDefault();
          var nextIdx = event.key === 'ArrowRight'
            ? (idx + 1) % pills.length
            : (idx - 1 + pills.length) % pills.length;
          pills[nextIdx].focus({ preventScroll: true });
        }
      }
    });
  }

  function wireEpisodeSteppers() {
    document.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('[data-step-delta]') : null;
      if (!btn) return;
      var wrap = btn.closest('[data-episode-stepper]');
      var input = wrap ? wrap.querySelector('input[type="number"]') : null;
      if (!input) return;
      event.preventDefault();
      var delta = parseInt(btn.getAttribute('data-step-delta'), 10) || 0;
      var minVal = input.min !== '' ? parseInt(input.min, 10) : 0;
      var maxVal = input.max !== '' ? parseInt(input.max, 10) : Infinity;
      var cur = parseInt(input.value, 10);
      if (!Number.isFinite(cur)) cur = 0;
      var nextVal = Math.max(minVal, Math.min(maxVal, cur + delta));
      input.value = String(nextVal);
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  }

  function start() {
    var dialog = document.querySelector('[data-edit-home]');
    if (dialog) wireEditHome(dialog);
    wireOpeners();
    wireTrailerModal();
    wireDownloadConfirm();
    wireRatingPickers();
    wireEpisodeSteppers();
    wireArtwork();
    wireArtworkPreference();
    wireMobilePanels();
    wireHomeFeature();
    wireHomeCardMenus();
    wireSettingsNavScroll();
    wireCleanInputs();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
  document.addEventListener('omakase:home-ready', function () {
    var dialog = document.querySelector('[data-edit-home]');
    if (dialog) wireEditHome(dialog);
  });
  document.addEventListener('omakase:rows-ready', function (event) {
    wireCleanInputs(event.detail);
    if (event.detail && event.detail.querySelectorAll) {
      event.detail.querySelectorAll('[data-rating-picker]').forEach(syncRatingPicker);
    }
  });
})();
