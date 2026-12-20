/* Runs synchronously before paint to prevent unstyled artwork flashes. */
(function () {
  'use strict';
  var dimArtwork = false;
  try {
    dimArtwork = window.localStorage.getItem('omakase.dim-artwork') === '1';
  } catch (_) { /* A private browser may block local storage. */ }
  document.documentElement.toggleAttribute('data-dim-artwork', dimArtwork);
})();
