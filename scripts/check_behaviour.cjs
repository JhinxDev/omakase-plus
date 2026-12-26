/* What a person can do in the real app, with the demo's generated pictures.

   Keyboard paths (skip link, side menu, search, card menus, notifications, phone
   sheets, title page strips, season picker), filters on a phone, forms with scripts
   off, reduced motion and the Continue Watching percentages.

   node scripts/check_behaviour.cjs [words to run only matching scenarios] */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {qaRuntime, qaOutput, qaBrowser} = require('./qa-environment.cjs');
const {startShowcase, clearOwnFiles} = require('./qa-showcase.cjs');
const {chromium} = require(require.resolve('playwright', {paths: [qaRuntime()]}));

const output = process.env.OMAKASE_BEHAVIOUR_QA_OUTPUT || qaOutput('behaviour');
const AT_ONCE = 4;
const DESKTOP = {viewport: {width: 1440, height: 900}};
const PHONE = {viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true};
const UNKNOWN_TOTAL = 182896;

const scenarios = [];
/* server: 'main', 'twoLibraries' or 'unknownTotal'. */
const scenario = (name, options, run, server = 'main') => scenarios.push({name, options, run, server});

/* ---- small helpers ---------------------------------------------------- */
const focused = locator => locator.evaluate(element => element === document.activeElement);

async function until(page, what, check, limit = 5000) {
  const deadline = Date.now() + limit;
  while (!(await check())) {
    if (Date.now() > deadline) throw new assert.AssertionError({message: what});
    await page.waitForTimeout(50);
  }
}

/* The app places a card menu on its toggle event, a moment after Enter. Keys sent
   before that reach a menu that is not listening yet. */
const placed = panel => until(panel.page(), 'the menu did not open', () => panel.evaluate(element => element.matches(':popover-open')));

async function press(locator, key = 'Enter') {
  await locator.focus();
  assert(await focused(locator), 'the control cannot take keyboard focus');
  await locator.page().keyboard.press(key);
}

async function open(page, address) {
  const answer = await page.goto(page.qaBase + address, {waitUntil: 'load'});
  assert.equal(answer.status(), 200, `${address} answered ${answer.status()}`);
  await page.waitForLoadState('networkidle');
}

const catalogTitle = (page, group, key, id) => page.qaCatalog[group].find(row => row[key] === id).title;

/* ---- skip link and side menu ------------------------------------------ */
for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
  scenario(`skip link, ${size}`, options, async page => {
    await open(page, '/plus/home');
    await page.keyboard.press('Tab');
    const skip = page.locator('.skip-link');
    assert(await focused(skip), 'the first Tab does not reach the skip link');
    await until(page, 'the focused skip link stays off screen', async () => {
      const box = await skip.boundingBox();
      return box && box.y >= 0 && box.x >= 0;
    });
    await page.keyboard.press('Enter');
    await page.keyboard.press('Tab');
    assert(await page.evaluate(() => document.getElementById('main-content').contains(document.activeElement)), 'after the skip link, Tab does not continue inside the page content');
  });
}

scenario('side menu stays collapsed after a reload', DESKTOP, async page => {
  await open(page, '/plus/home');
  const menu = page.locator('aside[data-side]').first();
  const toggle = page.locator('[data-side-toggle]');
  const wide = (await menu.boundingBox()).width;
  await press(toggle);
  await until(page, 'the menu did not get narrower', async () => (await menu.boundingBox()).width < wide / 2);
  await page.reload({waitUntil: 'networkidle'});
  assert((await menu.boundingBox()).width < wide / 2, 'the narrow menu was forgotten after a reload');
  assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
  await press(toggle);
  await page.reload({waitUntil: 'networkidle'});
  assert.equal((await menu.boundingBox()).width, wide, 'the wide menu was not restored after a reload');
});

/* ---- search ------------------------------------------------------------ */
scenario('slash focuses search, arrows choose, Escape closes and clears', DESKTOP, async page => {
  await open(page, '/plus/home');
  const input = page.locator('[data-search-input]').first();
  await page.keyboard.press('/');
  assert(await focused(input), '"/" did not focus the search field');
  assert.equal(await input.inputValue(), '', '"/" was typed into the search field');
  await page.keyboard.type('Ninth');
  const options = page.locator('[data-search-suggestions] [role="option"]');
  await options.first().waitFor({state: 'visible'});
  assert((await options.count()) >= 2, 'expected two suggestions for two matching titles');
  const chosen = async index => {
    assert.equal(await options.nth(index).getAttribute('aria-selected'), 'true', `suggestion ${index + 1} is not selected`);
    assert.equal(await input.getAttribute('aria-activedescendant'), await options.nth(index).getAttribute('id'));
    assert(await focused(input), 'arrow keys moved focus out of the search field');
  };
  await page.keyboard.press('ArrowDown');
  await chosen(0);
  await page.keyboard.press('ArrowDown');
  await chosen(1);
  await page.keyboard.press('ArrowUp');
  await chosen(0);
  await page.keyboard.press('Escape');
  await until(page, 'Escape did not close the suggestions', async () => !(await options.first().isVisible()));
  assert.equal(await input.getAttribute('aria-expanded'), 'false');
  assert.equal(await input.inputValue(), '', 'Escape did not clear the search field');
});

/* ---- menus and panels --------------------------------------------------- */
for (const [place, address, selector] of [
  ['Continue Watching row', '/plus/home', '.queue-row details.om-card-menu'],
  ['library poster', '/plus/library', '.poster details.om-card-menu'],
]) {
  for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
    scenario(`card menu by keyboard, ${place}, ${size}`, options, async page => {
      await open(page, address);
      const menu = page.locator(selector).first();
      const summary = menu.locator(':scope > summary');
      const panel = menu.locator('.om-card-menu-panel');
      await press(summary);
      await placed(panel);
      // Closed menus are not on screen for check_pages.cjs, so their press targets are measured here.
      const heights = await panel.locator('.menu-item:visible').evaluateAll(items => items.map(item => Math.round(item.getBoundingClientRect().height)));
      if (size === 'phone') assert(heights.every(height => height >= 44), `menu items are ${[...new Set(heights)].join(' and ')}px high on a phone`);
      await page.keyboard.press('Tab');
      assert(await panel.evaluate(element => element.contains(document.activeElement)), 'Tab does not move into the open menu');
      await page.keyboard.press('Escape');
      await until(page, 'Escape did not close the menu', async () => !(await panel.isVisible()));
      assert.equal(await menu.getAttribute('open'), null);
      assert(await focused(summary), 'focus did not return to the menu button');
    });
  }
}

for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
  scenario(`notification panel, ${size}`, options, async page => {
    await open(page, '/plus/home');
    const toggle = page.locator('[data-notification-toggle]');
    const panel = page.locator('[data-notification-panel]');
    const close = page.locator('[data-notification-close]');
    await press(toggle);
    await panel.waitFor({state: 'visible'});
    assert(await focused(close), 'focus did not move into the panel');
    await page.keyboard.press('Escape');
    await panel.waitFor({state: 'hidden'});
    assert(await focused(toggle), 'focus did not return to the bell after Escape');
    await press(toggle);
    await panel.waitFor({state: 'visible'});
    await press(close);
    await panel.waitFor({state: 'hidden'});
    assert(await focused(toggle), 'focus did not return to the bell after Close');
  });
}

for (const [name, selector] of [['More', 'details[data-mobile-more]'], ['Library', 'details[data-mobile-browse]']]) {
  scenario(`phone "${name}" sheet by keyboard`, PHONE, async page => {
    await open(page, '/plus/home');
    const sheet = page.locator(selector);
    const summary = sheet.locator(':scope > summary');
    const links = sheet.locator('.dock-sheet');
    await press(summary);
    await links.waitFor({state: 'visible'});
    await page.keyboard.press('Tab');
    assert(await links.evaluate(element => element.contains(document.activeElement)), 'Tab does not move into the open sheet');
    await page.keyboard.press('Escape');
    await links.waitFor({state: 'hidden'});
    assert(await focused(summary), `focus did not return to the "${name}" button`);
  });
}

/* ---- filters on a phone -------------------------------------------------- */
// With scripts on, the app draws its own list over each select, so ask about the field around it.
const field = (page, name) => page.locator('.bar-end .pick-one').filter({has: page.locator(`select[name="${name}"]`)});

scenario('phone filter button shows the extra filters', PHONE, async page => {
  await open(page, '/plus/library');
  const state = field(page, 'state');
  const toggle = page.locator('[data-filter-toggle]');
  assert(!(await state.isVisible()), 'the extra filters take room before they are asked for');
  await press(toggle);
  await state.waitFor({state: 'visible'});
  assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
  await press(toggle);
  await state.waitFor({state: 'hidden'});
});

for (const [address, name] of [
  ['/plus/library?state=ready', 'state'],
  ['/plus/library?content_type=series', 'content_type'],
  ['/plus/receipts?domain=movie', 'domain'],
  ['/plus/receipts?status=deleted', 'status'],
]) {
  scenario(`phone filters open for an active filter, ${address}`, PHONE, async page => {
    await open(page, address);
    assert.equal(await field(page, name).count(), 1);
    assert(await field(page, name).isVisible(), `the active "${name}" filter is hidden until the filter button is pressed`);
  });
}

/* ---- title pages ---------------------------------------------------------- */
for (const [kind, address] of [['TV', '/plus/tv/95396'], ['movie', '/plus/movies/tt15239678'], ['anime', null]]) {
  for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
    scenario(`${kind} title page strips open by keyboard, ${size}`, options, async page => {
      let target = address;
      if (!target) {
        await open(page, '/plus/library');
        target = await page.locator('.poster a[href^="/plus/library/"]').first().getAttribute('href');
      }
      await open(page, target);
      const strips = page.locator('details.strip');
      const count = await strips.count();
      assert(count > 0, 'the title page has no strips');
      for (let at = 0; at < count; at += 1) {
        const strip = strips.nth(at);
        const summary = strip.locator(':scope > summary');
        if (!(await summary.isVisible())) continue;
        const wasOpen = (await strip.getAttribute('open')) !== null;
        for (const expected of [!wasOpen, wasOpen]) {
          await press(summary);
          assert.equal((await strip.getAttribute('open')) !== null, expected, `Enter did not ${expected ? 'open' : 'close'} "${(await summary.innerText()).trim()}"`);
        }
      }
    });
  }
}

for (const [kind, address, removal] of [
  ['anime', null, /^\/plus\/library\/\d+\/remove$/],
  ['movie', '/plus/movies/tt15239678', /^\/plus\/movies\/tt15239678\/remove$/],
  ['TV', '/plus/tv/95396', /^\/plus\/tv\/95396\/remove$/],
]) {
  for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
    scenario(`${kind} title page menu holds the delete action, ${size}`, options, async page => {
      let target = address;
      if (!target) {
        await open(page, '/plus/library');
        target = await page.locator('.poster a[href^="/plus/library/"]').first().getAttribute('href');
      }
      await open(page, target);
      const menu = page.locator('[data-stage] details.om-card-menu').filter({has: page.locator('summary[aria-label^="More for"]')}).first();
      const summary = menu.locator(':scope > summary');
      const remove = menu.locator('a.menu-item--danger');
      await press(summary);
      await placed(menu.locator('.om-card-menu-panel'));
      await remove.waitFor({state: 'visible'});
      assert.match(await remove.getAttribute('href'), removal);
      const height = Math.round((await remove.boundingBox()).height);
      if (size === 'phone') assert(height >= 44, `the delete action is ${height}px high on a phone`);
      await page.keyboard.press('Escape');
      await remove.waitFor({state: 'hidden'});
      assert(await focused(summary), 'focus did not return to the menu button');
    });
  }
}

scenario('season picker by keyboard', DESKTOP, async page => {
  await open(page, '/plus/tv/95396');
  const trigger = page.locator('#tv-season-trigger');
  const list = page.locator('#tv-season-list');
  const options = list.locator('[role="option"]');
  const address = page.url();
  await press(trigger);
  await list.waitFor({state: 'visible'});
  assert.equal(await trigger.getAttribute('aria-expanded'), 'true');
  await page.keyboard.press('Escape');
  await list.waitFor({state: 'hidden'});
  assert(await focused(trigger), 'focus did not return to the season button');
  assert.equal(page.url(), address, 'Escape changed the page');

  const count = await options.count();
  assert(count > 1, 'the sample show needs more than one season');
  const current = await options.evaluateAll(items => items.findIndex(item => item.getAttribute('aria-selected') === 'true'));
  const step = current < count - 1 ? 1 : -1;
  const wanted = await options.nth(current + step).getAttribute('data-value');
  const label = (await options.nth(current + step).locator('.season-option-name').textContent()).trim();
  await press(trigger);
  await list.waitFor({state: 'visible'});
  await page.keyboard.press(step > 0 ? 'ArrowDown' : 'ArrowUp');
  await Promise.all([page.waitForURL(url => url.searchParams.get('season') === wanted), page.keyboard.press('Enter')]);
  assert.equal((await page.locator('#tv-season-trigger [data-listbox-text]').textContent()).trim(), label);
});

/* ---- library switch -------------------------------------------------------- */
scenario('no library switch with one library', DESKTOP, async page => {
  for (const address of ['/plus/home', '/plus/library', '/plus/movies', '/plus/tv']) {
    await open(page, address);
    assert.equal(await page.locator('[data-library-context]').count(), 0, `${address} offers a library switch`);
  }
});

scenario('library switch with two libraries', DESKTOP, async page => {
  await open(page, '/plus/library');
  const switcher = page.locator('[data-library-context]');
  assert.equal(await switcher.count(), 1, 'there is no library switch');
  await press(switcher.locator(':scope > summary'));
  assert.notEqual(await switcher.getAttribute('open'), null, 'Enter did not open the library switch');
}, 'twoLibraries');

/* ---- forms and disclosures with scripts off --------------------------------- */
const noScript = options => ({...options, javaScriptEnabled: false});

for (const [name, address, choose, button, expected] of [
  ['anime filters', '/plus/library', {state: 'ready', content_type: 'series'}, 'Apply', {state: 'ready', content_type: 'series'}],
  ['movie search', '/plus/movies', {q: 'Light'}, 'Search', {q: 'Light'}],
  ['TV search', '/plus/tv', {q: 'Under'}, 'Search', {q: 'Under'}],
  ['watchlist filter', '/plus/watchlist', {q: 'Light'}, 'Filter', {q: 'Light'}],
  ['receipt filters', '/plus/receipts', {domain: 'movie', status: 'active'}, 'Filter', {domain: 'movie', status: 'active'}],
]) {
  for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
    scenario(`without scripts: ${name}, ${size}`, noScript(options), async page => {
      await open(page, address);
      const form = page.locator(`form.bar-end[action="${address}"]`);
      for (const [field, value] of Object.entries(choose)) {
        const control = form.locator(`[name="${field}"]`);
        assert(await control.isVisible(), `the "${field}" field cannot be seen with scripts off`);
        if ((await control.evaluate(element => element.tagName)) === 'SELECT') await control.selectOption(value);
        else await control.fill(value);
      }
      const submit = form.getByRole('button', {name: button, exact: true});
      assert(await submit.isVisible(), `the "${button}" button cannot be seen with scripts off`);
      await Promise.all([page.waitForURL(url => Object.entries(expected).every(([key, value]) => url.searchParams.get(key) === value)), submit.click()]);
      for (const [field, value] of Object.entries(expected)) {
        assert.equal(await page.locator(`form.bar-end [name="${field}"]`).inputValue(), value, `"${field}" is not kept after submitting`);
      }
    });
  }
}

scenario('without scripts: season picker', noScript(DESKTOP), async page => {
  await open(page, '/plus/tv/95396');
  const select = page.locator('select[name="season"]');
  const values = await select.locator('option').evaluateAll(items => items.map(item => ({value: item.value, chosen: item.selected})));
  const wanted = values.find(item => !item.chosen).value;
  await select.selectOption(wanted);
  await Promise.all([page.waitForURL(url => url.searchParams.get('season') === wanted), page.getByRole('button', {name: 'View season'}).click()]);
  assert.equal(await page.locator('select[name="season"]').inputValue(), wanted);
});

scenario('without scripts: strips and phone sheet open', noScript(PHONE), async page => {
  await open(page, '/plus/tv/95396');
  for (const selector of ['details.strip >> nth=0', 'details[data-mobile-more]']) {
    const disclosure = page.locator(selector);
    const wasOpen = (await disclosure.getAttribute('open')) !== null;
    await press(disclosure.locator(':scope > summary'));
    assert.equal((await disclosure.getAttribute('open')) !== null, !wasOpen, `${selector} did not toggle with scripts off`);
  }
});

/* ---- motion ------------------------------------------------------------------- */
for (const [size, options] of [['desktop', DESKTOP], ['phone', PHONE]]) {
  scenario(`reduced motion: nothing keeps moving, ${size}`, options, async page => {
    const still = async where => {
      let moving = [];
      await until(page, 'animations are still running', async () => {
        moving = await page.evaluate(() => document.getAnimations()
          .filter(animation => animation.playState === 'running')
          .map(animation => `${animation.animationName || animation.transitionProperty || 'script'} on ${animation.effect?.target?.tagName.toLowerCase()}.${animation.effect?.target?.classList[0] || ''}`));
        return !moving.length;
      }).catch(() => assert.fail(`${where}: still moving: ${[...new Set(moving)].join(', ')}`));
    };
    for (const address of ['/plus/home', '/plus/tv/95396', '/plus/discover', '/plus/requests']) {
      await open(page, address);
      await still(address);
    }
    await open(page, '/plus/home');
    const rows = page.locator('.queue-row');
    if (size === 'desktop') await rows.nth(1).hover();
    else await press(page.locator('details[data-mobile-more] > summary'));
    await page.waitForTimeout(400);
    await still(size === 'desktop' ? 'after resting on another row' : 'after opening the "More" sheet');
  });
}

// The Downloads tab asks every few seconds, so an app can stop answering while the page is open.
scenario('downloads say when an app cannot be reached', DESKTOP, async page => {
  let message = '';
  await page.route('**/plus/api/transfers/live', route => route.fulfill({ json: { items: [], summary: {}, unreachable_message: message } }));
  await open(page, '/plus/requests');
  await page.click('#tab-requests-torrents');
  const warning = page.locator('[data-transfers-unreachable]');
  const idle = page.locator('[data-transfers-idle]');
  await until(page, 'the page does not say that nothing is downloading', async () => await idle.isVisible() && !await warning.isVisible());
  message = "Can't reach qBittorrent right now.";
  await until(page, 'the page does not say that the app cannot be reached', async () => await warning.isVisible() && !await idle.isVisible(), 9000);
  assert((await warning.innerText()).includes(message), 'the warning does not name the app');
});

/* ---- progress ------------------------------------------------------------------ */
scenario('Continue Watching shows the saved percentage', DESKTOP, async page => {
  await open(page, '/plus/home');
  // The saved places the demo holds (scripts/showcase_data.py).
  const saved = [
    ['anime', 'anilist_id', 185874, 58], ['anime', 'anilist_id', 104276, 22], ['tv', 'tmdb_id', 95396, 62],
    ['movies', 'imdb_id', 'tt15239678', 69], ['movies', 'imdb_id', 'tt0482571', 19],
  ];
  for (const [group, key, id, percent] of saved) {
    const title = catalogTitle(page, group, key, id);
    const row = page.locator('.queue-row').filter({has: page.locator('h3', {hasText: title})});
    assert.equal(await row.count(), 1, `"${title}" is not in Continue Watching`);
    const bar = row.locator('.queue-shot progress');
    assert.equal(await bar.count(), 1, `"${title}" shows no progress bar`);
    assert.equal(await bar.evaluate(element => Math.round(element.position * 100)), percent, `"${title}" shows the wrong percentage`);
  }
  // A title with no saved place says so and draws no empty bar over its picture.
  for (const row of await page.locator('.queue-row').all()) {
    const text = await row.innerText();
    assert.equal(await row.locator('.queue-shot progress').count(), /min left/.test(text) ? 1 : 0, `bar and words disagree on "${text.split('\n')[0]}"`);
  }
  const lead = page.locator('[data-stage] progress');
  assert.equal(await lead.count(), 1, 'the title on the stage shows no progress');
  assert.match((await lead.getAttribute('aria-label')) || '', /^58% of this episode watched$/);
});

scenario('an unknown episode total shows no series progress', DESKTOP, async page => {
  const unknown = catalogTitle(page, 'anime', 'anilist_id', UNKNOWN_TOTAL);
  const known = catalogTitle(page, 'anime', 'anilist_id', 166613);
  await open(page, '/plus/library');
  const poster = title => page.locator('article.poster').filter({has: page.locator('h3', {hasText: title})});
  assert.equal(await poster(known).locator('progress').count(), 1, `control: "${known}" should show progress`);
  assert.equal(await poster(unknown).count(), 1, `"${unknown}" is missing from the library`);
  assert.equal(await poster(unknown).locator('progress').count(), 0, `"${unknown}" shows a percentage of an unknown total`);
  assert.doesNotMatch(await poster(unknown).innerText(), /\bof\b\s*\d|null|none/i);
  await open(page, '/plus/home');
  const row = page.locator('.queue-row').filter({has: page.locator('h3', {hasText: unknown})});
  assert.equal(await row.count(), 1, `"${unknown}" is not in Continue Watching`);
  assert.equal(await row.locator('progress').count(), 0, `"${unknown}" draws a bar`);
  assert.doesNotMatch(await row.innerText(), /\d+ of|of \d+|None/);
  // The same title brought to the stage draws no series bar either.
  await row.locator('a').first().focus();
  await row.hover();
  const stage = page.locator('[data-stage] [data-stage-panel]:not(.is-leaving)').filter({has: page.locator('h1', {hasText: unknown})});
  await stage.waitFor({state: 'visible'});
  assert.equal(await stage.locator('progress').count(), 0, `the stage draws a bar for "${unknown}"`);
}, 'unknownTotal');

/* ---- runner -------------------------------------------------------------------- */
async function main() {
  const started = Date.now();
  fs.mkdirSync(output, {recursive: true});
  clearOwnFiles(output);
  const words = process.argv.slice(2);
  const wanted = scenarios.filter(item => !words.length || words.some(word => item.name.toLowerCase().includes(word.toLowerCase())));
  if (!wanted.length) throw new Error(`No scenario matches ${words.join(', ')}.`);
  const settings = {main: {}, twoLibraries: {libraryState: 'multiple'}, unknownTotal: {unknownTotal: UNKNOWN_TOTAL}};
  const servers = {};
  let browser;
  try {
    const needed = [...new Set(wanted.map(item => item.server))];
    // Settle them all first, so a server that did start is stopped when another fails.
    const starts = await Promise.allSettled(needed.map(async name => { servers[name] = await startShowcase(settings[name]); }));
    const failedStart = starts.find(result => result.status === 'rejected');
    if (failedStart) throw failedStart.reason;
    browser = await chromium.launch(qaBrowser());
    const failures = [];
    let next = 0;
    await Promise.all(Array.from({length: AT_ONCE}, async () => {
      while (next < wanted.length) {
        const item = wanted[next++];
        const context = await browser.newContext({colorScheme: 'dark', reducedMotion: 'reduce', ...item.options});
        const errors = [];
        let page;
        try {
          page = await context.newPage();
          page.setDefaultTimeout(8000);
          page.qaBase = servers[item.server].base;
          page.qaCatalog = servers[item.server].catalog;
          page.on('pageerror', error => errors.push(error.message));
          await item.run(page);
          assert.deepEqual(errors, [], 'the page threw script errors');
        } catch (error) {
          const picture = path.join(output, `${item.name.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}.png`);
          if (page) await page.screenshot({path: picture}).catch(() => {});
          const message = error.message.split('\n').filter(Boolean).slice(0, 2).join(' ');
          failures.push({name: item.name, width: item.options.viewport.width, message, screenshot: picture});
        } finally {
          await context.close();
        }
      }
    }));
    fs.writeFileSync(path.join(output, 'report.json'), JSON.stringify({scenarios: wanted.length, failures}, null, 2));
    const summary = `${wanted.length} scenarios in ${Math.round((Date.now() - started) / 1000)}s`;
    if (failures.length) {
      for (const failure of failures) console.log(`[failed] ${failure.name} (${failure.width}px)\n    ${failure.message}\n    screenshot ${failure.screenshot}`);
      console.log(`\nFAILED: ${failures.length} of ${summary}.`);
      process.exitCode = 1;
    } else {
      console.log(`PASSED: ${summary}.`);
    }
  } finally {
    if (browser) await browser.close();
    await Promise.all(Object.values(servers).map(server => server.stop()));
  }
}

main().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
