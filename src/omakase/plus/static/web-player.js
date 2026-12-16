/* Omakase playback uses the supplied Shaka UI. All state writes are serialized. */
(() => {
  'use strict';
  class EventQueue {
    constructor(send, onError, onSaved = () => {}, minimumGapMs = 0) {
      this.send = send;
      this.onError = onError;
      this.onSaved = onSaved;
      this.pending = [];
      this.running = false;
      this.stopped = false;
      this.seq = 0;
      this.waiters = [];
      this.minimumGapMs = minimumGapMs;
      this.lastAcknowledged = 0;
      this.departing = false;
      this.latestIntent = 0;
      this.waiting = null;
      this.acknowledgedIntent = 0;
      this.lastSeekIntent = 0;
      this.sealedPayload = null;
    }
    push(event, keepalive = false, sampleBeforeSend = null) {
      if (this.stopped) return;
      const intent = ++this.latestIntent;
      if (event.event === 'seek') this.lastSeekIntent = intent;
      const pausedSeek = item => item?.event.event === 'seek' && item.event.playing === false;
      if (event.event === 'seek' && event.playing === false) {
        // Unsent paused seeks carry no played interval. Keep the newest target
        // while retaining every play/pause boundary and all dispatched payloads.
        if (pausedSeek(this.waiting) && this.pending.every(pausedSeek)) {
          Object.assign(this.waiting, { event: { ...event }, keepalive, sampleBeforeSend, intent });
          this.pending = [];
          return;
        }
        const last = this.pending[this.pending.length - 1];
        if (pausedSeek(last)) {
          Object.assign(last, { event: { ...event }, keepalive, sampleBeforeSend, intent });
          return;
        }
      }
      const last = this.pending[this.pending.length - 1];
      if (event.event === 'progress' && last?.event.event === 'progress') {
        last.event = event;
        last.sampleBeforeSend = sampleBeforeSend;
        last.intent = intent;
        return;
      }
      // Never silently discard a seek or terminal state under a stalled network.
      if (this.pending.length >= 12) {
        this.stopped = true;
        this.pending = [];
        this.onError(new Error('Progress could not keep up. Reload the player before continuing.'));
        return;
      }
      this.pending.push({ event: { ...event }, keepalive, sampleBeforeSend, intent });
      void this.drain();
    }
    async drain() {
      if (this.running) return;
      this.running = true;
      while (this.pending.length && !this.stopped) {
        const item = this.pending.shift();
        this.waiting = item;
        try {
          const wait = this.minimumGapMs - (Date.now() - this.lastAcknowledged);
          if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait));
          if (this.stopped) break;
          this.waiting = null;
          // The server anchors elapsed time at receipt. Sample an uninterrupted
          // live clock after pacing, never while waiting in the queue. Freeze
          // this exact payload before the first attempt and its one retry.
          const payload = { ...(item.sampleBeforeSend?.() || item.event), seq: ++this.seq };
          let result;
          try { result = await this.send(payload, item.keepalive || this.departing); }
          catch (error) {
            const retryable = ['event_rate_limited', 'publication_read_conflict'].includes(error.code);
            if ((error.status && !retryable) || item.keepalive || this.departing) throw error;
            if (retryable) await new Promise(resolve => setTimeout(resolve, 1000));
            // One bounded transport retry, with the exact same idempotency sequence.
            result = await this.send(payload, item.keepalive);
          }
          this.lastAcknowledged = Date.now();
          this.acknowledgedIntent = item.intent;
          if (!this.stopped) this.onSaved(result, { latest: item.intent === this.latestIntent, intent: item.intent });
        } catch (error) {
          const alreadyStopped = this.stopped;
          this.stopped = true;
          this.pending = [];
          if (!alreadyStopped) this.onError(error);
        }
      }
      this.running = false;
      this.waiting = null;
      this.waiters.splice(0).forEach(resolve => resolve());
    }
    idle() { return this.running ? new Promise(resolve => this.waiters.push(resolve)) : Promise.resolve(); }
    seal(finalEvent) {
      if (this.sealedPayload) return this.sealedPayload;
      if (!['seek', 'pause', 'ended'].includes(finalEvent.event) || finalEvent.playing !== false || this.seq >= 1000000) throw new Error('Invalid terminal playback event');
      this.stopped = true;
      this.departing = true;
      this.pending = [];
      this.waiting = null;
      this.sealedPayload = Object.freeze({ ...finalEvent, seq: ++this.seq });
      return this.sealedPayload;
    }
    hasPendingSeek() { return this.lastSeekIntent > this.acknowledgedIntent; }
  }
  function selectedTracks(player) {
    const selectedAudio = player?.getAudioTracks().find(track => track.active);
    // Shaka 5 reports Off through no active text track. Its removed
    // isTextTrackVisible API must not be called during the first progress save.
    const textTracks = player?.getTextTracks() || [];
    const selectedText = textTracks.find(track => track.active);
    const variant = player?.getVariantTracks?.().find(track => track.active);
    const audioId = selectedAudio?.id ?? variant?.audioId;
    return { audio_id: audioId != null ? String(audioId) : null, text_id: selectedText ? String(selectedText.id) : textTracks.length ? 'off' : null };
  }
  function browserCapabilities(scope, video) {
    const engines = [scope.MediaSource, scope.ManagedMediaSource].filter(engine => typeof engine?.isTypeSupported === 'function');
    const types = {
      h264: ['video/mp4; codecs="avc1.640028"', 'video/mp4; codecs="avc1.42E01E"'],
      hevc: ['video/mp4; codecs="hvc1.1.6.L120.B0"', 'video/mp4; codecs="hvc1.2.4.L153.B0"'],
      av1: ['video/mp4; codecs="av01.0.08M.08"'], aac: ['audio/mp4; codecs="mp4a.40.2"'],
      opus: ['audio/mp4; codecs="opus"'], ac3: ['audio/mp4; codecs="ac-3"'], eac3: ['audio/mp4; codecs="ec-3"'],
    };
    const codecs = Object.keys(types).filter(codec => engines.some(engine => types[codec].some(type => {
      try { return engine.isTypeSupported(type) === true; } catch { return false; }
    })));
    const ass_supported = scope.crossOriginIsolated === true && typeof scope.SharedArrayBuffer === 'function'
      && typeof scope.OffscreenCanvas === 'function' && typeof scope.Worker === 'function'
      && typeof video.requestVideoFrameCallback === 'function';
    return { codecs, ass_supported };
  }
  function subtitlePreference(subtitles, savedId, versionChanged = false) {
    if (!versionChanged && savedId === 'off') return 'off';
    if (!versionChanged && subtitles.some(track => `ass:${track.plex_stream_id}` === savedId)) return savedId;
    const preferred = subtitles.find(track => track.selected) || subtitles.find(track => track.forced)
      || subtitles.find(track => track.default) || subtitles.find(track => /^(en|eng)(-|$)/i.test(track.language || '')) || subtitles[0];
    return preferred ? `ass:${preferred.plex_stream_id}` : 'off';
  }
  function nextEpisodeUrl(value, config, origin) {
    if (typeof value !== 'string' || !Number.isSafeInteger(config.episode_number) || config.episode_number <= 0) return null;
    const tv = config.catalog_target;
    if (tv?.domain === 'tv') {
      const path = `/plus/watch/title/tv/${tv.tmdb_id}/${tv.season_number}/${config.episode_number + 1}?play=1`;
      return value === path ? new URL(path, origin).href : null;
    }
    if (!Number.isSafeInteger(config.monitor_id) || config.monitor_id <= 0 || typeof config.library_id !== 'string') return null;
    const path = `/plus/watch/${config.monitor_id}/${config.episode_number + 1}`;
    if (value.split('?')[0] !== path || value.includes('#')) return null;
    try {
      const url = new URL(value, origin);
      const keys = [...url.searchParams.keys()];
      const explicit = keys.length === 2 && url.searchParams.get('play') === '1';
      return url.origin === origin && (keys.length === 1 || explicit)
        && url.searchParams.get('library_id') === config.library_id ? url.href : null;
    } catch { return null; }
  }
  function trackLanguage(value) {
    const raw = typeof value === 'string' ? value.trim().replaceAll('_', '-') : '';
    if (!raw || /^(und|zxx|unknown|undetermined)$/i.test(raw)) return 'Unknown language';
    try { return new Intl.DisplayNames(['en'], { type: 'language', fallback: 'none' }).of(Intl.getCanonicalLocales(raw)[0]) || 'Unknown language'; }
    catch { return 'Unknown language'; }
  }
  function episodePresentation(number, name, summary) {
    const clean = value => typeof value === 'string' ? value.trim() : '';
    return { heading: `Episode ${number}${clean(name) ? ' · ' + clean(name) : ''}`, summary: clean(summary) };
  }
  function normalizeUnknownTrackLanguage(localization) {
    if (localization.resolve('UNDETERMINED_LANGUAGE') === 'Unknown language') return;
    for (const locale of new Set(['en', ...localization.getCurrentLocales()])) localization.insert(locale, new Map([['UNDETERMINED_LANGUAGE', 'Unknown language']]));
  }
  function subtitleChoices(nativeTracks, styledTracks, bitmapTracks = []) {
    const language = track => trackLanguage(track.language);
    const description = track => {
      const label = typeof track.label === 'string' ? track.label.trim() : '';
      return !label || [track.language, language(track), 'und', 'Undetermined', 'Unknown language'].some(value => typeof value === 'string' && value.toLowerCase() === label.toLowerCase()) ? '' : label;
    };
    const flags = track => [...(track.forced ? ['Forced'] : []), ...(track.default ? ['Default'] : [])];
    const choices = [
      ...nativeTracks.filter(track => track.id != null).map(track => ({ value: `native:${track.id}`, kind: 'native',
        label: [language(track), description(track), ...flags(track)].filter(Boolean).join(' · ') })),
      ...styledTracks.map(track => ({ value: `ass:${track.plex_stream_id}`, kind: 'ass',
        label: [language(track), description(track), 'Styled', ...flags(track)].filter(Boolean).join(' · ') })),
      ...bitmapTracks.map(track => ({ value: `bitmap:${track.id}`, kind: 'bitmap',
        label: [language(track), description(track)].filter(Boolean).join(' · ') }))];
    const counts = new Map(), indexes = new Map();
    for (const choice of choices) counts.set(choice.label, (counts.get(choice.label) || 0) + 1);
    return [{ value: 'off', label: 'Off', kind: 'off' }, ...choices.map(choice => {
      const index = (indexes.get(choice.label) || 0) + 1; indexes.set(choice.label, index);
      return counts.get(choice.label) > 1 ? { ...choice, label: `${choice.label} · Track ${index}` } : choice;
    })];
  }
  function initialSubtitleValue(nativeTracks, styledTracks, savedId, versionChanged = false, policy = 'auto', bitmapTracks = []) {
    const choices = subtitleChoices(nativeTracks, styledTracks, bitmapTracks);
    if (policy === 'off' || (policy !== 'always' && !versionChanged && savedId === 'off')) return 'off';
    if (!versionChanged && savedId != null && savedId !== 'off') {
      if (choices.some(choice => choice.value === savedId)) return savedId;
      if (choices.some(choice => choice.value === `native:${savedId}`)) return `native:${savedId}`;
    }
    if (policy === 'always') {
      const tracks = [
        ...styledTracks.map(track => ({ ...track, value: `ass:${track.plex_stream_id}` })),
        ...nativeTracks.filter(track => track.id != null).map(track => ({ ...track, value: `native:${track.id}` })),
      ];
      const full = tracks.filter(track => !track.forced);
      const preferred = full.length ? full : tracks;
      const bitmap = bitmapTracks.find(track => /^(en|eng)(-|$)/i.test(track.language || '')) || bitmapTracks[0];
      return (preferred.find(track => /^(en|eng)(-|$)/i.test(track.language || ''))
        || preferred.find(track => track.active || track.selected || track.default) || preferred[0])?.value ?? (bitmap ? `bitmap:${bitmap.id}` : 'off');
    }
    const styled = styledTracks.find(track => track.selected);
    if (styled) return `ass:${styled.plex_stream_id}`;
    const active = nativeTracks.find(track => track.active && track.id != null);
    if (active) return `native:${active.id}`;
    return styledTracks.length ? subtitlePreference(styledTracks, null, true) : 'off';
  }
  async function switchSubtitleRenderer(value, options) {
    if (value.startsWith('ass:')) {
      const track = options.styledTracks.find(track => `ass:${track.plex_stream_id}` === value);
      if (!track) throw new Error('Subtitle track unavailable');
      options.setCustom('off'); options.selectNative(null);
      if (!await options.loadStyled(track) || !options.current()) return false;
      options.setCustom(value);
    } else {
      await options.clearStyled();
      if (!options.current()) return false;
      const track = value.startsWith('native:') ? options.nativeTracks.find(track => track.id != null && `native:${track.id}` === value) : null;
      if (value !== 'off' && !track) throw new Error('Subtitle track unavailable');
      options.setCustom(value === 'off' ? 'off' : null); options.selectNative(track);
    }
    return true;
  }
  function subtitleMenuKey(event, close) {
    // Shaka tracks pressed keys at window level. Always let releases and focus
    // navigation reach it, including keys pressed before entering this select.
    if (event.type === 'keyup') return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    else if (event.target?.tagName === 'SELECT' && !['Tab', 'Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) event.stopPropagation();
  }
  function audioPreference(player, state) {
    const audio = player.getAudioTracks();
    const variants = player.getVariantTracks?.() || [];
    const savedId = !state.resume_version_changed ? state.audio_id : null;
    if (savedId != null) {
      const native = audio.filter(track => track.id != null && String(track.id) === String(savedId));
      if (native.length === 1) return { native: native[0] };
    }
    let candidates = savedId != null ? variants.filter(track => track.audioId != null && String(track.audioId) === String(savedId)) : [];
    if (!candidates.length) {
      const selected = (state.track_map || []).filter(track => track.kind === 'audio' && track.selected && track.representation_id != null);
      if (selected.length !== 1) return null;
      candidates = variants.filter(track => track.originalAudioId === String(selected[0].representation_id));
    }
    const current = variants.find(track => track.active);
    const sameVideo = candidates.filter(track => track.videoId === current?.videoId);
    if (sameVideo.length === 1) return { variant: sameVideo[0] };
    return candidates.length === 1 ? { variant: candidates[0] } : null;
  }
  function eventPosition(currentTime, serverDuration) {
    if (!Number.isFinite(currentTime) || !Number.isFinite(serverDuration) || serverDuration <= 0) return null;
    // Mux rounding can extend the native media clock; the server timeline owns resume.
    return Math.min(Math.max(0, currentTime), serverDuration);
  }
  function playbackRateConfiguration() {
    return { playbackRates: [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2], playbackRateSliderMin: 0.25, playbackRateSliderMax: 2, playbackRateSliderStep: 0.05 };
  }
  function eventPlaybackRate(rate, fallback = 1) {
    const value = Number(rate);
    if (Number.isFinite(value) && value >= 0.25 && value <= 2) return value;
    const fallbackValue = Number(fallback);
    return Number.isFinite(fallbackValue) && fallbackValue >= 0.25 && fallbackValue <= 2 ? fallbackValue : 1;
  }
  function styledSubtitleTracks(subtitles) {
    return subtitles.filter(track => ['ass', 'ssa'].includes(String(track.codec).toLowerCase()) && track.plex_stream_id != null);
  }
  class SessionPreparation {
    constructor(request, pending, onPending = () => {}) {
      this.request = request;
      this.pending = pending;
      this.onPending = onPending;
      this.controller = new AbortController();
      this.cancelled = false;
      this.closePromise = null;
    }
    async resolve() {
      const session = this.pending;
      if (!session.preparation_required) return session;
      const expected = `/plus/api/playback/sessions/${encodeURIComponent(session.session_id)}/prepare`;
      if (session.prepare_url !== expected) throw new Error('Invalid preparation endpoint');
      if (this.cancelled) throw new DOMException('Preparation cancelled', 'AbortError');
      this.onPending(session);
      // Preparation is one explicit operation. No automatic job retry.
      const prepared = await this.request(expected, {}, false, 55000, this.controller.signal);
      if (this.cancelled) throw new DOMException('Preparation cancelled', 'AbortError');
      if (prepared.session_id !== session.session_id || prepared.preparation_required) throw new Error('Invalid prepared session');
      return prepared;
    }
    cancel(keepalive = false) {
      this.cancelled = true;
      this.controller.abort();
      if (!this.closePromise) {
        const path = `/plus/api/playback/sessions/${encodeURIComponent(this.pending.session_id)}/close`;
        this.closePromise = this.request(path, {}, keepalive).catch(error => {
          // The prepare endpoint can already have closed its failed/disconnected
          // session before the explicit close reaches it.
          if (![404, 410].includes(error.status)) throw error;
        });
      }
      return this.closePromise;
    }
  }
  function startPayload(config, capabilities) {
    if (config.cloud_file) {
      return { file_key: config.cloud_file, ...capabilities, defer_prepare: true };
    }
    const identity = config.catalog_target ? { target: config.catalog_target }
      : { monitor_id: config.monitor_id, episode_number: config.episode_number, library_id: config.library_id };
    return { ...identity, ...capabilities, defer_prepare: true };
  }
  function exitSnapshot(snapshot, queue, seeking = false, ended = false) {
    return { ...snapshot, event: seeking || queue.hasPendingSeek() ? 'seek' : ended ? 'ended' : 'pause', playing: false };
  }
  class TerminalCheckpoint {
    constructor(storage, now = () => Date.now()) {
      this.storage = storage;
      this.now = now;
      this.key = 'omakase.pendingTerminal.v1';
    }
    valid(record) {
      const event = record?.final_event;
      return record && Object.keys(record).every(key => ['session_id', 'final_event', 'expires_at'].includes(key))
        && typeof record.session_id === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(record.session_id)
        && Number.isFinite(record.expires_at) && record.expires_at > this.now() && record.expires_at <= this.now() + 60000
        && event && Number.isInteger(event.seq) && event.seq > 0 && event.seq <= 1000000
        && Object.keys(event).every(key => ['seq', 'event', 'position_seconds', 'playing', 'playback_rate', 'audio_id', 'text_id'].includes(key))
        && ['seek', 'pause', 'ended'].includes(event.event) && event.playing === false
        && Number.isFinite(event.position_seconds) && event.position_seconds >= 0 && event.position_seconds <= 43200
        && Number.isFinite(event.playback_rate) && event.playback_rate >= .25 && event.playback_rate <= 2
        && [event.audio_id, event.text_id].every(id => id == null || typeof id === 'string' && id.length <= 128 && !/[\x00-\x1f]/.test(id));
    }
    read() {
      if (!this.storage) return { unconfirmed: true };
      try {
        const raw = this.storage.getItem(this.key);
        if (!raw) return { unconfirmed: false };
        const record = raw.length <= 4096 ? JSON.parse(raw) : null;
        if (this.valid(record)) return { record, unconfirmed: false };
        this.storage.removeItem(this.key);
      } catch { /* Unavailable or expired storage cannot establish a saved exit. */ }
      return { unconfirmed: true };
    }
    write(session_id, final_event) {
      const record = { session_id, final_event, expires_at: this.now() + 60000 };
      const raw = JSON.stringify(record);
      if (!this.storage || !this.valid(record) || new TextEncoder().encode(raw).length > 4096) return null;
      try { this.storage.setItem(this.key, raw); return record; } catch { return null; }
    }
    clear(record) {
      if (!record || !this.storage) return;
      try {
        const current = this.storage.getItem(this.key);
        if (current === JSON.stringify(record)) this.storage.removeItem(this.key);
      } catch { /* A confirmed receipt remains safe to replay until its short expiry. */ }
    }
    async flush(request) {
      const state = this.read();
      if (state.record) {
        const record = state.record;
        await request(`/plus/api/playback/sessions/${encodeURIComponent(record.session_id)}/close`, { final_event: record.final_event }, false, 10000, null, 204);
        this.clear(record);
      }
      return state;
    }
  }
  function enforcePlayback(video, state) {
    if (state.ready && !state.failed && !state.leaving) return true;
    video.pause();
    return false;
  }
  function guardedPlay(video, nativePlay, state) {
    return (...args) => enforcePlayback(video, state()) ? nativePlay(...args) : Promise.resolve();
  }
  const enhancedRanges = new WeakSet();
  function enhanceRangeControls(container) {
    container.querySelectorAll('input.shaka-range-element[type="range"]').forEach(range => {
      const speed = range.classList.contains('shaka-playback-rate-slider');
      if (speed || (!range.getAttribute('aria-label') && !range.getAttribute('aria-labelledby'))) {
        range.setAttribute('aria-label', speed ? 'Playback speed' : range.classList.contains('shaka-seek-bar') ? 'Playback position' : 'Volume');
      }
      if (enhancedRanges.has(range)) return;
      enhancedRanges.add(range);
      // Speed/volume use native range input events. Keep Shaka's seek-specific
      // keyboard lifecycle, which starts/commits its delayed seek interaction.
      // Its general Home/End shortcuts must not reach other focused ranges.
      const keepRangeNavigation = event => {
        if (!range.classList.contains('shaka-seek-bar') && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'].includes(event.key)) event.stopPropagation();
      };
      range.addEventListener('keydown', keepRangeNavigation);
      range.addEventListener('keyup', keepRangeNavigation);
      if (speed) {
        const describe = () => range.setAttribute('aria-valuetext', `${Number(range.value)} times normal speed`);
        range.addEventListener('input', describe);
        describe();
      }
    });
    const steps = container.querySelectorAll('.shaka-playback-rate-step-btn');
    steps.forEach(button => button.setAttribute('aria-label', button.textContent.trim() === '+' ? 'Increase playback speed' : 'Decrease playback speed'));
  }
  function playbackTime(seconds) {
    const elapsed = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
    const hours = Math.floor(elapsed / 3600);
    const minutes = Math.floor(elapsed / 60) % 60;
    const remainder = String(elapsed % 60).padStart(2, '0');
    return hours ? hours + ':' + String(minutes).padStart(2, '0') + ':' + remainder : minutes + ':' + remainder;
  }
  function playerControlsConfiguration() {
    return {
      ...playbackRateConfiguration(), addSeekBar: false, customContextMenu: false,
      contextMenuElements: [], enableKeyboardPlaybackControls: true,
      alwaysShowVolumeBar: true,
      shortcuts: { picture_in_picture: '' },
      mediaSession: { allowAutoPiP: false, supportedActions: ['play', 'pause', 'seekbackward', 'seekforward', 'seekto'] },
      documentPictureInPicture: { enabled: false },
      controlPanelElements: ['omakase_rewind', 'play_pause', 'omakase_forward', 'omakase_time', 'omakase_next', 'spacer', 'mute', 'volume', 'omakase_audio', 'omakase_subtitles', 'fullscreen', 'overflow_menu'],
      overflowMenuButtons: ['omakase_quality', 'playback_rate', 'omakase_stream_info'],
    };
  }
  function relativeSeekTarget(current, pending, delta, duration) {
    const position = Number.isFinite(pending) ? pending : current;
    if (![position, delta, duration].every(Number.isFinite) || duration <= 0) return null;
    return Math.max(0, Math.min(duration, position + delta));
  }
  function qualityChoices(tracks) {
    const choices = new Map();
    for (const track of tracks) {
      const key = `${track.videoId ?? ''}:${track.width ?? ''}:${track.height ?? ''}`;
      if (!choices.has(key)) choices.set(key, { key, width: track.width, height: track.height, active: false, tracks: [] });
      const item = choices.get(key); item.tracks.push(track); item.active ||= !!track.active;
    }
    return [...choices.values()].sort((a, b) => (b.height || 0) - (a.height || 0)).map(item => ({ ...item,
      label: `${choices.size === 1 ? 'Original · ' : ''}${Number.isFinite(item.width) && Number.isFinite(item.height) && item.width > 0 && item.height > 0 ? `${item.width} × ${item.height}` : 'resolution unavailable'}`,
    }));
  }
  function streamInfo(video, track, stats, session) {
    const number = value => Number.isFinite(value) && value > 0;
    const width = video.videoWidth || track?.width;
    const height = video.videoHeight || track?.height;
    const fps = track?.frameRate || session?.source?.frame_rate;
    const bandwidth = stats?.streamBandwidth || track?.bandwidth;
    const quality = video.getVideoPlaybackQuality?.();
    const transport = { 'application/dash+xml': 'DASH', 'application/vnd.apple.mpegurl': 'HLS' }[session?.media_type];
    return [
      ['Resolution', number(width) && number(height) ? `${width} × ${height}` : 'Unavailable'],
      ['Frame rate', number(fps) ? `${Number(fps.toFixed(2))} fps` : 'Unavailable'],
      ['Stream bitrate', number(bandwidth) ? `${(bandwidth / 1e6).toFixed(2)} Mbps` : 'Unavailable'],
      ['Format', transport || (session?.source?.mode === 'direct' ? 'Direct file' : 'Unavailable')],
      ['Dropped frames', Number.isFinite(quality?.droppedVideoFrames) ? String(quality.droppedVideoFrames) : 'Unavailable'],
    ];
  }
  function seekLanded(video, time) {
    return !video.seeking && Math.abs(video.currentTime - time) <= 1;
  }
  function waitForSeek(video, time, timeout = 2000) {
    if (seekLanded(video, time)) return Promise.resolve(true);
    return new Promise(resolve => {
      const events = ['seeked', 'loadeddata', 'canplay', 'timeupdate'];
      const finish = ok => {
        clearTimeout(timer);
        for (const event of events) video.removeEventListener(event, check);
        resolve(ok);
      };
      const check = () => { if (seekLanded(video, time)) finish(true); };
      const timer = setTimeout(() => finish(seekLanded(video, time)), timeout);
      for (const event of events) video.addEventListener(event, check);
    });
  }
  // This is a rendering clock only. Watch evidence continues through the existing
  // semantic video events and five-second sampler, never animation frames.
  class SmoothTimeline {
    constructor(video, range, clock, onRender = () => {}, options = {}) {
      this.video = video; this.range = range; this.clock = clock; this.onRender = onRender;
      this.frame = null; this.dragging = false; this.pendingValue = null; this.pointerId = null; this.listeners = [];
      this.requested = options.requested || (() => null);
      this.seekTo = typeof options.seek === 'function' ? options.seek : value => { this.video.currentTime = value; };
      this.duration = typeof options.duration === 'function' ? options.duration
        : () => Number.isFinite(this.video.duration) && this.video.duration > 0 ? this.video.duration : 0;
      this.listen = (node, name, fn) => { node.addEventListener(name, fn); this.listeners.push([node, name, fn]); };
      const update = () => { this.render(); this.schedule(); };
      for (const name of ['playing', 'pause', 'ended', 'timeupdate', 'durationchange', 'loadedmetadata', 'seeked', 'progress']) this.listen(video, name, update);
      this.listen(clock.document, 'visibilitychange', update);
      // This input is a sibling of Shaka's controls. Native range activation
      // must not reach the stage's play/pause or fullscreen click handlers.
      for (const name of ['click', 'dblclick']) this.listen(range, name, event => event.stopPropagation());
      const finishGesture = (event, commitSelection) => {
        if (!this.dragging || (this.pointerId !== null && event.pointerId !== undefined && event.pointerId !== this.pointerId)) return;
        const selected = this.pendingValue;
        this.pendingValue = null; this.pointerId = null; this.dragging = false;
        if (commitSelection && selected !== null) this.commit(selected);
        update();
      };
      this.listen(range, 'pointerdown', event => { if (this.dragging) return; this.pointerId = event.pointerId ?? null; this.pendingValue = null; this.dragging = true; this.schedule(); });
      this.listen(range, 'input', () => { this.pendingValue = Number(range.value); this.dragging = true; this.render(); });
      this.listen(range, 'change', () => { const selected = this.pendingValue ?? Number(range.value); this.pendingValue = null; this.pointerId = null; this.dragging = false; this.commit(selected); update(); });
      this.listen(range, 'pointerup', event => finishGesture(event, true));
      this.listen(clock.document, 'pointerup', event => finishGesture(event, true));
      this.listen(range, 'lostpointercapture', event => finishGesture(event, true));
      this.listen(range, 'pointercancel', event => finishGesture(event, false));
      this.listen(clock.document, 'pointercancel', event => finishGesture(event, false));
      this.listen(range, 'blur', event => finishGesture(event, false));
      this.listen(range, 'keydown', event => {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === ' ') { event.stopPropagation(); return; }
        const offsets = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -30, PageUp: 30 };
        if (!(event.key in offsets) && !['Home', 'End'].includes(event.key)) return;
        event.preventDefault(); event.stopPropagation();
        this.commit(event.key === 'Home' ? 0 : event.key === 'End' ? this.duration() : (this.requested() ?? video.currentTime) + offsets[event.key]);
        this.dragging = false; this.pendingValue = null; this.pointerId = null; update();
      });
      // Keyup still reaches the supplied controls so their pressed-key state clears.
      update();
    }
    commit(value) {
      const duration = this.duration();
      if (!this.range.disabled && Number.isFinite(value) && duration > 0) {
        const target = Math.max(0, Math.min(duration, value));
        if (Math.abs(this.video.currentTime - target) > .000001) this.seekTo(target);
      }
    }
    render() {
      const duration = this.duration();
      const requested = this.requested();
      const actual = Math.max(0, Math.min(duration, Number(this.video.currentTime) || 0));
      const value = Math.max(0, Math.min(duration, Number(this.dragging ? this.range.value : (requested ?? actual)) || 0));
      this.range.max = String(duration || 1); if (!this.dragging) this.range.value = String(value);
      this.range.style.setProperty('--played', `${duration ? actual / duration * 100 : 0}%`);
      let buffered = actual;
      for (let i = 0; i < this.video.buffered.length; i++) if (this.video.buffered.start(i) <= actual + .1 && this.video.buffered.end(i) >= actual) buffered = this.video.buffered.end(i);
      this.range.style.setProperty('--buffered', `${duration ? Math.min(100, buffered / duration * 100) : 0}%`);
      this.range.setAttribute('aria-valuetext', playbackTime(value) + (requested == null ? ' of ' : ' requested, duration ') + playbackTime(duration));
      this.onRender(value, duration); // Also drives validated segment visibility, without writes.
    }
    schedule() {
      if (this.frame !== null) { this.clock.cancel(this.frame); this.frame = null; }
      if (this.dragging || this.video.paused || this.video.ended || this.clock.document.hidden || this.clock.reducedMotion()) return;
      this.frame = this.clock.request(() => { this.frame = null; this.render(); this.schedule(); });
    }
    destroy() {
      if (this.frame !== null) this.clock.cancel(this.frame); this.frame = null;
      for (const [node, name, fn] of this.listeners) node.removeEventListener(name, fn);
      this.listeners = [];
    }
  }
  function shouldReloadOnSeek(session, player, buffered, time) {
    if (!session?.streaming || buffered) return false;
    if (typeof player?.isLive === 'function' && !player.isLive() && typeof player?.seekRange === 'function') {
      const range = player.seekRange();
      if (Number.isFinite(range?.start) && Number.isFinite(range?.end) && time >= range.start - 1 && time <= range.end + 1) {
        return false;
      }
    }
    return true;
  }
  function validatedSkipSegments(session) {
    const data = session?.skip_segments, source = session?.source;
    if (!data || !source || data.media_version !== source.media_version || data.episode_number !== source.episode_number || !Array.isArray(data.segments) || data.segments.length > 4) return [];
    const duration = source.duration_ms / 1000;
    if (!Number.isFinite(duration) || duration <= 0) return [];
    let end = 0;
    const items = [];
    for (const item of data.segments) {
      if (!item || typeof item !== 'object' || Array.isArray(item) || !['intro', 'credits'].includes(item.kind) || !Number.isFinite(item.start_seconds) || !Number.isFinite(item.end_seconds) || item.start_seconds < end || item.end_seconds <= item.start_seconds || item.end_seconds > duration) return [];
      end = item.end_seconds; items.push({ kind: item.kind, start_seconds: item.start_seconds, end_seconds: end });
    }
    return items;
  }
  function activeSkipSegment(segments, time) { return segments.find(item => time >= item.start_seconds && time < item.end_seconds) || null; }
  // Public SettingsMenu lifecycle owns sibling visibility and Back focus. Keep
  // these production types separately constructible for lifecycle regressions.
  function settingsMenuTypes(shaka, hooks) {
    const { document, find } = hooks;
    class QualityMenu extends shaka.ui.SettingsMenu {
      constructor(parent, controls) {
        super(parent, controls, '');
        this.button.querySelector('.shaka-ui-icon')?.remove();
        const badge = document.createElement('span'); badge.className = 'omakase-caption-icon'; badge.textContent = 'Q'; badge.setAttribute('aria-hidden', 'true'); this.button.prepend(badge);
        this.nameSpan.textContent = 'Quality'; this.backSpan.textContent = 'Quality';
        this.button.setAttribute('aria-label', 'Quality'); this.menu.classList.add('omakase-quality-menu');
        this.refresh = () => this.checkAvailability();
        for (const event of ['trackschanged', 'variantchanged', 'adaptation']) this.player.addEventListener(event, this.refresh);
        hooks.register(this); this.checkAvailability();
      }
      checkAvailability() {
        super.checkAvailability();
        const { ready, failed } = hooks.state();
        const choices = qualityChoices(this.player.getVariantTracks());
        this.button.disabled = !ready || failed || !choices.length;
        this.currentSelection.textContent = choices.find(item => item.active)?.label || 'Original';
        for (const node of this.menu.querySelectorAll('[data-quality-choice]')) node.remove();
        for (const choice of choices) {
          const button = document.createElement('button'); button.type = 'button'; button.dataset.qualityChoice = choice.key;
          button.textContent = choice.label; button.setAttribute('aria-pressed', String(choice.active));
          button.disabled = choices.length === 1;
          button.addEventListener('click', () => {
            const active = this.player.getVariantTracks().find(track => track.active);
            const selected = choice.tracks.find(track => track.audioId === active?.audioId) || choice.tracks[0];
            this.player.configure({ abr: { enabled: false } }); this.player.selectVariantTrack(selected, true);
          });
          this.menu.appendChild(button);
        }
      }
      release() { for (const event of ['trackschanged', 'variantchanged', 'adaptation']) this.player.removeEventListener(event, this.refresh); hooks.unregister(this); super.release(); }
    }
    class AudioMenu extends shaka.ui.AudioLanguageSelection {
      constructor(parent, controls) {
        super(parent, controls); this.button.classList.add('omakase-audio-button'); this.menu.classList.add('omakase-audio-menu'); this.nameSpan.textContent = 'Audio';
        this.button.addEventListener('click', () => hooks.positionTrackMenus?.());
        this.refresh = () => this.checkAvailability(); this.player.addEventListener('audiotrackschanged', this.refresh);
        hooks.register(this); this.checkAvailability();
      }
      updateLocalizedStrings() { super.updateLocalizedStrings(); this.nameSpan.textContent = 'Audio'; this.button.setAttribute('aria-label', 'Audio language'); this.backSpan.textContent = 'Audio language'; }
      checkAvailability() {
        super.checkAvailability();
        const { ready, failed } = hooks.state();
        this.button.disabled = !ready || failed || !this.player.getAudioTracks().length;
        this.button.classList.toggle('shaka-hidden', this.isSubMenuOpened);
        this.button.title = this.player.getAudioTracks().length ? 'Choose audio language' : 'Audio is unavailable for this stream';
      }
      release() { this.player.removeEventListener('audiotrackschanged', this.refresh); hooks.unregister(this); super.release(); }
    }
    class SubtitlesMenu extends shaka.ui.SettingsMenu {
      constructor(parent, controls) {
        super(parent, controls, ''); this.button.classList.add('omakase-subtitles-button');
        this.button.querySelector('.shaka-ui-icon')?.remove(); const badge = document.createElement('span'); badge.className = 'omakase-caption-icon'; badge.textContent = 'CC'; badge.setAttribute('aria-hidden', 'true'); this.button.prepend(badge);
        this.button.setAttribute('aria-label', 'Subtitles'); this.button.setAttribute('aria-haspopup', 'menu');
        this.nameSpan.textContent = 'Subtitles'; this.backSpan.textContent = 'Subtitles'; this.backButton.setAttribute('aria-label', 'Close subtitles');
        this.menu.classList.add('omakase-subtitles-menu'); this.menu.setAttribute('role', 'menu'); this.menu.setAttribute('aria-label', 'Subtitles'); this.menu.id = 'web-player-subtitles-menu'; this.button.setAttribute('aria-controls', this.menu.id);
        this.button.addEventListener('click', () => hooks.positionTrackMenus?.());
        this.choiceRows = [];
        this.choiceKey = null;
        this.menu.addEventListener('keydown', event => {
          if (event.key === 'Escape') {
            event.preventDefault(); event.stopPropagation(); this.backButton.click();
          }
        });
        hooks.register(this); this.checkAvailability();
      }
      checkAvailability() {
        super.checkAvailability();
        const { ready, failed, captionLoading, subtitlePending } = hooks.state();
        const selector = find('ass-select');
        const choices = Array.from(selector.options, option => ({ value: option.value, label: option.textContent }));
        const key = JSON.stringify(choices);
        this.button.disabled = !ready || failed;
        this.menu.setAttribute('aria-busy', String(captionLoading));
        this.currentSelection.textContent = choices.length === 1 ? (subtitlePending ? 'Preparing…' : 'No tracks') : choices.find(choice => choice.value === selector.value)?.label || 'Off';
        if (key !== this.choiceKey) {
          for (const row of this.choiceRows) row.remove();
          this.choiceRows = choices.map(choice => {
            const row = document.createElement('button'); row.type = 'button'; row.dataset.subtitleChoice = choice.value;
            row.setAttribute('role', 'menuitemradio');
            const label = document.createElement('span'); label.textContent = choice.label; row.appendChild(label);
            row.addEventListener('click', event => {
              event.stopPropagation();
              if (!row.disabled) void hooks.selectSubtitle(choice.value).then(() => {
                if (this.isSubMenuOpened && !this.menu.classList.contains('shaka-hidden') &&
                    (document.activeElement === row || document.activeElement === document.body || !document.activeElement?.isConnected)) row.focus();
              }).catch(() => {});
            });
            this.menu.appendChild(row); return row;
          });
          this.choiceKey = key;
        }
        for (const row of this.choiceRows) {
          const selected = row.dataset.subtitleChoice === selector.value;
          row.disabled = this.button.disabled || captionLoading; row.setAttribute('aria-checked', String(selected));
          row.classList.toggle('shaka-chosen-item', selected);
        }
      }
      release() { hooks.unregister(this); super.release(); }
    }
    class StreamInfoMenu extends shaka.ui.SettingsMenu {
      constructor(parent, controls) {
        super(parent, controls, 'info');
        this.button.setAttribute('aria-label', 'Stream info');
        this.nameSpan.textContent = 'Stream info'; this.backSpan.textContent = 'Stream info';
        this.backButton.setAttribute('aria-label', 'Close stream info');
        this.list = document.createElement('dl'); this.list.className = 'web-player-stream-info';
        this.menu.appendChild(this.list);
        this.button.addEventListener('click', () => this.checkAvailability());
        hooks.register(this); this.checkAvailability();
      }
      checkAvailability() {
        super.checkAvailability();
        if (!this.list) return;
        const { ready, failed } = hooks.state();
        this.button.disabled = !ready || failed;
        if (this.button.disabled) return;
        this.list.replaceChildren(...hooks.streamInfo().flatMap(([label, value]) => {
          const name = document.createElement('dt'); name.textContent = label;
          const data = document.createElement('dd'); data.textContent = value;
          return [name, data];
        }));
      }
      release() { hooks.unregister(this); super.release(); }
    }
    return { QualityMenu, AudioMenu, SubtitlesMenu, StreamInfoMenu };
  }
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
  window.addEventListener('resize', positionTrackMenus);
  window.addEventListener('scroll', positionTrackMenus, { passive: true });
  document.addEventListener('fullscreenchange', positionTrackMenus);
  window.visualViewport?.addEventListener('resize', positionTrackMenus);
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
        setLoading('Preparing subtitles…', true);
        status.textContent = 'Preparing subtitles…';
        let graceTimer;
        try {
          await Promise.race([
            Promise.all([subtitlePreparation, initialCaptions, cloudSubtitlesReady]),
            new Promise(resolve => { graceTimer = window.setTimeout(resolve, 2500); }),
          ]);
        } finally { window.clearTimeout(graceTimer); }
        if (currentAttempt !== attempt || failed || leaving) return;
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
    void post(closePath, { final_event }, true, 10000, null, 204).then(() => terminalCheckpoint.clear(checkpoint)).catch(() => {});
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
      if (ready && session && hiddenAt === null) hiddenAt = Date.now();
      return;
    }
    const awayMs = hiddenAt !== null ? Date.now() - hiddenAt : 0;
    hiddenAt = null;
    if (ready && session && awayMs >= STALE_BACKGROUND_MS) {
      returnedFromStaleBackgroundAt = Date.now();
      if (video.paused || video.readyState < 2) {
        returnToOverviewSilently();
      }
    }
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
  window.addEventListener('resize', apply, { passive: true });
  window.addEventListener('orientationchange', apply, { passive: true });
})();
