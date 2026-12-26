/* Runs before first paint, so saved display choices never flash. */
(function () {
  'use strict';
  var root = document.documentElement;
  root.classList.add('js');
  try {
    if (localStorage.getItem('omakase.dim-artwork') === '1') root.setAttribute('data-dim-artwork', '');
    var side = localStorage.getItem('omakase.side');
    if (side === 'mini' || side === 'full') root.setAttribute('data-side', side);
    if (localStorage.getItem('omakase.view') === 'rows') root.setAttribute('data-view', 'rows');
  } catch (_) { /* A private window may block storage; the defaults still work. */ }
})();
