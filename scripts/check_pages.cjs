/* Opens every page of the real app, with the demo's generated pictures, at four widths.

   Fails with a list of what a person would notice: script or request errors, sideways
   scrolling, cut-off button or link text, small press targets on a phone, tiny or
   monospace text, a missing or repeated main heading, images without alt text and
   text that is hard to read against what is behind it (WCAG AA, measured on screen).

   node scripts/check_pages.cjs [name or path to check only those pages] */
const fs = require('node:fs');
const path = require('node:path');
const {qaRuntime, qaOutput, qaBrowser} = require('./qa-environment.cjs');
const {startShowcase, clearOwnFiles} = require('./qa-showcase.cjs');
const {chromium} = require(require.resolve('playwright', {paths: [qaRuntime()]}));

const output = process.env.OMAKASE_PAGES_QA_OUTPUT || qaOutput('pages');
const WIDTHS = [[390, 844], [768, 1024], [1440, 900], [2560, 1440]];
const PHONE = 390;
const AT_ONCE = 5;

const PAGES = [
  ['home', '/plus/home'],
  ['library', '/plus/library'],
  ['movies', '/plus/movies'],
  ['tv', '/plus/tv'],
  ['watchlist', '/plus/watchlist'],
  ['discover', '/plus/discover'],
  ['discover-movies', '/plus/discover/movies'],
  ['search', '/plus/search?q=the'],
  ['requests', '/plus/requests'],
  ['receipts', '/plus/receipts'],
  ['activity', '/plus/activity'],
  ['anime-history', '/plus/history/anime/1'],
  ['settings', '/plus/settings'],
  ['settings-profile', '/plus/settings/profile'],
  ['settings-security', '/plus/settings/security'],
  ['settings-sign-in', '/plus/auth/google/account'],
  ['settings-household', '/plus/settings/household'],
  ['settings-household-create', '/plus/settings/household/create'],
  ['household-join', '/plus/households/join'],
  ['settings-downloads', '/plus/settings/downloads'],
  ['settings-languages', '/plus/settings/languages'],
  ['settings-tracking', '/plus/settings/tracking'],
  ['settings-preferences', '/plus/settings/preferences'],
  ['settings-ai', '/plus/settings/ai'],
  ['settings-connections', '/plus/settings/connections'],
  ['settings-storage', '/plus/settings/storage'],
  ['settings-sources', '/plus/settings/sources'],
  ['settings-agents', '/plus/settings/agents'],
  ['settings-updates', '/plus/settings/updates'],
  ['settings-myanimelist', '/plus/settings/myanimelist'],
  ['setup', '/plus/setup'],
  ['onboarding-1', '/plus/onboarding?step=1'],
  ['onboarding-2', '/plus/onboarding?step=2'],
  ['onboarding-3', '/plus/onboarding?step=3'],
  ['onboarding-4', '/plus/onboarding?step=4'],
  ['health', '/plus/health/overview'],
  ['add', '/plus/add'],
  ['login', '/plus/login'],
  ['signup', '/plus/signup'],
  ['movie-title', '/plus/movies/tt15239678'],
  ['tv-title', '/plus/tv/95396'],
  ['tv-title-not-added', '/plus/tv/19885'],
  ['catalog-anime-title', '/plus/catalog/anime/21459'],
  ['anime-remove', '/plus/library/1/remove'],
  ['tv-remove', '/plus/tv/95396/remove'],
  ['movie-remove', '/plus/movies/tt15239678/remove'],
  ['bulk-cleanup', '/plus/demo/titles/bulk-cleanup'],
  ['unknown-page', '/plus/settings/no-such-page', 404],
];

/* Pages whose address holds an id the demo database hands out. */
async function titlePages(showcase) {
  const library = (await showcase.read('/plus/library')).html;
  const requests = (await showcase.read('/plus/requests')).html;
  const anime = library.match(/href="(\/plus\/library\/\d+)"/);
  if (!anime) throw new Error('The demo library links to no anime title page.');
  const found = [['anime-title', anime[1]]];
  for (const kind of ['anime', 'tv', 'movie']) {
    const link = requests.match(new RegExp(`href="(/plus/requests/${kind}/[A-Za-z0-9]+)"`));
    if (!link) throw new Error(`The demo has no ${kind} request to open.`);
    found.push([`request-${kind}`, link[1]]);
  }
  return found;
}

/* Text colour against the pixels behind it, one screen at a time. */
function visibleText() {
  const painter = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const items = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const element = node.parentElement;
    if (!node.data.trim() || !element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
    if (element.closest('.sr-only, .art-name, svg, :disabled, [aria-disabled="true"], option')) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const first = [...range.getClientRects()].find(rect => rect.width >= 3 && rect.height >= 6);
    if (!first) continue;
    // Only the part a clipping box lets through is on screen.
    let {left, top, right, bottom} = first;
    for (let up = element; up && up !== document.body; up = up.parentElement) {
      if (getComputedStyle(up).overflow === 'visible') continue;
      const edge = up.getBoundingClientRect();
      [left, top, right, bottom] = [Math.max(left, edge.left), Math.max(top, edge.top), Math.min(right, edge.right), Math.min(bottom, edge.bottom)];
    }
    const box = {left, top, width: right - left, height: bottom - top};
    if (box.width < 3 || box.height < 3) continue;
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(element === hit || element.contains(hit) || hit.contains(element))) continue;
    const style = getComputedStyle(element);
    painter.clearRect(0, 0, 1, 1);
    painter.fillStyle = style.webkitTextFillColor || style.color;
    painter.fillRect(0, 0, 1, 1);
    const [red, green, blue, alpha] = painter.getImageData(0, 0, 1, 1).data;
    let strength = alpha / 255;
    for (let up = element; up; up = up.parentElement) strength *= Number(getComputedStyle(up).opacity);
    if (strength < 0.05) continue;
    const id = element.id ? `#${element.id}` : '';
    const classes = typeof element.className === 'string' ? element.className.trim().split(/\s+/).filter(Boolean).slice(0, 3).map(c => `.${c}`).join('') : '';
    const parent = element.parentElement && element.parentElement.classList[0] ? `.${element.parentElement.classList[0]} > ` : '';
    items.push({
      element: `${parent}${element.tagName.toLowerCase()}${id}${classes}`,
      text: node.data.trim().replace(/\s+/g, ' ').slice(0, 40),
      x: box.left, y: box.top, w: box.width, h: box.height,
      colour: [red, green, blue], strength,
      large: parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontSize) >= 18.66 && Number(style.fontWeight) >= 700),
    });
  }
  return items;
}

async function measureContrast({picture, items, wide}) {
  const image = new Image();
  image.src = `data:image/png;base64,${picture}`;
  await image.decode();
  const canvas = document.createElement('canvas');
  canvas.width = image.width;
  canvas.height = image.height;
  const context = canvas.getContext('2d', {willReadFrequently: true});
  context.drawImage(image, 0, 0);
  // A phone zooms out to fit a page that is too wide, so the picture and the page differ in scale.
  const scale = image.width / wide;
  const channel = value => (value <= 10.31 ? value / 3294.6 : ((value / 255 + 0.055) / 1.055) ** 2.4);
  const light = (r, g, b) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
  return items.map(item => {
    const x = Math.max(0, Math.floor(item.x * scale));
    const y = Math.max(0, Math.floor(item.y * scale));
    const width = Math.min(canvas.width - x, Math.ceil(item.w * scale));
    const height = Math.min(canvas.height - y, Math.ceil(item.h * scale));
    if (width < 1 || height < 1) return null;
    const pixels = context.getImageData(x, y, width, height).data;
    const ratios = [];
    for (let at = 0; at < pixels.length; at += 16) {
      const behind = [pixels[at], pixels[at + 1], pixels[at + 2]];
      const drawn = item.colour.map((value, i) => value * item.strength + behind[i] * (1 - item.strength));
      const front = light(...drawn);
      const back = light(...behind);
      ratios.push((Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05));
    }
    ratios.sort((a, b) => a - b);
    // The worst tenth of what is behind the words, so one bright corner does not count.
    const ratio = ratios[Math.floor(ratios.length * 0.1)];
    const needed = item.large ? 3 : 4.5;
    return ratio < needed - 0.02 ? {element: item.element, text: item.text, detail: `${ratio.toFixed(2)}:1, needs ${needed}:1`} : null;
  }).filter(Boolean);
}

async function contrast(page, probe) {
  const faults = [];
  const height = page.viewportSize().height;
  for (let screen = 0, top = 0; screen < 6; screen += 1) {
    await page.evaluate(y => scrollTo(0, y), top);
    await page.waitForFunction(() => [...document.images].every(image => {
      const box = image.getBoundingClientRect();
      return image.complete || box.bottom < 0 || box.top > innerHeight || box.right < 0 || box.left > innerWidth || !box.width;
    }), null, {timeout: 10000});
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    const items = await page.evaluate(visibleText);
    await page.evaluate(() => {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync('*, *::before, *::after, ::placeholder { color: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; caret-color: transparent !important; text-decoration-color: transparent !important; transition: none !important; }');
      window.__qaHidden = sheet;
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    });
    const picture = (await page.screenshot()).toString('base64');
    await page.evaluate(() => { document.adoptedStyleSheets = document.adoptedStyleSheets.filter(sheet => sheet !== window.__qaHidden); });
    const wide = await page.evaluate(() => innerWidth);
    faults.push(...await probe.evaluate(measureContrast, {picture, items, wide}));
    const room = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
    if (top >= room) break;
    // Overlap the screens so words under the top bar or the phone dock get their turn.
    top = Math.min(room, top + Math.round(height * 0.7));
  }
  await page.evaluate(() => scrollTo(0, 0));
  return faults;
}

/* Everything that can be read from the page itself. */
function audit(phone) {
  const faults = [];
  const describe = element => {
    const part = node => {
      const id = node.id ? `#${node.id}` : '';
      const classes = typeof node.className === 'string' ? node.className.trim().split(/\s+/).filter(Boolean).slice(0, 3).map(c => `.${c}`).join('') : '';
      return `${node.tagName.toLowerCase()}${id}${classes}`;
    };
    const parent = element.parentElement;
    return parent && parent !== document.body ? `${part(parent)} > ${part(element)}` : part(element);
  };
  const label = element => (element.getAttribute('aria-label') || element.textContent || element.value || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const add = (kind, element, detail) => faults.push({kind, element: describe(element), text: label(element), detail});
  const shown = element => element.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) && !element.closest('.sr-only, [inert]');

  // Sideways scrolling. The body clips overflow, so lift that to see what it hides.
  const lifted = new CSSStyleSheet();
  lifted.replaceSync('html, body { overflow-x: visible !important; }');
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, lifted];
  const width = document.documentElement.clientWidth;
  const extra = document.documentElement.scrollWidth - width;
  if (extra > 1) {
    const wide = [...document.body.querySelectorAll('*')].filter(element => {
      if (element.getBoundingClientRect().right <= width + 1 || !shown(element)) return false;
      for (let up = element.parentElement; up && up !== document.body; up = up.parentElement) {
        if (getComputedStyle(up).overflowX !== 'visible') return false;
      }
      return true;
    });
    const outermost = wide.filter(element => !wide.includes(element.parentElement)).slice(0, 3);
    for (const element of outermost.length ? outermost : [document.body]) {
      add('sideways scroll', element, `page is ${extra}px wider than the screen; this reaches ${Math.round(element.getBoundingClientRect().right)}px`);
    }
  }
  document.adoptedStyleSheets = document.adoptedStyleSheets.filter(sheet => sheet !== lifted);

  // Words inside a button or a link that a clipping box cuts.
  for (const control of document.querySelectorAll('a[href], button, summary, [role="button"], [role="tab"], [role="option"]')) {
    if (!shown(control)) continue;
    const walker = document.createTreeWalker(control, NodeFilter.SHOW_TEXT);
    let cut = false;
    while (!cut && walker.nextNode()) {
      const node = walker.currentNode;
      const holder = node.parentElement;
      if (!node.data.trim() || !shown(holder) || holder.closest('.art-name, svg')) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rects = [...range.getClientRects()].filter(rect => rect.width > 0.5 && rect.height > 0.5);
      for (let box = holder; !cut && box && box !== document.body; box = box.parentElement) {
        const style = getComputedStyle(box);
        if ([style.overflowX, style.overflowY].some(value => value === 'auto' || value === 'scroll')) break;
        const clipsX = style.overflowX !== 'visible';
        const clipsY = style.overflowY !== 'visible';
        if (!clipsX && !clipsY) continue;
        const edge = box.getBoundingClientRect();
        const whole = rect => (!clipsX || (rect.left >= edge.left - 1.5 && rect.right <= edge.right + 1.5))
          && (!clipsY || (rect.top + rect.height / 2 >= edge.top && rect.top + rect.height / 2 <= edge.bottom));
        const seen = rect => rect.right > edge.left && rect.left < edge.right && rect.bottom > edge.top && rect.top < edge.bottom;
        if (rects.some(seen) && !rects.every(whole)) {
          add('text cut off', control, `"${node.data.trim().slice(0, 60)}" does not fit ${describe(box)}`);
          cut = true;
        }
      }
    }
  }

  // Press targets on a phone. A target passes if a 44px reach around its middle presses it.
  if (phone) {
    const controls = document.querySelectorAll('a[href], button, summary, select, textarea, input:not([type="hidden"]), [role="button"], [role="tab"], [role="option"], [role="switch"]');
    const big = element => {
      const box = element.getBoundingClientRect();
      return box.width >= 43.5 && box.height >= 43.5;
    };
    for (const control of controls) {
      if (!shown(control) || control.disabled || control.classList.contains('skip-link')) continue;
      // A wrapping label presses the field it holds. A tick box is also pressed by its own label.
      const tick = control.matches('input[type="checkbox"], input[type="radio"]');
      const target = (control.matches('input, select, textarea') && control.closest('label')) || (tick && control.labels[0]) || control;
      const paragraph = control.closest('p');
      if (control.tagName === 'A' && getComputedStyle(control).display === 'inline' && paragraph && paragraph.textContent.trim() !== control.textContent.trim()) continue;
      let box = target.getBoundingClientRect();
      if (box.width >= 43.5 && box.height >= 43.5) continue;
      target.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
      box = target.getBoundingClientRect();
      // A file field's own button is taller than the field and sits at its left end.
      const x = control.type === 'file' ? box.left + Math.min(22, box.width / 2) : box.left + box.width / 2;
      const y = box.top + box.height / 2;
      const reach = [];
      if (box.height < 43.5) reach.push([x, y - 21], [x, y + 21]);
      if (box.width < 43.5) reach.push([x - 21, y], [x + 21, y]);
      const pressed = reach.every(([px, py]) => {
        const hit = document.elementFromPoint(px, py);
        return hit && (target.contains(hit) || control.contains(hit));
      });
      if (pressed) continue;
      // A card's picture often links to the same page, and then the name may be small (WCAG 2.5.8, "equivalent").
      const card = control.closest('li, article, .poster');
      const twin = card && control.href && [...card.querySelectorAll('a[href]')].some(other => other !== control && other.href === control.href && big(other));
      if (!twin) add('small press target', control, `${Math.round(box.width)} by ${Math.round(box.height)}px, needs 44 by 44`);
    }
    scrollTo(0, 0);
  }

  // Text size and typeface.
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walker.nextNode()) if (walker.currentNode.data.trim()) texts.push(walker.currentNode.parentElement);
  for (const element of new Set([...texts, ...document.querySelectorAll('input:not([type="hidden"]), select, textarea')])) {
    if (!shown(element) || element.closest('svg, option')) continue;
    const style = getComputedStyle(element);
    // Fully transparent words are not drawn at all, so they have no size to read.
    if (/(rgba\(.*, 0\)|\/ 0\)|^transparent$)/.test(style.webkitTextFillColor || style.color)) continue;
    if (parseFloat(style.fontSize) < 11.95) add('text under 12px', element, style.fontSize);
    if (/mono|consolas|courier|menlo|monaco/i.test(style.fontFamily) && !element.closest('code, pre, kbd')) add('monospace font', element, style.fontFamily.slice(0, 80));
  }

  const headings = [...document.querySelectorAll('h1')].filter(heading => heading.checkVisibility());
  if (headings.length !== 1) faults.push({kind: 'main heading', element: 'h1', text: headings.map(label).join(' | '), detail: `${headings.length} h1 headings, needs exactly 1`});
  for (const image of document.querySelectorAll('img:not([alt])')) add('image without alt', image, image.getAttribute('src'));
  return faults;
}

async function checkPage(browser, probe, showcase, [name, address, expected = 200], [width, height]) {
  const phone = width === PHONE;
  const context = await browser.newContext({viewport: {width, height}, isMobile: phone, hasTouch: phone, reducedMotion: 'reduce', colorScheme: 'dark'});
  const faults = [];
  const add = (kind, element, detail, text = '') => faults.push({kind, element, detail, text});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    const unexpected = url => url.replace(showcase.base, '');
    page.on('pageerror', error => add('page error', 'script', error.message));
    page.on('console', message => {
      if (message.type() !== 'error') return;
      // The browser logs the unknown page's own 404 as an error.
      if (expected === 404 && /status of 404/.test(message.text())) return;
      add('console error', unexpected(message.location().url || ''), message.text().slice(0, 200));
    });
    page.on('requestfailed', request => {
      const reason = request.failure()?.errorText || '';
      if (reason !== 'net::ERR_ABORTED') add('failed request', unexpected(request.url()), reason);
    });
    page.on('response', response => {
      const own = response.request().isNavigationRequest() && response.status() === expected;
      if (response.status() >= 400 && !own) add('failed request', unexpected(response.url()), `HTTP ${response.status()}`);
    });
    const answer = await page.goto(showcase.base + address, {waitUntil: 'load'});
    await page.waitForLoadState('networkidle');
    if (answer.status() !== expected) add('page status', address, `HTTP ${answer.status()}, expected ${expected}`);
    // A server error leaves a bare text answer with nothing to lay out.
    if (answer.status() < 500) {
      faults.push(...await contrast(page, probe).then(found => found.map(fault => ({kind: 'low contrast', ...fault}))));
      faults.push(...await page.evaluate(audit, phone));
    }
    if (faults.length) {
      const picture = path.join(output, `${name}-${width}.png`);
      await page.screenshot({path: picture, fullPage: true});
      for (const fault of faults) fault.screenshot = picture;
    }
  } finally {
    await context.close();
  }
  return faults.map(fault => ({...fault, page: address, width}));
}

/* Windows now and then refuses a new connection under this many page loads. The page then
   lacks a style sheet or a script, which says nothing about the app: load it again. */
async function checkLoadedPage(...job) {
  for (let turn = 1; ; turn++) {
    const faults = await checkPage(...job);
    if (turn === 3 || !faults.some(fault => fault.detail.includes('ERR_NO_BUFFER_SPACE'))) return faults;
    await new Promise(resolve => setTimeout(resolve, 2000 * turn));
  }
}

/* One entry per fault, however many pages, widths and cards show it. */
function report(faults) {
  const grouped = new Map();
  for (const fault of faults) {
    const element = fault.element.replace(/#[\w-]+/g, '');
    const words = fault.kind === 'low contrast' || fault.kind === 'text cut off' ? fault.text : '';
    const key = `${fault.kind}|${element}|${words}`;
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key).push(fault);
  }
  return [...grouped.values()].sort((a, b) => a[0].kind.localeCompare(b[0].kind) || b.length - a.length).map(found => {
    const [first] = found;
    const texts = [...new Set(found.map(fault => fault.text).filter(Boolean))];
    const where = [...new Set(found.map(fault => `${fault.page} @${fault.width}`))];
    const list = (items, shown) => items.slice(0, shown).join(', ') + (items.length > shown ? ` and ${items.length - shown} more` : '');
    return `[${first.kind}] ${first.element.replace(/#[\w-]+/g, '')}${texts.length ? ` ${list(texts.map(text => `"${text}"`), 2)}` : ''}\n    ${first.detail}\n    on ${list(where, 4)}\n    screenshot ${first.screenshot}`;
  });
}

async function main() {
  const started = Date.now();
  fs.mkdirSync(output, {recursive: true});
  clearOwnFiles(output);
  const wanted = process.argv.slice(2);
  const showcase = await startShowcase();
  let browser;
  try {
    const pages = [...PAGES, ...await titlePages(showcase)]
      .filter(([name, address]) => !wanted.length || wanted.some(word => name === word || address === word));
    if (!pages.length) throw new Error(`No page matches ${wanted.join(', ')}.`);
    browser = await chromium.launch(qaBrowser());
    const jobs = pages.flatMap(page => WIDTHS.map(size => [page, size]));
    const faults = [];
    let next = 0;
    await Promise.all(Array.from({length: AT_ONCE}, async () => {
      const reader = await browser.newContext();
      const probe = await reader.newPage();
      while (next < jobs.length) {
        const [page, size] = jobs[next++];
        try {
          faults.push(...await checkLoadedPage(browser, probe, showcase, page, size));
        } catch (error) {
          faults.push({kind: 'check could not finish', element: page[0], text: '', detail: error.message.split('\n')[0], page: page[1], width: size[0]});
        }
      }
      await reader.close();
    }));
    const lines = report(faults);
    fs.writeFileSync(path.join(output, 'report.json'), JSON.stringify({pages: pages.length, widths: WIDTHS.map(size => size[0]), faults}, null, 2));
    const summary = `${pages.length} pages at ${WIDTHS.length} widths in ${Math.round((Date.now() - started) / 1000)}s`;
    if (lines.length) {
      console.log(lines.join('\n'));
      console.log(`\nFAILED: ${lines.length} faults (${faults.length} places), ${summary}. Details in ${path.join(output, 'report.json')}`);
      process.exitCode = 1;
    } else {
      console.log(`PASSED: ${summary}.`);
    }
  } finally {
    if (browser) await browser.close();
    await showcase.stop();
  }
}

main().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
