/* Omakase web player Shaka settings submenu types. */
(() => {
  'use strict';
  const { qualityChoices, streamInfo } = (typeof require === 'function' ? require('./web-player-timeline.js') : globalThis.OmakasePlayerTimeline);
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
  const api = { settingsMenuTypes };
  if (typeof globalThis !== 'undefined') globalThis.OmakasePlayerMenus = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
