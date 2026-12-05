(() => {
  'use strict';
  for (const slot of document.querySelectorAll('[data-similar-url]')) {
    const url = slot.dataset.similarUrl;
    if (!url) continue;
    let loaded = false;
    const load = () => {
      if (loaded) return;
      loaded = true;
      fetch(url, {
        credentials: 'same-origin',
        cache: 'no-store',
        signal: AbortSignal.timeout(8000),
      })
        .then(async (response) => {
          if (!response.ok || response.redirected) return;
          const html = (await response.text()).trim();
          if (!html) return;
          slot.innerHTML = html;
          document.dispatchEvent(new CustomEvent('omakase:rows-ready', { detail: slot }));
        })
        .catch(() => {
          // Non-critical recommendation rail fails quietly offline.
        });
    };
    if (typeof IntersectionObserver === 'function') {
      const observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            observer.disconnect();
            load();
          }
        },
        { rootMargin: '240px 0px' },
      );
      observer.observe(slot);
    } else {
      load();
    }
  }
})();
