/* Omakase playback uses the supplied Shaka UI. All state writes are serialized. */
(() => {
  'use strict';
  const { EventQueue, selectedTracks, browserCapabilities, subtitlePreference, nextEpisodeUrl, trackLanguage, episodePresentation, normalizeUnknownTrackLanguage, subtitleChoices, initialSubtitleValue, subtitleMenuKey, switchSubtitleRenderer, audioPreference, eventPosition, playbackRateConfiguration, eventPlaybackRate, styledSubtitleTracks, SessionPreparation, startPayload, exitSnapshot, TerminalCheckpoint } = (typeof require === 'function' ? require('./web-player-protocol.js') : globalThis.OmakasePlayerProtocol);
  const { enforcePlayback, guardedPlay, enhanceRangeControls, playbackTime, playerControlsConfiguration, relativeSeekTarget, qualityChoices, streamInfo, seekLanded, waitForSeek, SmoothTimeline, shouldReloadOnSeek, validatedSkipSegments, activeSkipSegment } = (typeof require === 'function' ? require('./web-player-timeline.js') : globalThis.OmakasePlayerTimeline);
  const { settingsMenuTypes } = (typeof require === 'function' ? require('./web-player-menus.js') : globalThis.OmakasePlayerMenus);
  if (typeof module !== 'undefined' && module.exports) module.exports = { failureMessage, normalizeUnknownTrackLanguage, trackLanguage, episodePresentation, relativeSeekTarget, playbackTime, settingsMenuTypes, playerControlsConfiguration, qualityChoices, streamInfo, waitForSeek, shouldReloadOnSeek, SmoothTimeline, validatedSkipSegments, activeSkipSegment, EventQueue, selectedTracks, browserCapabilities, subtitlePreference, audioPreference, eventPosition, playbackRateConfiguration, eventPlaybackRate, styledSubtitleTracks, enhanceRangeControls, SessionPreparation, startPayload, exitSnapshot, TerminalCheckpoint, enforcePlayback, guardedPlay, nextEpisodeUrl, subtitleChoices, initialSubtitleValue, subtitleMenuKey, switchSubtitleRenderer };
  if (typeof document === 'undefined') return;
  const root = document.querySelector('[data-web-player]');
  if (!root) return;
  const assetVersion = document.currentScript ? new URL(document.currentScript.src).search : '';
  const movedNodes = new Map();
  const find = name => root.querySelector(`[data-player-${name}]`) || movedNodes.get(name) || null;
  for (const name of ['ass-options', 'ass-select', 'ass-status', 'caption-mode-note', 'subtitle-unavailable', 'next']) movedNodes.set(name, find(name));
  const config = JSON.parse(document.getElementById('web-player-config').textContent);
  const video = find('video');
  const container = find('container');
  const trackSlot = find('track-slot');
  let chromeTimer;
  let keyboardFocus = false;
  function hasKeyboardFocusInPlayer() {
    const active = document.activeElement;
    return Boolean(
      keyboardFocus && active && root.contains(active) && active !== video
    );
  }
  function syncKeyboardFocusState() {
    container.toggleAttribute('data-keyboard-focus', hasKeyboardFocusInPlayer());
  }
  function wakePlayerChrome() {
    window.clearTimeout(chromeTimer);
    syncKeyboardFocusState();
    container.removeAttribute('data-fullscreen-idle');
    container.removeAttribute('data-cinema-idle');
    if (video.paused || video.ended) return;
    chromeTimer = window.setTimeout(() => {
      syncKeyboardFocusState();
      if (video.paused || video.ended || hasKeyboardFocusInPlayer() || timeline?.dragging) return;
      if (container.querySelector(':is(.shaka-overflow-menu, .shaka-settings-menu):not(.shaka-hidden), .web-player-timeline :active')) return;
      const active = document.activeElement;
      container.setAttribute('data-cinema-idle', '');
      if (active instanceof HTMLElement && root.contains(active) && active !== video) active.blur();
    }, 3000);
  }
  document.addEventListener('fullscreenchange', wakePlayerChrome);
  document.addEventListener('keydown', event => {
    if (['Tab', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown', 'Enter', ' '].includes(event.key)) {
      keyboardFocus = true;
    }
    wakePlayerChrome();
  }, { capture: true });
  document.addEventListener('pointerdown', event => {
    keyboardFocus = false;
    syncKeyboardFocusState();
    if (event.pointerType !== 'touch' && event.target instanceof Node && root.contains(event.target)) wakePlayerChrome();
  }, { capture: true });
  for (const event of ['play', 'playing', 'pause', 'ended']) video.addEventListener(event, wakePlayerChrome);
  for (const event of ['pointermove', 'pointerup', 'pointerleave']) {
    root.addEventListener(event, input => { if (input.pointerType !== 'touch') wakePlayerChrome(); });
  }
  root.addEventListener('focusin', wakePlayerChrome);
  root.addEventListener('focusout', () => {
    window.setTimeout(() => {
      syncKeyboardFocusState();
      if (!container.hasAttribute('data-cinema-idle')) wakePlayerChrome();
    }, 0);
  });
  container.addEventListener('touchend', event => {
    if (container.hasAttribute('data-cinema-idle')) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
    wakePlayerChrome();
  }, { capture: true });
  const status = find('status');
  const saved = find('save');
  const start = find('start');
  const startPanel = find('start-panel');
  const loading = find('loading');
  const restart = find('restart');
  const retry = find('retry');
  const reload = find('reload');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  let session = null;
  let player = null;
  let failedStreamRelease = null;
  let mediaUri = null;
  let timeline = null;
  let transportLayoutObserver = null;
  let seekTo = null;
  let activeSeekSession = null;
  let seekOrigin = null;
  let overlay = null;
  let queue = null;
  let ready = false;
  let starting = false;
  let leaving = false;
  let triedAgain = false;
  let regularStreamVersion = null;
  let cloudProviderOnly = false;
  let failed = false;
  let periodic = null;
  let captions = null;
  let bitmapRenderer = null;
  let bitmapTracks = [];
  let captionTasks = Promise.resolve();
  let captionIntent = 0;
  let assTracks = [];
  let cloudSubtitleTracks = [];
  const cloudTrackUrlById = new Map();
  let activeCloudTrackUrl = null;
  let customTextId = null;
  const STALE_BACKGROUND_MS = 240_000;
  let hiddenAt = null;
  let returnedFromStaleBackgroundAt = 0;
  let subtitleOverride = null;
  let captionLoading = false;
  let subtitlePending = false;
  let lastPlaybackRate = 1;
  let samplingEpoch = 0;
  let preparation = null;
  let attempt = 0;
  let priorExitUnconfirmed = false;
  let controlsRegistered = false;
  const barItems = new Set();
  let nextCandidate = config.next_url;
  let tabStorage = null;
  try { tabStorage = window.sessionStorage; } catch { /* Exit saving remains best effort without tab storage. */ }
  const terminalCheckpoint = new TerminalCheckpoint(tabStorage);
  const subtitleDefault = find('caption-default');
  const subtitleDefaultKey = `omakase.subtitleDefault.v1.${config.subtitle_viewer_id}`;
  try {
    const stored = window.localStorage.getItem(subtitleDefaultKey);
    if (['anime', 'always', 'off'].includes(stored)) subtitleDefault.value = stored;
  } catch { /* Browser storage is optional. */ }
  const playbackState = () => ({ ready, failed, leaving, captionLoading });
  // Supplied controls call this instance method. Gate before native play so a
  // terminal error cannot restart buffered media or create an unhandled aborted
  // play promise. Native browser controls are also guarded by the events below.
  video.play = guardedPlay(video, video.play.bind(video), playbackState);

  async function post(path, body, keepalive = false, timeoutMs = 10000, externalSignal = null, expectedStatus = null) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (externalSignal?.aborted) abort();
    externalSignal?.addEventListener('abort', abort, { once: true });
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(path, {
        method: 'POST', credentials: 'same-origin', keepalive, signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf || '', Accept: 'application/json' },
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        const error = new Error('Playback request failed');
        error.status = response.status;
        const body = await response.json().catch(() => null);
        error.code = body?.code || (body?.detail === 'publication_read_conflict' ? body.detail : null);
        error.detail = typeof body?.detail === 'string' ? body.detail : null;
        error.source = body?.source;
        throw error;
      }
      if (expectedStatus !== null && response.status !== expectedStatus) throw new Error('Playback save acknowledgement unavailable');
      return response.status === 204 ? {} : await response.json();
    } finally { window.clearTimeout(timeout); externalSignal?.removeEventListener('abort', abort); }
  }
  function sessionPath(suffix = '') { return `/plus/api/playback/sessions/${encodeURIComponent(session.session_id)}${suffix}`; }
  function setLoading(label = '', opening = false) {
    loading.hidden = !label;
    loading.classList.toggle('is-opening', opening);
    if (label) find('loading-label').textContent = label;
  }
  // What the viewer is told when playback does not start. A curated sentence for codes the
  // player understands, then the server's own sentence when it gave one, and only then the
  // generic line. "Check your connection" must never replace a known reason such as
  // "No matching Real-Debrid file for this title."
  function failureMessage(error, { blocked = false, saving = false } = {}) {
    const descriptions = {
      unsupported_browser: 'This browser cannot decode the selected video track.',
      unsupported_browser_audio: 'This browser cannot decode the selected audio track.',
      unsupported_codec: 'This browser cannot decode this video or audio format.',
      unsupported_source: 'This source format is unavailable in the web player.',
      styled_subtitles_unsupported: 'This browser cannot display the styled subtitles on this version.',
      stream_start_timeout: 'The media server took too long to open this title.',
      stream_start_failed: 'The media server could not start the stream.',
      saved_position_unavailable: 'The stream did not reach your saved position. Try again in a moment.',
      stream_worker_unavailable: 'The streaming worker is temporarily unavailable.',
      stream_cache_unavailable: 'The server could not open its streaming cache.',
      stream_capacity: 'This copy is too large to prepare here. You can open it in Plex from Playback options.',
      compatible_stream_unavailable: 'The media server could not open this copy in the player. Try again or open it in Plex.',
      publication_read_conflict: 'The library was updating while this title opened.',
    };
    if (blocked) return 'Your session or library access changed. Reload the player to check access again.';
    if (saving) return 'Progress could not be saved. Reload to continue with your last confirmed save.';
    if (descriptions[error?.code]) return descriptions[error.code];
    if (error?.status === 415) return 'This version is unavailable in the web player.';
    if (error?.status === 503) return 'The server could not prepare this title.';
    if (typeof error?.detail === 'string' && error.detail && error.status >= 400 && error.status < 500) {
      return error.detail;
    }
    return 'The player could not load this stream. Check your connection and try again.';
  }
  function showError(error, saving = false) {
    if (!leaving && returnedFromStaleBackgroundAt > 0 && (Date.now() - returnedFromStaleBackgroundAt < 15_000) && overviewReturnUrl()) {
      returnToOverviewSilently();
      return;
    }
    const controlsHadFocus = container.contains(document.activeElement);
    setLoading();
    startPanel.hidden = true;
    failed = true;
    // Stop event capture before pause, so a failing save cannot enqueue another write.
    ready = false;
    find('timeline').disabled = true; find('skip').hidden = true;
    find('ass-select').disabled = true;
    refreshBarControls();
    container.setAttribute('data-playback-failed', '');
    overlay?.getControls().setEnabledShakaControls(false);
    video.pause();
    const blocked = [401, 403, 409].includes(error.status);
    void stopCaptions().catch(() => {});
    if ((blocked || saving) && player && !failedStreamRelease) {
      const failedPlayer = player;
      failedStreamRelease = failedPlayer.unload().catch(() => {}).then(() => {
        video.srcObject = null;
        video.removeAttribute('src');
        video.load();
      });
    }
    window.clearInterval(periodic);
    const errorPanel = find('error');
    errorPanel.hidden = false;
    find('error-text').textContent = failureMessage(error, { blocked, saving });
    if (safeLink(find('plex'), error.source?.plex_url)) find('fallback').hidden = true;
    status.textContent = 'Playback paused.';
    reload.hidden = !(blocked || saving);
    retry.hidden = blocked || saving || error.status === 415 || triedAgain;
    find('play-from-start').hidden = blocked || saving || error.code !== 'saved_position_unavailable';
    restart.disabled = true;
    start.disabled = true;
    if (saving) saved.textContent = 'Progress save interrupted.';
    const recovery = errorPanel.querySelector('button:not([hidden]), a[href]') ?? errorPanel;
    if (document.fullscreenElement === container) {
      void document.exitFullscreen().then(() => { if (failed && !leaving) recovery.focus(); }).catch(() => {});
    } else if (controlsHadFocus) {
      recovery.focus();
    }
  }
  function tracks() {
    const selected = selectedTracks(player);
    const textId = customTextId ?? selected.text_id;
    // An absent or still-loading caption is not an explicit preference for Off.
    return { ...selected, text_id: captionLoading || subtitlePending || (textId === 'off' && subtitleOverride !== 'off') ? null : textId };
  }
  function playbackSnapshot(event) {
    const position = eventPosition(video.currentTime, session?.duration_seconds);
    if (position === null) return null;
    const playbackRate = eventPlaybackRate(video.playbackRate, lastPlaybackRate);
    const rawRate = Number(video.playbackRate);
    if (Number.isFinite(rawRate) && rawRate >= 0.25 && rawRate <= 2) lastPlaybackRate = playbackRate;
    return {
      event, position_seconds: position,
      playing: !['pause', 'ended'].includes(event) && !video.paused && !video.ended && !video.seeking && video.readyState >= 3,
      playback_rate: playbackRate, ...tracks(),
    };
  }
  function capture(event, keepalive = false, resample = true) {
    if (!ready || !queue || activeSeekSession === session) return;
    if (event !== 'progress' || !resample) samplingEpoch++;
    const epoch = samplingEpoch;
    const source = session;
    const snapshot = playbackSnapshot(event);
    if (!snapshot) return;
    saved.textContent = 'Saving progress…';
    const sample = resample && ['play', 'progress'].includes(event) ? () => {
      if (epoch !== samplingEpoch || source !== session || !ready || video.seeking || video.paused !== !snapshot.playing) return null;
      return playbackSnapshot(event);
    } : null;
    queue.push(snapshot, keepalive, sample);
  }
  function safeLink(node, value, localOnly = false) {
    if (typeof value !== 'string' || !value) return false;
    try {
      const url = new URL(value, window.location.origin);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || (localOnly && url.origin !== window.location.origin)) return false;
      node.href = url.href;
      node.hidden = false;
      return true;
    } catch { return false; }
  }
  const trackMenuSelector = '.omakase-audio-menu, .omakase-subtitles-menu';
  function phoneTrackSurface() {
    return window.matchMedia('(max-width: 640px)').matches && document.fullscreenElement !== container;
  }
  function openTrackMenu() {
    return [...barItems].find(item => item.menu?.matches(trackMenuSelector) && !item.menu.classList.contains('shaka-hidden'));
  }
  function positionTrackMenus() {
    if (!phoneTrackSurface()) { trackSlot.hidden = true; return; }
    const viewport = window.visualViewport?.height || window.innerHeight;
    const frame = container.getBoundingClientRect();
    const item = openTrackMenu();
    if (frame.bottom <= 0 || frame.top >= viewport) {
      const x = window.scrollX, y = window.scrollY;
      trackSlot.hidden = true;
      if (item) {
        item.backButton.click(); window.scrollTo({ left: x, top: y, behavior: 'instant' });
      }
      return;
    }
    const top = frame.bottom + 8;
    container.style.setProperty('--player-track-menu-left', `${frame.left}px`);
    container.style.setProperty('--player-track-menu-width', `${frame.width}px`);
    container.style.setProperty('--player-track-menu-top', `${top}px`);
    container.style.setProperty('--player-track-menu-height', `${Math.min(360, Math.max(96, viewport - top - 12))}px`);
    if (!item) { trackSlot.hidden = true; return; }
    // Keep the actual menu under Shaka's controls. Its reserved page space is
    // a sibling of the stage, so menus never resize the video or ASS canvas.
    const opening = trackSlot.hidden;
    const height = item.menu.getBoundingClientRect().height;
    trackSlot.style.blockSize = `${height + 8}px`;
    trackSlot.hidden = false;
    if (opening && top + height > viewport - 12) {
      trackSlot.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      positionTrackMenus();
    }
  }
  let trackMenuFrame = 0;
  const schedulePositionTrackMenus = () => {
    if (!trackMenuFrame) trackMenuFrame = requestAnimationFrame(() => { trackMenuFrame = 0; positionTrackMenus(); });
  };
  window.addEventListener('resize', schedulePositionTrackMenus);
  window.addEventListener('scroll', schedulePositionTrackMenus, { passive: true });
  document.addEventListener('fullscreenchange', schedulePositionTrackMenus);
  window.visualViewport?.addEventListener('resize', schedulePositionTrackMenus);
  document.addEventListener('pointerdown', event => {
    if (!phoneTrackSurface() || !(event.target instanceof Element)) return;
    const item = openTrackMenu();
    if (!item || item.menu.contains(event.target) || item.button.contains(event.target) || event.target.closest('.web-player-timeline')) return;
    item.backButton.click(); positionTrackMenus();
  }, { capture: true });
  function configureControls() {
    if (!overlay) return;
    const styledActive = typeof customTextId === 'string' && customTextId.startsWith('ass:');
    video.disablePictureInPicture = true;
    overlay.configure(playerControlsConfiguration());
    normalizeUnknownTrackLanguage(overlay.getControls().getLocalization());
    transportLayoutObserver?.disconnect();
    const panel = container.querySelector('.shaka-controls-button-panel');
    if (panel) {
      const transport = panel.closest('.shaka-bottom-controls');
      const measureTransport = () => {
        const height = panel.getBoundingClientRect().height;
        if (height > 0) container.style.setProperty('--player-row-height', `${height}px`);
        const transportHeight = transport?.getBoundingClientRect().height;
        if (transportHeight > 0) container.style.setProperty('--player-inline-controls', `${Math.ceil(transportHeight)}px`);
        positionTrackMenus();
      };
      measureTransport();
      transportLayoutObserver = new ResizeObserver(measureTransport);
      transportLayoutObserver.observe(panel);
      if (transport) transportLayoutObserver.observe(transport);
      for (const menu of container.querySelectorAll(trackMenuSelector)) transportLayoutObserver.observe(menu);
    }
    enhanceRangeControls(container);
    find('caption-mode-note').hidden = !styledActive;
    refreshBarControls();
  }
  function refreshBarControls() {
    const next = nextEpisodeUrl(nextCandidate, config, window.location.origin);
    const sidebar = find('sidebar-next');
    sidebar.hidden = !next;
    if (next) sidebar.href = next;
    else sidebar.removeAttribute('href');
    for (const item of barItems) { item.checkAvailability(); if ((!ready || failed) && item.menu) { item.menu.classList.add('shaka-hidden'); item.button.setAttribute('aria-expanded', 'false'); } }
    if (!ready || failed) trackSlot.hidden = true;
  }
  function updateEpisodeDetails(target) {
    if (config.episode_number <= 0 || !target) return;
    const presentation = episodePresentation(config.episode_number, target.episode_name, target.episode_summary);
    if (typeof target.episode_name === 'string' && target.episode_name.trim()) find('episode-heading').textContent = presentation.heading;
    if (presentation.summary) {
      const synopsis = find('episode-synopsis'); synopsis.textContent = presentation.summary; synopsis.hidden = false;
      const series = find('series-synopsis'); if (series) series.hidden = true;
    }
  }
  function registerBarControls() {
    if (controlsRegistered) return;
    controlsRegistered = true;
    const { QualityMenu, AudioMenu, SubtitlesMenu, StreamInfoMenu } = settingsMenuTypes(shaka, {
      document, find, state: () => ({ ready, failed, captionLoading, subtitlePending }),
      positionTrackMenus,
      register: item => barItems.add(item), unregister: item => barItems.delete(item),
      selectSubtitle: id => chooseSubtitle(id),
      streamInfo: () => streamInfo(video, player.getVariantTracks().find(track => track.active), player.getStats(), session),
    });
    class NextEpisode extends shaka.ui.Element {
      constructor(parent, controls) { super(parent, controls); this.link = find('next'); parent.appendChild(this.link); this.link.hidden = config.episode_number === 0; barItems.add(this); this.checkAvailability(); }
      checkAvailability() {
        const candidate = nextEpisodeUrl(nextCandidate, config, window.location.origin);
        const enabled = !!candidate && ready && !failed;
        this.link.removeAttribute('href'); if (enabled) this.link.href = candidate;
        this.link.setAttribute('aria-disabled', String(!enabled)); this.link.setAttribute('aria-label', candidate ? 'Next episode' : 'Next episode unavailable');
        this.link.querySelector('[data-next-label]').textContent = candidate ? 'Next episode' : 'No next episode';
        this.link.querySelector('[data-next-compact]').textContent = candidate ? 'Next episode' : '';
        this.link.title = candidate ? 'Open the next episode in this series and library' : 'No next episode is available in this library';
      }
      release() { barItems.delete(this); super.release(); }
    }
    class SeekStep extends shaka.ui.Element {
      constructor(parent, controls, delta) {
        super(parent, controls);
        this.button = document.createElement('button'); this.button.type = 'button';
        this.button.className = `omakase-seek-step omakase-seek-${delta < 0 ? 'backward' : 'forward'} shaka-no-propagation`;
        this.button.setAttribute('aria-label', `Seek ${delta < 0 ? 'backward' : 'forward'} 10 seconds`);
        this.button.title = this.button.getAttribute('aria-label');
        this.button.textContent = delta < 0 ? '−10' : '+10';
        this.button.addEventListener('click', event => {
          event.stopPropagation();
          if (!ready || failed || leaving) return;
          const target = relativeSeekTarget(video.currentTime, timeline?.requested(), delta, session?.duration_seconds);
          if (target !== null) seekTo?.(target);
        });
        this.button.addEventListener('keydown', event => { if (['Enter', ' '].includes(event.key)) event.stopPropagation(); });
        parent.appendChild(this.button); barItems.add(this); this.checkAvailability();
      }
      checkAvailability() { this.button.disabled = !ready || failed; }
      release() { barItems.delete(this); super.release(); }
    }
    for (const [name, Type] of [['omakase_quality', QualityMenu], ['omakase_audio', AudioMenu], ['omakase_subtitles', SubtitlesMenu], ['omakase_stream_info', StreamInfoMenu]]) shaka.ui.OverflowMenu.registerElement(name, { create: (parent, controls) => new Type(parent, controls) });
    for (const [name, Type] of [['omakase_audio', AudioMenu], ['omakase_subtitles', SubtitlesMenu]]) shaka.ui.Controls.registerElement(name, { create: (parent, controls) => new Type(parent, controls) });
    for (const [name, delta] of [['omakase_rewind', -10], ['omakase_forward', 10]]) shaka.ui.Controls.registerElement(name, { create: (parent, controls) => new SeekStep(parent, controls, delta) });
    shaka.ui.Controls.registerElement('omakase_next', { create: (parent, controls) => new NextEpisode(parent, controls) });
    shaka.ui.Controls.registerElement('omakase_time', { create: parent => {
      const clock = find('clock');
      parent.appendChild(clock);
      return { release() { find('bar-storage').appendChild(clock); } };
    } });
  }
  async function stopCaptions() {
    captionIntent++;
    bitmapRenderer?.destroy();
    bitmapRenderer = null;
    const old = captions;
    captions = null;
    captionLoading = false;
    captionTasks = captionTasks.catch(() => {}).then(async () => { if (old) await old.destroy(); });
    await captionTasks;
  }
  function captionUnavailable() {
    customTextId = 'off';
    activeCloudTrackUrl = null;
    bitmapRenderer?.destroy();
    bitmapRenderer = null;
    void captions?.clear().catch(() => {});
    player?.selectTextTrack(null);
    find('ass-select').value = 'off';
    find('ass-status').textContent = 'Subtitles unavailable.';
    refreshBarControls();
  }
  function chooseSubtitle(id) {
    subtitleOverride = id;
    return changeCaption(id);
  }

  function changeCaption(id) {
    const intent = ++captionIntent;
    const source = session;
    captionLoading = true;
    const selector = find('ass-select');
    if ([...selector.options].some(option => option.value === id)) selector.value = id;
    find('ass-status').textContent = id === 'off' ? 'Turning subtitles off…' : id.startsWith('native:') ? 'Preparing browser subtitles…' : id.startsWith('bitmap:') ? 'Preparing image subtitles…' : 'Preparing styled subtitles…';
    selector.disabled = true;
    if (id.startsWith('ass:')) video.disablePictureInPicture = true;
    refreshBarControls();
    const task = captionTasks.catch(() => {}).then(async () => {
      if (intent !== captionIntent || source !== session || leaving) return;
      try {
        bitmapRenderer?.destroy();
        bitmapRenderer = null;
        if (id.startsWith('bitmap:')) {
          const track = bitmapTracks.find(track => `bitmap:${track.id}` === id);
          if (!track) throw new Error('Subtitle track unavailable');
          await captions?.clear();
          if (intent !== captionIntent || source !== session || leaving) return;
          player.selectTextTrack(null);
          const { BitmapSubtitles } = await import('/plus/static/web-bitmap.js' + assetVersion);
          if (intent !== captionIntent || source !== session || leaving) return;
          bitmapRenderer = new BitmapSubtitles({
            video,
            container,
            url: track.url,
            onStatus: ({ state, message }) => {
              if (intent !== captionIntent || source !== session || leaving || customTextId !== id) return;
              find('ass-status').textContent = message || (state === 'ready' ? 'Image subtitles ready.' : 'Preparing image subtitles…');
            },
          });
          customTextId = id;
          activeCloudTrackUrl = null;
        } else {
          let nativeTracks = player.getTextTracks();
          if (id.startsWith('native:') && !nativeTracks.some(track => track.id != null && `native:${track.id}` === id) && cloudSubtitleTracks.length) {
            const targetUrl = cloudTrackUrlById.get(id.slice('native:'.length));
            const reattached = await attachCloudSubtitleTracks(player, () => intent === captionIntent && source === session && !leaving, cloudSubtitleTracks);
            if (intent !== captionIntent || source !== session || leaving) return;
            nativeTracks = player.getTextTracks();
            if (targetUrl && !nativeTracks.some(track => track.id != null && `native:${track.id}` === id)) {
              for (const [mappedId, url] of cloudTrackUrlById.entries()) {
                if (url === targetUrl) {
                  id = `native:${mappedId}`;
                  if (subtitleOverride?.startsWith('native:')) subtitleOverride = id;
                  break;
                }
              }
            }
            if (reattached) {
              const activeSelector = find('ass-select');
              renderSubtitleOptions(activeSelector, nativeTracks);
              if ([...activeSelector.options].some(option => option.value === id)) activeSelector.value = id;
            }
          }
          if (!await switchSubtitleRenderer(id, {
            nativeTracks, styledTracks: assTracks,
            clearStyled: async () => { if (captions) await captions.clear(); },
            selectNative: track => player.selectTextTrack(track), setCustom: value => { customTextId = value; },
            current: () => intent === captionIntent && source === session && !leaving,
            loadStyled: async track => {
            if (!browserCapabilities(window, video).ass_supported) throw Object.assign(new Error('Styled subtitles unavailable'), { code: 'ass_display' });
            if (!captions) {
              const { OmakaseASS } = await import('/plus/static/web-ass.js' + assetVersion);
              if (intent !== captionIntent || source !== session || leaving) return;
              const controller = new OmakaseASS({ video, container, onError: () => {
                if (captions === controller && source === session && !leaving) captionUnavailable();
              } });
              captions = controller;
            }
            const success = await captions.setTrack({ url: track.url, fonts: source.fonts || [], timeOffset: 0 });
            return success;
            },
          })) return;
          if (id.startsWith('ass:')) { customTextId = id; activeCloudTrackUrl = null; }
          else if (id.startsWith('native:')) activeCloudTrackUrl = cloudTrackUrlById.get(id.slice('native:'.length)) ?? activeCloudTrackUrl;
          else { customTextId = 'off'; activeCloudTrackUrl = null; }
        }
        if (intent !== captionIntent || source !== session || leaving) return;
        find('ass-select').value = id;
        find('ass-status').textContent = id === 'off' ? (assTracks.length ? 'Styled subtitles are off.' : 'Subtitles are off.') : id.startsWith('native:') ? 'Browser subtitle track selected.' : id.startsWith('bitmap:') ? 'Image subtitles selected.' : 'Styled subtitles ready.';
        captionLoading = false;
        refreshBarControls();
        capture('progress');
      } catch {
        if (intent === captionIntent && source === session && !leaving) captionUnavailable();
      } finally { if (intent === captionIntent) { captionLoading = false; find('ass-select').disabled = !ready || failed; refreshBarControls(); } }
    });
    captionTasks = task;
    return task;
  }
  async function pollStreamSubtitles(url, current, maxDelay) {
    const deadline = performance.now() + 130000;
    let delay = 300;
    while (current() && performance.now() < deadline) {
      try {
        const response = await fetch(url, {
          method: 'HEAD', credentials: 'same-origin', cache: 'no-store',
          signal: AbortSignal.timeout(5000),
        });
        if (!current()) return null;
        if (response.status === 200) return response;
        if (![202, 429, 503].includes(response.status)) return null;
      } catch { /* A timed-out status check can be retried. */ }
      await new Promise(resolve => window.setTimeout(resolve, delay));
      delay = Math.min(delay * 2, maxDelay);
    }
    return null;
  }
  async function finishStreamSubtitles(target, current) {
    const complete = new URL(target.subtitle_url, window.location.origin);
    complete.searchParams.set('complete', 'true');
    if (!await pollStreamSubtitles(complete.href, current, 2000) || !ready) return;
    const id = 'ass:' + target.subtitle_track.plex_stream_id;
    const intent = captionIntent;
    const selected = () => current() && captionIntent === intent && customTextId === id;
    // Keep the current canvas and fonts. The full script includes the early cues.
    captionTasks = captionTasks.catch(() => {}).then(async () => {
      if (selected()) await captions?.replaceTrack(complete.href, selected);
    }).catch(() => { /* Keep the early cues if the upgrade fails. */ });
  }
  async function watchStreamSubtitles(target) {
    if (!target?.subtitle_url || !target.subtitle_track) return;
    const current = () => !leaving && !failed && session === target;
    subtitlePending = true;
    refreshBarControls();
    find('subtitle-unavailable').hidden = true;
    find('ass-status').textContent = 'Subtitles are still preparing.';
    const response = await pollStreamSubtitles(target.subtitle_url, current, 1000);
    if (!current()) return;
    subtitlePending = false;
    if (response) {
      target.subtitles = [{ ...target.subtitle_track, url: target.subtitle_url }];
      if (ready) await prepareTracks();
      if (response.headers.get('X-Omakase-Subtitle-Complete') === '0') {
        void finishStreamSubtitles(target, current);
      }
    } else if (ready && !player.getTextTracks().length && subtitleOverride !== 'off') {
      captionUnavailable();
    } else {
      refreshBarControls();
    }
  }
  function subtitlePolicy() {
    return subtitleDefault.value === 'anime' ? (config.catalog_target ? 'auto' : 'always') : subtitleDefault.value;
  }
  function fetchCloudSubtitleManifest(target) {
    const statusPath = target?.cloud_subtitles_url;
    if (typeof statusPath !== 'string' || !/^\/plus\/cloud\/media\/[a-f0-9]{32}\/subtitles\.json$/.test(statusPath)) {
      return Promise.resolve(null);
    }
    const mediaDirectory = statusPath.slice(0, -'subtitles.json'.length);
    const current = () => session === target && !failed && !leaving;
    subtitlePending = true;
    refreshBarControls();
    return (async () => {
      const deadline = performance.now() + 75000;
      let delay = 300;
      try {
        while (current() && performance.now() < deadline) {
          const response = await fetch(statusPath, {
            credentials: 'same-origin', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(5000),
          });
          if (!current()) return null;
          if (response.status === 202) {
            await new Promise(resolve => window.setTimeout(resolve, delay));
            delay = Math.min(delay * 2, 2000);
            continue;
          }
          if (!response.ok) return null;
          const { tracks: payload } = await response.json();
          if (!Array.isArray(payload)) return null;
          const validated = [];
          for (const track of payload.slice(0, 8)) {
            if (typeof track?.url !== 'string' || !track.url.startsWith(mediaDirectory) ||
                !/^subtitles[0-7]\.vtt$/.test(track.url.slice(mediaDirectory.length))) continue;
            const language = typeof track.language === 'string' && /^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i.test(track.language) ? track.language : 'und';
            const label = typeof track.name === 'string' ? track.name.slice(0, 40) : undefined;
            validated.push({ url: track.url, language, label });
          }
          return validated;
        }
      } catch { /* Subtitle discovery is independent of playback. */ }
      return null;
    })();
  }
  async function attachCloudSubtitleTracks(owningPlayer, current, trackList) {
    if (!owningPlayer || !Array.isArray(trackList) || !trackList.length) return false;
    const prevLoading = captionLoading;
    captionLoading = true;
    let added = false;
    try {
      const existingIds = new Set(owningPlayer.getTextTracks().map(track => String(track.id)));
      for (const id of [...cloudTrackUrlById.keys()]) {
        if (!existingIds.has(id)) cloudTrackUrlById.delete(id);
      }
      const attachedUrls = new Set(cloudTrackUrlById.values());
      for (const track of trackList) {
        if (!current()) return false;
        if (attachedUrls.has(track.url)) continue;
        try {
          const addedTrack = await owningPlayer.addTextTrackAsync(
            new URL(track.url, window.location.origin).href,
            track.language,
            'subtitles',
            'text/vtt',
            undefined,
            track.label,
          );
          if (addedTrack?.id != null) cloudTrackUrlById.set(String(addedTrack.id), track.url);
          else {
            const unmapped = owningPlayer.getTextTracks().find(item => item.id != null && !cloudTrackUrlById.has(String(item.id)));
            if (unmapped) cloudTrackUrlById.set(String(unmapped.id), track.url);
          }
          added = true;
        } catch { /* Missing or unsupported text leaves video playing. */ }
      }
    } finally {
      captionLoading = prevLoading;
    }
    return added;
  }
  async function attachPendingCloudSubtitles(target, manifestPromise) {
    const owningPlayer = player;
    const current = () => session === target && player === owningPlayer && ready && !failed && !leaving;
    try {
      const trackList = await manifestPromise;
      if (!current()) return;
      cloudSubtitleTracks = Array.isArray(trackList) ? trackList : [];
      const added = await attachCloudSubtitleTracks(owningPlayer, current, cloudSubtitleTracks);
      if (!current()) return;
      subtitlePending = false;
      if (added) {
        await prepareTracks();
        return;
      }
      refreshBarControls();
    } catch { /* Subtitle discovery is independent of playback. */ }
    finally {
      if (current()) { subtitlePending = false; refreshBarControls(); }
    }
  }
  function renderSubtitleOptions(selector, nativeTracks) {
    selector.replaceChildren(new Option('Off', 'off'));
    for (const [kind, label] of [['native', 'Browser subtitles'], ['ass', 'Styled ASS'], ['bitmap', 'Image subtitles']]) {
      const options = subtitleChoices(nativeTracks, assTracks, bitmapTracks).filter(choice => choice.kind === kind);
      if (options.length) {
        const group = document.createElement('optgroup');
        group.label = label;
        for (const option of options) group.appendChild(new Option(option.label, option.value));
        selector.appendChild(group);
      }
    }
  }
  function prepareTracks() {
    assTracks = styledSubtitleTracks(session.subtitles || []);
    bitmapTracks = Array.isArray(session.bitmap_subtitles) ? session.bitmap_subtitles.slice(0, 4).filter(track =>
      Number.isInteger(track?.id) && track.id >= 0 && track.id <= 999 && typeof track.url === 'string'
      && /^\/plus\/cloud\/media\/[a-f0-9]{32}\/bitmap[0-9]{1,3}\.json$/.test(track.url)
      && track.url.endsWith(`/bitmap${track.id}.json`)).map(track => ({ ...track, label: track.name })) : [];
    const selector = find('ass-select');
    selector.disabled = true;
    const nativeTracks = player.getTextTracks();
    renderSubtitleOptions(selector, nativeTracks);
    find('subtitle-unavailable').hidden = !!(nativeTracks.length || assTracks.length || bitmapTracks.length);
    const policy = subtitlePolicy();
    const initial = subtitleOverride ?? initialSubtitleValue(nativeTracks, assTracks, session.text_id, session.resume_version_changed, policy, bitmapTracks);
    if ([...selector.options].some(option => option.value === initial)) selector.value = initial;
    activeCloudTrackUrl = initial.startsWith('native:') ? (cloudTrackUrlById.get(initial.slice('native:'.length)) ?? activeCloudTrackUrl) : null;
    refreshBarControls();
    if (initial.startsWith('bitmap:')) {
      selector.value = initial;
      if (initial === customTextId && bitmapRenderer) selector.disabled = false;
      else void changeCaption(initial);
      return;
    }
    if (initial === 'off' && !subtitleOverride && policy !== 'off' && !nativeTracks.length && !assTracks.length && (session.subtitle_url || (session.cloud_subtitles_url && subtitlePending))) {
      selector.disabled = false;
      return;
    }
    return changeCaption(initial);
  }
  async function dispose() {
    ready = false;
    trackSlot.hidden = true;
    transportLayoutObserver?.disconnect(); transportLayoutObserver = null;
    if (timeline) timeline.destroy(); timeline = null;
    seekTo = null;
    find('timeline').disabled = true; find('skip').hidden = true;
    refreshBarControls();
    window.clearInterval(periodic);
    video.pause();
    if (preparation) {
      const pending = preparation;
      preparation = null;
      try { await pending.cancel(leaving); } catch { /* Server expiry/disconnect still stops the pending operation. */ }
      if (session?.session_id === pending.pending.session_id) session = null;
    }
    await stopCaptions();
    if (failedStreamRelease) {
      await failedStreamRelease;
      failedStreamRelease = null;
    }
    if (queue) await queue.idle();
    if (session) {
      try { await post(sessionPath('/close'), {}, leaving); } catch { /* Expiring server sessions provide the fallback. */ }
    }
    session = null;
    assTracks = [];
    bitmapTracks = [];
    cloudSubtitleTracks = [];
    cloudTrackUrlById.clear();
    activeCloudTrackUrl = null;
    customTextId = null;
    subtitleOverride = null;
    subtitlePending = false;
    lastPlaybackRate = 1;
    video.disablePictureInPicture = true;
    if (overlay) await overlay.destroy();
    if (player) await player.destroy();
    overlay = null;
    player = null;
  }
  async function playReady() {
    if (!ready || leaving || failed) return;
    try {
      await video.play();
    } catch (error) {
      if (!ready || leaving || failed) return;
      if (error.name !== 'NotAllowedError') {
        showError(error);
        return;
      }
      setLoading();
      find('start-heading').textContent = 'Press Play to start';
      find('resume-option').hidden = true;
      start.disabled = false;
      startPanel.hidden = false;
      status.textContent = 'Press Play to continue.';
    }
  }
  async function begin() {
    if (starting || leaving) return;
    starting = true;
    const currentAttempt = ++attempt;
    let useRegularStream = false;
    let retryCloudDelivery = false;
    failed = false;
    container.removeAttribute('data-playback-failed');
    start.disabled = true;
    startPanel.hidden = true;
    find('cancel-preparation').hidden = true;
    const mediaLabel = config.episode_number ? 'episode' : 'movie';
    setLoading(regularStreamVersion ? 'Opening another stream…' : `Loading ${mediaLabel}…`, true);
    retry.hidden = true;
    find('error').hidden = true;
    status.textContent = `Preparing your ${mediaLabel}…`;
    container.setAttribute('aria-busy', 'true');
    try {
      if (!csrf) throw new Error('Missing session protection');
      if (!window.shaka?.ui?.Overlay) throw new Error('Player unavailable');
      shaka.polyfill.installAll();
      if (!shaka.Player.isBrowserSupported()) throw new Error('Browser unsupported');
      await dispose();
      if (leaving) return;
      status.textContent = 'Confirming your last saved position…';
      let priorExit;
      try { priorExit = await terminalCheckpoint.flush(post); }
      catch (error) { priorExitUnconfirmed = true; saved.textContent = 'Previous exit save was not confirmed.'; throw error; }
      priorExitUnconfirmed = priorExit.record ? false : priorExitUnconfirmed || priorExit.unconfirmed;
      if (priorExitUnconfirmed) saved.textContent = 'Previous exit save could not be verified.';
      if (currentAttempt !== attempt || leaving) return;
      status.textContent = `Opening your ${mediaLabel}…`;
      const startUrl = config.cloud_file ? '/plus/api/playback/cloud-sessions' : config.catalog_target ? '/plus/api/playback/catalog-sessions' : '/plus/api/playback/sessions';
      const payload = startPayload(config, browserCapabilities(window, video));
      if (!find('resume').checked) payload.resume = false;
      if (cloudProviderOnly) payload.prefer_on_demand = false;
      if (regularStreamVersion) {
        payload.prefer_on_demand = false;
        payload.media_version = regularStreamVersion;
      }
      const opened = await post(startUrl, payload, false, 40000);
      if (!opened || typeof opened.session_id !== 'string' || !opened.session_id) throw new Error('Invalid playback session');
      if (currentAttempt !== attempt || leaving) {
        void post(`/plus/api/playback/sessions/${encodeURIComponent(opened.session_id)}/close`, {}, true).catch(() => {});
        return;
      }
      session = opened;
      updateEpisodeDetails(session);
      if (!Number.isFinite(session.duration_seconds) || session.duration_seconds <= 0) throw new Error('Invalid playback timeline');
      if (safeLink(find('plex'), session.source?.plex_url)) find('fallback').hidden = true;
      if (session.preparation_required) {
        const pending = new SessionPreparation(post, session, () => {
          setLoading(`Preparing ${mediaLabel}…`, true);
          status.textContent = `Preparing this ${mediaLabel}. This can take up to 45 seconds.`;
          find('cancel-preparation').hidden = false;
          find('cancel-preparation').disabled = false;
        });
        preparation = pending;
        const prepared = await pending.resolve();
        if (currentAttempt !== attempt || leaving) return;
        preparation = null;
        session = prepared;
        updateEpisodeDetails(session);
        find('cancel-preparation').hidden = true;
        if (safeLink(find('plex'), session.source?.plex_url)) find('fallback').hidden = true;
      }
      if (currentAttempt !== attempt || leaving) return;
      nextCandidate = session.next_url ?? config.next_url;
      const media = new URL(session.media_url, window.location.origin);
      if (media.origin !== window.location.origin || !['http:', 'https:'].includes(media.protocol)) throw new Error('Invalid media source');
      mediaUri = media.href;
      player = new shaka.Player();
      if (typeof player.setVideoContainer === 'function') player.setVideoContainer(container);
      await player.attach(video);
      if (typeof player.configure === 'function') {
        player.configure({
          preferredTextLanguage: subtitlePolicy() === 'off' ? '' : 'en',
          manifest: {
            hls: {
              disableClosedCaptionsDetection: true,
              ignoreTextStreamFailures: true,
            },
          },
          streaming: {
            bufferingGoal: 30,
            rebufferingGoal: 0.5,
            bufferBehind: 25,
          },
        });
      }
      registerBarControls();
      overlay = new shaka.ui.Overlay(player, container, video);
      configureControls();
      // A manifest cannot make the browser contact an unrelated origin.
      player.getNetworkingEngine().registerRequestFilter((_type, request) => {
        if (request.uris.some(uri => new URL(uri, media).origin !== window.location.origin)) throw new Error('External playback request blocked');
      });
      player.addEventListener('error', () => {
        if (starting && session?.source?.delivery === 'fragmented') return;
        const staleReturn = returnedFromStaleBackgroundAt > 0 && (Date.now() - returnedFromStaleBackgroundAt < 15_000);
        if (!leaving && staleReturn && overviewReturnUrl()) {
          returnToOverviewSilently();
          return;
        }
        if (!leaving && (!session?.seek_url || activeSeekSession !== session)) showError(new Error('Unsupported stream'));
      });
      const position = find('resume').checked && !session.resume_version_changed ? Math.max(0, Number(session.position_seconds) || 0) : 0;
      find('version-note').hidden = !session.resume_version_changed;
      const subtitlePreparation = watchStreamSubtitles(session);
      const cloudManifestPromise = fetchCloudSubtitleManifest(session);
      video.preload = 'auto';
      await player.load(media.href, position, session.media_type || undefined);
      if (failed || leaving) return;
      const unavailable = () => Object.assign(new Error('Saved position unavailable'), { code: 'saved_position_unavailable' });
      if (session.seek_url && position > 0 && !seekLanded(video, position)) {
        setLoading('Finding your saved position…', true);
        status.textContent = 'Preparing your saved position…';
        if (Math.abs(video.currentTime - position) > 1) video.currentTime = position;
        if (!(await waitForSeek(video, position, 10000))) throw unavailable();
      }
      if (session.streaming && position > 0 && !seekLanded(video, position)) {
        if (video.seeking) await waitForSeek(video, position, 2500);
        if (currentAttempt !== attempt || failed || leaving) return;
        if (!seekLanded(video, position)) {
          setLoading('Finding your saved position…', true);
          status.textContent = 'Preparing your saved position…';
          const range = player.seekRange();
          const vodInRange = typeof player.isLive === 'function' && !player.isLive()
            && Number.isFinite(range?.end) && position >= range.start - 1 && position <= range.end + 1;
          if (vodInRange) {
            video.currentTime = position;
            if (!(await waitForSeek(video, position, 8000))) throw unavailable();
          } else {
            const deadline = Date.now() + 45000;
            for (;;) {
              if (currentAttempt !== attempt || failed || leaving) return;
              const liveRange = player.seekRange();
              if (position >= liveRange.start - 1 && position <= liveRange.end + 1) break;
              if (Date.now() >= deadline) throw unavailable();
              await new Promise(resolve => window.setTimeout(resolve, 250));
            }
            if (!seekLanded(video, position)) {
              await player.load(media.href, position, session.media_type || undefined);
              if (currentAttempt !== attempt || failed || leaving) return;
              if (!(await waitForSeek(video, position))) throw unavailable();
            }
          }
        }
      }
      if (currentAttempt !== attempt || failed || leaving) return;
      const audio = audioPreference(player, session);
      if (audio?.native) player.selectAudioTrack(audio.native);
      else if (audio?.variant) player.selectVariantTrack(audio.variant, true);
      queue = new EventQueue(
        (payload, keepalive) => post(sessionPath('/events'), payload, keepalive),
        error => showError(error, true),
        (_result, state) => { if (!failed && state.latest) saved.textContent = priorExitUnconfirmed ? 'Current position saved. Previous exit unverified.' : 'Progress saved.'; },
        275,
      );
      ready = true;
      const cloudSubtitlesReady = session.cloud_subtitles_url ? attachPendingCloudSubtitles(session, cloudManifestPromise) : Promise.resolve();
      const initialCaptions = prepareTracks();
      find('timeline').disabled = false;
      const currentSession = session;
      let pendingSeek = null;
      let seekTimer = null;
      let seeking = false;
      const seekCurrent = () => session === currentSession && ready && !failed && !leaving;
      async function restoreTracksAfterReload(owningPlayer, reloadSession) {
        if (!seekCurrent() || player !== owningPlayer || session !== reloadSession) return;
        const restoredAudio = audioPreference(owningPlayer, reloadSession);
        if (restoredAudio?.native) owningPlayer.selectAudioTrack(restoredAudio.native);
        else if (restoredAudio?.variant) owningPlayer.selectVariantTrack(restoredAudio.variant, true);
        if (cloudSubtitleTracks.length) {
          await attachCloudSubtitleTracks(owningPlayer, seekCurrent, cloudSubtitleTracks);
          if (!seekCurrent()) return;
          if (activeCloudTrackUrl && subtitleOverride !== 'off') {
            for (const [mappedId, url] of cloudTrackUrlById.entries()) {
              if (url === activeCloudTrackUrl) {
                subtitleOverride = `native:${mappedId}`;
                break;
              }
            }
          }
        }
        await prepareTracks();
      }
      function scheduleSeek(delay) {
        window.clearTimeout(seekTimer);
        seekTimer = window.setTimeout(() => void applySeek(), delay);
      }
      async function applySeek() {
        if (!seekCurrent() || seeking || !pendingSeek) return;
        seeking = true;
        let resume = false;
        let settled = false;
        try {
          await queue.idle();
          while (seekCurrent() && pendingSeek) {
            const request = pendingSeek;
            const seekEnd = player.seekRange().end;
            if (currentSession.streaming && Number.isFinite(seekEnd) && request.time > seekEnd + 1) {
              if (Date.now() < request.deadline) {
                status.textContent = 'Preparing ' + playbackTime(request.time) + '…';
                return;
              }
              pendingSeek = null;
              status.textContent = 'That part of the video is still preparing. Try seeking again.';
              return;
            }
            if (activeSeekSession !== currentSession) {
              resume = !video.paused;
              seekOrigin = playbackSnapshot('pause');
              capture('pause', false, false);
              activeSeekSession = currentSession;
              video.pause();
            }
            const buffered = Array.from({length: video.buffered.length}, (_, i) => i).some(
              i => video.buffered.start(i) <= request.time && request.time < video.buffered.end(i)
            );
            let reloaded = false;
            if (currentSession.seek_url && !buffered) {
              await player.unload();
              if (!seekCurrent()) return;
              if (pendingSeek !== request) continue;
              await post(sessionPath('/compatible-seek'), {position_seconds: request.time}, false, 35000);
              if (!seekCurrent()) return;
              if (pendingSeek !== request) continue;
              await player.load(mediaUri, request.time, currentSession.media_type);
              reloaded = true;
            } else if (!shouldReloadOnSeek(currentSession, player, buffered, request.time)) {
              video.currentTime = request.time;
            } else {
              await player.load(mediaUri, request.time, currentSession.media_type || undefined);
              reloaded = true;
            }
            if (reloaded) await restoreTracksAfterReload(player, currentSession);
            if (!seekCurrent()) return;
            settled = await waitForSeek(video, request.time);
            if (!seekCurrent()) return;
            if (pendingSeek !== request) continue;
            pendingSeek = null;
            if (!settled) {
              status.textContent = 'Could not reach that position. Try seeking again.';
              return;
            }
            status.textContent = resume ? 'Playing' : 'Paused';
          }
        } catch (error) {
          if (seekCurrent()) showError(error);
        } finally {
          seeking = false;
          if (activeSeekSession === currentSession) {
            activeSeekSession = null;
            seekOrigin = null;
            if (seekCurrent()) {
              if (settled) capture('seek', false, false);
              if (resume) video.play().catch(() => {});
            }
          }
          if (seekCurrent()) {
            timeline.render();
            if (pendingSeek) scheduleSeek(250);
            else setLoading();
          }
        }
      }
      seekTo = time => {
        if (!seekCurrent()) return;
        pendingSeek = {time, deadline: Date.now() + 45000};
        bitmapRenderer?.prefetch?.(time);
        status.textContent = 'Seeking to ' + playbackTime(time) + '…';
        setLoading(status.textContent);
        timeline.render();
        if (!seeking) scheduleSeek(180);
      };
      timeline = new SmoothTimeline(video, find('timeline'), {
        request: callback => window.requestAnimationFrame(callback), cancel: id => window.cancelAnimationFrame(id),
        document, reducedMotion: () => window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      }, (_position, duration) => {
        const clock = find('clock');
        const label = playbackTime(video.currentTime) + ' / ' + playbackTime(duration);
        if (clock.textContent !== label) clock.textContent = label;
        const marker = ready && !failed && !pendingSeek && !video.seeking ? activeSkipSegment(validatedSkipSegments(session), video.currentTime) : null;
        find('skip').hidden = !marker;
        if (marker) find('skip').textContent = marker.kind === 'intro' ? 'Skip Intro' : 'Skip Credits';
      }, {
        // An event playlist grows as segments publish. The exact session duration
        // defines the control scale while the video element reports buffer state.
        duration: () => session.duration_seconds,
        requested: () => pendingSeek?.time,
        seek: seekTo,
      });
      find('ass-select').disabled = false;
      refreshBarControls();
      player.addEventListener('variantchanged', () => capture('progress'));
      player.addEventListener('textchanged', () => {
        if (captionLoading) return;
        const active = player.getTextTracks().find(track => track.active);
        if (typeof customTextId === 'string' && (customTextId.startsWith('ass:') || customTextId.startsWith('bitmap:'))) {
          if (active) player.selectTextTrack(null);
          return;
        }
        customTextId = active ? null : 'off';
        find('ass-select').value = active ? 'native:' + active.id : 'off';
        activeCloudTrackUrl = active ? (cloudTrackUrlById.get(String(active.id)) ?? activeCloudTrackUrl) : null;
        refreshBarControls();
        capture('progress');
      });
      restart.disabled = false;
      find('start-panel').hidden = true;
      const policy = subtitlePolicy();
      if ((subtitlePending || (captionLoading && (assTracks.length || player.getTextTracks().length))) &&
          (policy === 'always' || (policy === 'auto' && session.text_id !== 'off'))) {
        // Keep subtitle preparation running in the background so playback starts immediately.
        status.textContent = 'Preparing subtitles…';
      }
      status.textContent = session.source?.mode === 'direct' ? 'Ready to play · Direct stream' : 'Ready to play';
      capture('seek');
      periodic = window.setInterval(() => { if (!video.paused && !video.ended) capture('progress'); }, 5000);
      await playReady();
    } catch (error) {
      if (currentAttempt === attempt && !leaving) {
        const version = session?.source?.media_version;
        useRegularStream = error.code === 'saved_position_unavailable' && !!session?.seek_url
          && !config.catalog_target && !regularStreamVersion && /^[a-f0-9]{64}$/.test(version || '');
        retryCloudDelivery = !cloudProviderOnly && !ready && session?.source?.delivery === 'fragmented';
        if (useRegularStream) regularStreamVersion = version;
        else if (retryCloudDelivery) cloudProviderOnly = true;
        else showError(error);
      }
    }
    finally {
      if (currentAttempt === attempt) {
        starting = false;
        find('cancel-preparation').hidden = true;
        container.removeAttribute('aria-busy');
      }
    }
    if (useRegularStream || retryCloudDelivery) await begin();
  }
  find('cancel-preparation').addEventListener('click', async () => {
    if (!preparation) return;
    const pending = preparation;
    const cancellation = ++attempt;
    find('cancel-preparation').disabled = true;
    status.textContent = 'Cancelling preparation…';
    try {
      await pending.cancel();
      if (cancellation !== attempt || leaving) return;
      preparation = null;
      if (session?.session_id === pending.pending.session_id) session = null;
      starting = false;
      start.disabled = false;
      find('resume-option').hidden = false;
      find('cancel-preparation').hidden = true;
      setLoading();
      startPanel.hidden = false;
      container.removeAttribute('aria-busy');
      find('start-heading').textContent = 'Preparation cancelled';
      status.textContent = 'Preparation cancelled. Playback has not started.';
      start.focus();
    } catch (error) {
      if (cancellation === attempt && !leaving) {
        starting = false;
        find('cancel-preparation').hidden = true;
        container.removeAttribute('aria-busy');
        showError(error);
        reload.hidden = false;
      }
    }
  });
  start.addEventListener('click', () => { if (ready) void playReady(); else void begin(); });
  retry.addEventListener('click', () => { if (!triedAgain) { triedAgain = true; void begin(); } });
  find('play-from-start').addEventListener('click', () => { find('resume').checked = false; void begin(); });
  reload.addEventListener('click', () => window.location.reload());
  subtitleDefault.addEventListener('change', () => {
    try { window.localStorage.setItem(subtitleDefaultKey, subtitleDefault.value); } catch { /* Apply for this player regardless. */ }
    subtitleOverride = null;
    if (ready && !failed && !leaving) prepareTracks();
  });
  find('ass-select').addEventListener('change', event => {
    if (!ready || failed || leaving) return;
    const fromBar = !!event.target.closest('.omakase-subtitles-menu');
    void chooseSubtitle(event.target.value).then(() => {
      if (fromBar && (document.activeElement === document.body || document.activeElement === event.target || !document.activeElement?.isConnected)) container.querySelector('.omakase-subtitles-button')?.focus();
    }).catch(() => {});
  });
  find('next').addEventListener('click', event => { if (find('next').getAttribute('aria-disabled') === 'true' || !find('next').hasAttribute('href')) event.preventDefault(); event.stopPropagation(); });
  find('next').addEventListener('keydown', event => { if (['Enter', ' '].includes(event.key)) event.stopPropagation(); });
  restart.addEventListener('click', () => { seekTo?.(0); });
  find('skip').addEventListener('click', event => {
    event.stopPropagation();
    const marker = ready && !failed && !video.seeking ? activeSkipSegment(validatedSkipSegments(session), video.currentTime) : null;
    if (marker) { seekTo?.(marker.end_seconds); find('skip').hidden = true; }
  });
  video.addEventListener('playing', () => {
    if (!enforcePlayback(video, playbackState())) return;
    const moveFocus = document.activeElement === start;
    startPanel.hidden = true;
    if (moveFocus && keyboardFocus) container.querySelector('.shaka-play-button')?.focus();
    wakePlayerChrome();
    if (activeSeekSession !== session) { setLoading(); status.textContent = 'Playing'; capture('play'); }
  });
  video.addEventListener('play', () => { enforcePlayback(video, playbackState()); });
  function unsupportedCaptionMode() {
    if (typeof customTextId === 'string' && customTextId.startsWith('ass:')) captionUnavailable();
  }
  video.addEventListener('webkitbeginfullscreen', unsupportedCaptionMode);
  video.addEventListener('enterpictureinpicture', () => {
    if (document.pictureInPictureElement) void document.exitPictureInPicture().catch(() => {});
  });
  video.addEventListener('pause', () => { if (ready && activeSeekSession !== session && !leaving && !video.ended) { setLoading(); status.textContent = 'Paused'; capture('pause'); } });
  video.addEventListener('waiting', () => { if (ready && activeSeekSession !== session && loading.hidden) { setLoading('Buffering…'); status.textContent = 'Buffering…'; capture('pause'); } });
  video.addEventListener('seeking', () => capture('seek'));
  video.addEventListener('seeked', () => capture(video.paused ? 'seek' : 'play'));
  video.addEventListener('ratechange', () => {
    const rate = Number(video.playbackRate);
    if (!Number.isFinite(rate) || rate < 0.25 || rate > 2) return;
    lastPlaybackRate = rate;
    capture('progress', false, false);
    // Preset buttons and shortcuts also update the slider without native input.
    container.querySelectorAll('.shaka-playback-rate-slider').forEach(range => range.setAttribute('aria-valuetext', `${rate} times normal speed`));
  });
  video.addEventListener('ended', () => { if (ready) { status.textContent = 'Playback finished. Saving your position…'; capture('ended'); } });
  // Navigation to another episode still requires a viewer action.
  function overviewReturnUrl() {
    const raw = document.querySelector('.web-player-quiet-back')?.getAttribute('href');
    if (!raw) return null;
    try {
      const target = new URL(raw, window.location.origin);
      if (target.origin !== window.location.origin || !['http:', 'https:'].includes(target.protocol)) return null;
      return target.href;
    } catch {
      return null;
    }
  }
  function sealPausedExit() {
    if (!(ready && queue && session)) return;
    const snapshot = activeSeekSession === session ? seekOrigin : playbackSnapshot('pause');
    if (!snapshot) return;
    const final_event = queue.seal(exitSnapshot(snapshot, queue, video.seeking || activeSeekSession === session, video.ended));
    const closePath = sessionPath('/close');
    const checkpoint = terminalCheckpoint.write(session.session_id, final_event);
    ready = false;
    session = null;
    saved.textContent = 'Saving progress…';
    void post(closePath, { final_event }, true, 10000, null, 204)
      .then(() => terminalCheckpoint.clear(checkpoint))
      .catch(error => {
        if ([404, 409, 410].includes(error?.status)) terminalCheckpoint.clear(checkpoint);
      });
  }
  function returnToOverviewSilently() {
    if (leaving) return;
    const target = overviewReturnUrl();
    if (!target) {
      failed = false;
      find('error').hidden = true;
      startPanel.hidden = false;
      find('resume').checked = true;
      return;
    }
    leaving = true;
    sealPausedExit();
    void dispose();
    window.location.replace(target);
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (ready && session) {
        if (hiddenAt === null) hiddenAt = Date.now();
        if (!video.paused && !video.ended) capture('progress', true);
      }
      return;
    }
    const awayMs = hiddenAt !== null ? Date.now() - hiddenAt : 0;
    hiddenAt = null;
    if (ready && session && awayMs >= STALE_BACKGROUND_MS) {
      returnedFromStaleBackgroundAt = Date.now();
      if (video.paused || video.readyState < 2) {
        // Reopen transparently at the saved position instead of abruptly leaving the player.
        void begin();
        return;
      }
    }
    if (ready && session && !video.paused && !video.ended) capture('progress');
  });
  window.addEventListener('pagehide', () => {
    if (leaving) return;
    leaving = true;
    sealPausedExit();
    void dispose();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) window.location.reload(); });
  start.disabled = false;
  if (config.start_immediately === true) {
    const startWhenVisible = () => {
      if (document.hidden || document.prerendering) return;
      document.removeEventListener('visibilitychange', startWhenVisible);
      document.removeEventListener('prerenderingchange', startWhenVisible);
      void begin();
    };
    document.addEventListener('visibilitychange', startWhenVisible);
    document.addEventListener('prerenderingchange', startWhenVisible);
    startWhenVisible();
  }
})();

// The desktop stage is sized to the picture, so it needs to know how much room the page
// leaves above it. Measured from the player section itself, which sits under the shell
// header, so the transport and the subtitles stay inside the picture without scrolling.
(function fitPlayerStage() {
  'use strict';
  if (typeof document === 'undefined' || typeof window === 'undefined') return;
  const apply = () => {
    const stage = document.querySelector('[data-player-container]');
    if (!stage || document.fullscreenElement) return;
    const section = stage.closest('.web-player') || stage;
    const top = Math.max(0, Math.round(section.getBoundingClientRect().top + window.scrollY));
    stage.style.setProperty('--player-top', top + 'px');
  };
  apply();
  let stageFrame = 0;
  const scheduleApply = () => {
    if (!stageFrame) stageFrame = requestAnimationFrame(() => { stageFrame = 0; apply(); });
  };
  window.addEventListener('resize', scheduleApply, { passive: true });
  window.addEventListener('orientationchange', scheduleApply, { passive: true });
})();
