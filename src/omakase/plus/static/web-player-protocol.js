/* Omakase web player protocol, checkpointing, and track helpers. */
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
      const sameSeason = `/plus/watch/title/tv/${tv.tmdb_id}/${tv.season_number}/${config.episode_number + 1}?play=1`;
      if (value === sameSeason) return new URL(sameSeason, origin).href;
      const match = /^\/plus\/watch\/title\/tv\/([1-9][0-9]{0,9})\/([1-9][0-9]{0,2})\/([1-9][0-9]{0,3})\?play=1$/.exec(value);
      if (!match) return null;
      const [, id, nextSeason, nextEpisode] = match;
      if (id !== String(tv.tmdb_id) || Number(nextSeason) <= tv.season_number || Number(nextEpisode) < 1) return null;
      return new URL(value, origin).href;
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
  const api = { EventQueue, selectedTracks, browserCapabilities, subtitlePreference, nextEpisodeUrl, trackLanguage, episodePresentation, normalizeUnknownTrackLanguage, subtitleChoices, initialSubtitleValue, subtitleMenuKey, switchSubtitleRenderer, audioPreference, eventPosition, playbackRateConfiguration, eventPlaybackRate, styledSubtitleTracks, SessionPreparation, startPayload, exitSnapshot, TerminalCheckpoint };
  if (typeof globalThis !== 'undefined') globalThis.OmakasePlayerProtocol = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
