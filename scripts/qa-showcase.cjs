/* Starts the read-only demo server with generated pictures for the browser checks.

   Each check gets its own server on a free loopback port, with its own temporary
   folder for the pictures and the server's throwaway database. Stopping the server
   removes both. The demo refuses inherited OMAKASE_* settings, so none are passed on. */
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {qaPython} = require('./qa-environment.cjs');

const root = path.resolve(__dirname, '..');

function cleanEnvironment(temporary) {
  const kept = Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith('OMAKASE_'));
  return {...Object.fromEntries(kept), PYTHONIOENCODING: 'utf-8', TMP: temporary, TEMP: temporary, TMPDIR: temporary};
}

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const {port} = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

/* libraryState: 'personal' (one library) or 'multiple'. unknownTotal: the id of an anime
   whose episode total the demo should not know. */
async function startShowcase({libraryState = 'personal', unknownTotal = 0} = {}) {
  const python = qaPython();
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'omakase-showcase-qa-'));
  const env = cleanEnvironment(work);
  execFileSync(python, ['scripts/showcase_art.py', '--out', work], {cwd: root, env, stdio: 'pipe'});
  const manifest = path.join(work, 'manifest.json');
  const catalog = JSON.parse(fs.readFileSync(manifest, 'utf8'));
  if (unknownTotal) {
    catalog.anime.find(row => row.anilist_id === unknownTotal).episodes = null;
    fs.writeFileSync(manifest, JSON.stringify(catalog));
  }
  const port = await freePort();
  const server = spawn(python, ['scripts/showcase_preview.py',
    '--manifest', manifest, '--art-dir', path.join(work, 'art'),
    '--port', String(port), '--library-state', libraryState,
  ], {cwd: root, env, stdio: ['ignore', 'pipe', 'pipe']});

  let output = '';
  const keep = chunk => { output = (output + chunk).slice(-8000); };
  server.stdout.on('data', keep);
  server.stderr.on('data', keep);
  let ended = false;
  const exited = new Promise(resolve => {
    server.once('exit', () => { ended = true; resolve(); });
    server.once('error', error => { keep(String(error)); ended = true; resolve(); });
  });
  const killNow = () => { if (!ended) server.kill(); };
  process.once('exit', killNow);
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => { killNow(); process.exit(1); });

  async function stop() {
    killNow();
    await exited;
    process.removeListener('exit', killNow);
    fs.rmSync(work, {recursive: true, force: true, maxRetries: 20, retryDelay: 100});
  }

  const base = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 60000;
  for (;;) {
    if (ended) {
      await stop();
      throw new Error(`The demo server stopped while starting.\n${output}`);
    }
    try {
      const answer = await fetch(`${base}/plus/home`, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
      if (answer.status < 500) break;
    } catch { /* not listening yet */ }
    if (Date.now() > deadline) {
      await stop();
      throw new Error(`The demo server did not answer within a minute.\n${output}`);
    }
    await new Promise(resolve => setTimeout(resolve, 100));
  }

  let cookie = '';
  /* Read a page's HTML outside the browser, to find the ids the demo gave its titles. */
  async function read(address) {
    let answer = await fetch(base + address, {redirect: 'manual', headers: {cookie, accept: 'text/html'}});
    const set = answer.headers.get('set-cookie');
    if (set) {
      cookie = set.split(';')[0];
      answer = await fetch(base + address, {redirect: 'manual', headers: {cookie, accept: 'text/html'}});
    }
    return {status: answer.status, html: await answer.text()};
  }

  return {base, catalog, read, stop, log: () => output};
}

/* Screenshots and the report of an earlier run, so a stale one is never read as new. */
function clearOwnFiles(folder) {
  for (const name of fs.readdirSync(folder)) {
    if (name === 'report.json' || name.endsWith('.png')) fs.rmSync(path.join(folder, name), {force: true});
  }
}

module.exports = {startShowcase, clearOwnFiles};
