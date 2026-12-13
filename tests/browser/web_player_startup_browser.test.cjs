/* Verify explicit play startup on a synthetic loopback clip. */
const assert = require('node:assert/strict');
const path = require('node:path');
const {test} = require('node:test');
const {qaRuntime, qaBrowser} = require('../../scripts/qa-environment.cjs');
const {chromium} = require(path.join(qaRuntime(), 'playwright'));

for (const {width, blockAutoplay} of [
  {width: 1280, blockAutoplay: false},
  {width: 390, blockAutoplay: true},
]) {
  test(`explicit play startup at ${width}px`, {timeout: 30000}, async () => {
    const base = new URL(process.env.OMAKASE_PLAYER_REVIEW_URL || 'http://127.0.0.1:8126');
    assert.equal(base.hostname, '127.0.0.1');
    const browser = await chromium.launch({...qaBrowser(), args: ['--mute-audio']});
    try {
      const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: 'reduce'});
      await page.addInitScript(block => {
        const native = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function(...args) {
          if (block) {
            block = false;
            return Promise.reject(new DOMException('Fixture denied autoplay', 'NotAllowedError'));
          }
          this.muted = true;
          return native.apply(this, args);
        };
      }, blockAutoplay);
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      let starts = 0;
      let allowStart;
      const gated = new Promise(resolve => { allowStart = resolve; });
      await page.route('**/api/playback/sessions', async route => {
        starts++;
        await gated;
        await route.continue();
      });

      await page.goto(new URL('/review/sign-in', base).href);
      await page.goto(new URL('/plus/watch/1/1?play=1', base).href);
      const stage = page.locator('[data-player-container]');
      const loading = page.locator('[data-player-loading]');
      const startPanel = page.locator('[data-player-start-panel]');
      const video = page.locator('[data-player-video]');
      assert.ok(await loading.isVisible());
      assert.ok(await startPanel.isHidden());
      assert.equal(await stage.getAttribute('aria-busy'), 'true');
      assert.equal(await loading.evaluate(node => getComputedStyle(node).backgroundColor), 'rgb(2, 4, 8)');
      const before = await video.boundingBox();
      assert.ok(Math.abs(before.width / before.height - 16 / 9) < 0.02);
      const motion = await loading.locator('.web-player-loading-ring').evaluate(node => getComputedStyle(node).animationName);
      assert.equal(motion, 'none');
      allowStart();

      if (blockAutoplay) {
        await page.getByText('Press Play to start', {exact: true}).waitFor();
        assert.ok(await loading.isHidden());
        await page.locator('[data-player-start]').click();
      }
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-player-video]');
        return !media.paused && media.currentTime > 0.2 && media.getVideoPlaybackQuality().totalVideoFrames > 2;
      });
      assert.equal(starts, 1);
      assert.ok(await loading.isHidden());
      assert.ok(await startPanel.isHidden());
      const after = await video.boundingBox();
      assert.ok(Math.abs(before.height - after.height) < 1);

      const timeline = page.locator('[data-player-timeline]');
      await timeline.click({position: {x: Math.round(after.width / 4), y: 15}});
      assert.equal(await timeline.evaluate(node => getComputedStyle(node).outlineStyle), 'none');
      await page.keyboard.press('Tab');
      await page.keyboard.press('Shift+Tab');
      assert.ok(await timeline.evaluate(node => node.matches(':focus-visible')));
      assert.deepEqual(errors, []);
    } finally {
      await browser.close();
    }
  });
}

for (const title of ['movie', 'tv']) {
  test(`the shared player plays a ${title} and saves a seek`, {timeout: 30000}, async () => {
    const base = new URL(process.env.OMAKASE_PLAYER_REVIEW_URL || 'http://127.0.0.1:8126');
    assert.equal(base.hostname, '127.0.0.1');
    const browser = await chromium.launch({...qaBrowser(), args: ['--mute-audio']});
    try {
      const page = await browser.newPage({viewport: {width: 1280, height: 900}});
      await page.addInitScript(() => {
        const play = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function(...args) {
          this.muted = true;
          return play.apply(this, args);
        };
      });
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      const started = page.waitForResponse(response =>
        response.url().endsWith('/api/playback/catalog-sessions') && response.status() === 201
      );
      await page.goto(new URL('/review/sign-in?title=' + title, base).href);
      const session = await (await started).json();
      assert.equal(session.domain, title);
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-player-video]');
        return !media.paused && media.currentTime > 0.2 && media.getVideoPlaybackQuality().totalVideoFrames > 2;
      });
      const timeline = page.locator('[data-player-timeline]');
      const box = await timeline.boundingBox();
      const saved = page.waitForResponse(async response =>
        response.url().endsWith('/events') && response.status() === 200 &&
        (await response.json()).position_seconds > 8
      );
      await timeline.click({position: {x: Math.round(box.width / 3), y: box.height / 2}});
      await saved;
      assert.ok(await page.locator('[data-player-error]').isHidden());

      const sidebar = page.locator('[data-player-sidebar-next]');
      if (title === 'tv') {
        assert.ok(await sidebar.isVisible());
        await sidebar.click();
        await page.getByRole('heading', {name: 'Episode 2', exact: true}).waitFor();
      } else {
        assert.ok(await sidebar.isHidden());
        const resumed = page.waitForResponse(response =>
          response.url().endsWith('/api/playback/catalog-sessions') && response.status() === 201
        );
        await page.reload();
        assert.ok((await (await resumed).json()).position_seconds > 8);
      }
      assert.deepEqual(errors, []);
    } finally {
      await browser.close();
    }
  });
}

test('bottom bar auto-hides after mouse clicks, clears subtitles, and respects fullscreen and keyboard focus', {timeout: 30000}, async () => {
  const base = new URL(process.env.OMAKASE_PLAYER_REVIEW_URL || 'http://127.0.0.1:8126');
  assert.equal(base.hostname, '127.0.0.1');
  const browser = await chromium.launch({...qaBrowser(), args: ['--mute-audio']});
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 900}});
    await page.addInitScript(() => {
      const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function(...args) {
        this.muted = true;
        return play.apply(this, args);
      };
    });
    await page.route('**/review/subtitles.vtt', async route => {
      await route.fulfill({
        status: 200,
        contentType: 'text/vtt; charset=utf-8',
        body: 'WEBVTT\n\n00:00:00.000 --> 00:00:30.000\nSample subtitle cue\n',
      });
    });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(new URL('/review/sign-in?title=tv', base).href);
    await page.waitForFunction(() => {
      const media = document.querySelector('[data-player-video]');
      return !media.paused && media.currentTime > 0.2;
    });

    const stage = page.locator('[data-player-container]');
    const bar = page.locator('.shaka-bottom-controls');
    const attachedSubtitle = await page.evaluate(async () => {
      const st = document.querySelector('[data-player-container]');
      const player = st?.ui?.getControls?.()?.getLocalPlayer?.() || st?.ui?.getControls?.()?.getPlayer?.();
      if (!player) return {ok: false, reason: 'missing player'};
      const track = await player.addTextTrackAsync('/review/subtitles.vtt', 'en', 'subtitles', 'text/vtt');
      player.selectTextTrack(track);
      if (typeof player.setTextTrackVisibility === 'function') await player.setTextTrackVisibility(true);
      return {ok: true, dummyTrackCount: document.querySelectorAll('video track[src^="data:,WEBVTT"]').length};
    });
    assert.equal(attachedSubtitle.ok, true);
    assert.equal(attachedSubtitle.dummyTrackCount, 0, 'Subtitles must render via Shaka UITextDisplayer, not dummy native WEBVTT tracks');

    await page.waitForFunction(() => {
      const el = document.querySelector('.shaka-text-container');
      return !!el && (el.innerText || '').includes('Sample subtitle cue');
    }, null, {timeout: 5000});

    const clearance = await page.evaluate(() => {
      const text = document.querySelector('.shaka-text-container').getBoundingClientRect();
      const bottomBar = document.querySelector('.shaka-bottom-controls').getBoundingClientRect();
      return {textBottom: text.bottom, barTop: bottomBar.top};
    });
    assert.ok(clearance.textBottom <= clearance.barTop + 0.5, `Subtitles must clear bottom bar (${JSON.stringify(clearance)})`);

    const idleBarHidden = () => page.waitForFunction(() => {
      const s = getComputedStyle(document.querySelector('.shaka-bottom-controls'));
      return s.opacity === '0' && s.visibility === 'hidden';
    }, null, {timeout: 2000});

    // Mouse-clicking Play/Pause and leaving the pointer over the bottom bar must still auto-hide after 3s with smooth fade.
    const playBtn = page.locator('.shaka-play-button');
    await playBtn.click();
    await playBtn.click();
    await page.waitForFunction(() => document.querySelector('[data-player-container]').hasAttribute('data-cinema-idle'), null, {timeout: 6000});
    await idleBarHidden();
    assert.equal(await bar.isHidden(), true);
    const idleBottom = await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector('.shaka-text-container')).bottom));
    assert.ok(Math.abs(idleBottom - 24) < 1, `Expected subtitles at 24px when idle, got ${idleBottom}`);

    // Mouse-clicking timeline seek bar must not pin controls open either.
    await page.mouse.move(560, 370);
    await bar.waitFor({state: 'visible'});
    const timeline = page.locator('[data-player-timeline]');
    const box = await timeline.boundingBox();
    await timeline.click({position: {x: Math.round(box.width / 3), y: box.height / 2}});
    await page.waitForFunction(() => document.querySelector('[data-player-container]').hasAttribute('data-cinema-idle'), null, {timeout: 6000});
    await idleBarHidden();
    assert.equal(await bar.isHidden(), true);

    // Keyboard Tab focus wakes and keeps controls visible; mouse click clears keyboard lock.
    await page.keyboard.press('Tab');
    await bar.waitFor({state: 'visible'});
    await page.waitForTimeout(3300);
    assert.equal(await stage.getAttribute('data-cinema-idle'), null);
    assert.equal(await bar.isVisible(), true);

    // Playing fullscreen hides controls after 3s idle; paused fullscreen retains controls.
    await page.getByRole('button', {name: 'Full screen', exact: true}).click();
    await page.waitForFunction(() => document.fullscreenElement?.matches('[data-player-container]'));
    await page.waitForFunction(() => document.querySelector('[data-player-container]').hasAttribute('data-cinema-idle'), null, {timeout: 6000});
    await idleBarHidden();
    assert.equal(await bar.isHidden(), true);

    await page.locator('[data-player-video]').evaluate(video => video.pause());
    await page.mouse.move(300, 260);
    await bar.waitFor({state: 'visible'});
    await page.waitForTimeout(3200);
    assert.equal(await bar.isVisible(), true);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
