/* Omakase web player timeline, seek smoothing, and control helpers. */
(() => {
  'use strict';
  const { playbackRateConfiguration } = (typeof require === 'function' ? require('./web-player-protocol.js') : globalThis.OmakasePlayerProtocol);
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
  const api = { enforcePlayback, guardedPlay, enhanceRangeControls, playbackTime, playerControlsConfiguration, relativeSeekTarget, qualityChoices, streamInfo, seekLanded, waitForSeek, SmoothTimeline, shouldReloadOnSeek, validatedSkipSegments, activeSkipSegment };
  if (typeof globalThis !== 'undefined') globalThis.OmakasePlayerTimeline = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
