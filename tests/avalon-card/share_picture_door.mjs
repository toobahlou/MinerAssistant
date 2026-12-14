// Node 24. Run alone on the box. --native checks Chromium's native clipboard.
// If headless writes to the Windows clipboard, stop native testing after the first write.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const repo = fileURLToPath(new URL('../../', import.meta.url));
const card = 'www/avalon-card/avalon-card.js';
const base = execFileSync('git', ['show', '37d021d:' + card], { cwd: repo });
const tip = process.argv.includes('--previous')
  ? execFileSync('git', ['show', '44f1bfe:' + card], { cwd: repo })
  : await readFile(join(repo, card));
const fixtures = await readFile(new URL('fixtures.js', import.meta.url));
const native = process.argv.includes('--native');
const fallback = 'To add the picture: right-click it, choose Copy image, then paste it into your post.';
const copyHint = 'Post to X copies the picture and opens X with the text in. Press Ctrl+V in the post to add the picture.';
const host = 'avalon-share.test';

const harness = (revision) => '<!doctype html><meta charset="utf-8">' +
  '<style>avalon-card{display:block;width:600px}</style><body><script src="/fixtures.js"></script>' +
  '<script src="/' + revision + '.js"></script><script>' + mount.toString() + ';mount()</script>';

function mount() {
  const el = document.createElement('avalon-card');
  window.unhandled = [];
  window.addEventListener('unhandledrejection', (event) => unhandled.push(String(event.reason)));
  document.body.append(el);
  el.setConfig({});
  const input = AVALON_FIXTURES.fixtures.cloudy.input;
  el._last = new Date(2026, 11, 11, 16).getTime();
  el._draw(AvalonCard.buildModel(input), input);
  window.$ = (selector) => el.shadowRoot.querySelector(selector);
  window.nativeClipboard = navigator.clipboard;
  if (!nativeClipboard) return;
  window.writes = [];
  window.mode = 'hold';
  const write = nativeClipboard.write.bind(nativeClipboard);
  navigator.clipboard.write = (items) => {
    writes.push(items);
    if (mode === 'throw') throw new Error('Copy refused synchronously');
    if (mode === 'reject') return Promise.reject(new Error('Copy refused'));
    if (mode === 'native') return write(items);
    return new Promise((resolve, reject) => {
      window.releaseWrite = resolve;
      window.rejectWrite = reject;
    });
  };
  navigator.clipboard.writeText = async (text) => { window.writtenText = text; };
  document.execCommand = () => { window.usedLegacyCopy = true; return false; };
  window.pictureMatch = async (blob) => {
    const pic = $('.pic');
    await pic.decode();
    const copied = await createImageBitmap(blob);
    if (blob.type !== 'image/png' || copied.width !== 1200 || copied.height !== 675) return false;
    const canvas = document.createElement('canvas');
    canvas.width = 1200;
    canvas.height = 675;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(pic, 0, 0);
    const expected = ctx.getImageData(0, 0, 1200, 675).data;
    ctx.clearRect(0, 0, 1200, 675);
    ctx.drawImage(copied, 0, 0);
    copied.close();
    return ctx.getImageData(0, 0, 1200, 675).data.every((value, i) => value === expected[i]);
  };
}

async function until(probe, name) {
  const deadline = Date.now() + 8000;
  do {
    const value = await probe();
    if (value) return value;
    await sleep(40);
  } while (Date.now() < deadline);
  throw new Error('Timed out waiting for ' + name);
}

async function connect(url) {
  const ws = new WebSocket(url);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });
  let id = 0;
  const pending = new Map();
  ws.addEventListener('message', ({ data }) => {
    const result = JSON.parse(data);
    pending.get(result.id)?.(result);
  });
  function send(method, params = {}) {
    const key = ++id;
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        pending.delete(key);
        reject(new Error('CDP timed out: ' + method));
      }, 10000);
      pending.set(key, (reply) => {
        clearTimeout(timeout);
        pending.delete(key);
        if (reply.error) reject(new Error(JSON.stringify(reply.error)));
        else resolve(reply.result);
      });
      ws.send(JSON.stringify({ id: key, method, params }));
    });
  }
  return { send, close: () => ws.close() };
}

const server = createServer((req, res) => {
  const route = new URL(req.url, 'http://' + host).pathname;
  if (route === '/base' || route === '/tip') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=UTF-8' }).end(harness(route.slice(1)));
    return;
  }
  const script = { '/base.js': base, '/tip.js': tip, '/fixtures.js': fixtures }[route];
  if (script) res.writeHead(200, { 'Content-Type': 'text/javascript; charset=UTF-8' }).end(script);
  else res.writeHead(404).end();
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const port = server.address().port;
const origin = 'http://' + host + ':' + port;

async function withChrome(secure, run) {
  const profile = await mkdtemp(join(tmpdir(), 'avalon-share-picture-'));
  const exe = process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const flags = [
    '--headless=new', '--user-data-dir=' + profile, '--remote-debugging-port=0',
    '--no-first-run', '--disable-background-networking', '--no-proxy-server', '--window-size=900,1100',
    '--host-resolver-rules=MAP ' + host + ' 127.0.0.1,MAP x.com 127.0.0.1,EXCLUDE localhost',
  ];
  if (secure) flags.push('--unsafely-treat-insecure-origin-as-secure=' + origin);
  const child = spawn(exe, [...flags, 'about:blank'], { stdio: 'ignore', windowsHide: true });
  const exited = new Promise((resolve) => {
    child.once('error', resolve);
    child.once('exit', resolve);
  });
  let browser, page;
  try {
    const endpoint = await until(async () => {
      if (!child.pid || child.exitCode !== null) throw new Error('Chrome failed to start');
      const setting = await readFile(join(profile, 'DevToolsActivePort'), 'utf8').catch(() => '');
      return setting.match(/^(\d+)\r?\n(\/devtools\/browser\/[^\s]+)/);
    }, 'Chrome profile');
    const local = '127.0.0.1:' + endpoint[1];
    browser = await connect('ws://' + local + endpoint[2]);
    const pages = async () => (await (await fetch('http://' + local + '/json/list')).json())
      .filter((target) => target.type === 'page');
    const [main] = await pages();
    page = await connect(main.webSocketDebuggerUrl);
    const evaluate = async (expression) => {
      const reply = await page.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description || reply.exceptionDetails.text);
      return reply.result.value;
    };
    const click = async (selector) => {
      const point = await evaluate('(() => { const r = $(' + JSON.stringify(selector) +
        ').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()');
      const mouse = { ...point, button: 'left', clickCount: 1 };
      await page.send('Input.dispatchMouseEvent', { ...mouse, type: 'mousePressed', buttons: 1 });
      await page.send('Input.dispatchMouseEvent', { ...mouse, type: 'mouseReleased', buttons: 0 });
    };
    const popups = async () => (await pages()).filter((target) => target.id !== main.id);
    const closePopups = async () => {
      for (const target of await popups()) await browser.send('Target.closeTarget', { targetId: target.id });
      await until(async () => (await popups()).length === 0, 'post tab to close');
      await browser.send('Target.activateTarget', { targetId: main.id });
    };
    const load = async (revision) => {
      const url = origin + '/' + revision;
      await page.send('Page.navigate', { url });
      await until(() => evaluate('location.href === ' + JSON.stringify(url) + ' && typeof $ === "function"'), revision);
      assert.equal(await evaluate('isSecureContext'), secure);
    };
    await run({ evaluate, click, popups, closePopups, load, browser });
  } finally {
    page?.close();
    if (browser) {
      await browser.send('Browser.close').catch(() => {});
      browser.close();
    }
    await Promise.race([exited, sleep(3000, undefined, { ref: false })]);
    if (child.pid && child.exitCode === null) {
      if (process.platform === 'win32') execFileSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
      else child.kill();
      await exited;
    }
    await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}

const share = '[data-act="share"]';
const week = '[data-act="week"]';
const today = '[data-act="today"]';
const pngReady = '$(".pic").src.startsWith("data:image/png;base64,")';
const hint = '$(".hint").textContent';
const post = '.primary';
const link = '$(".primary").href';
const message = '$(".msg").textContent';
const recoveryLink = '$(".msg a")';
let broken = false;

async function check(revision, label, expected, fn) {
  try {
    assert.equal(await fn(), expected);
    console.log(revision, expected ? 'PASS' : 'EXPECTED FAIL', label);
  } catch (error) {
    broken = true;
    console.error(revision, 'FAIL', label, error.message);
  }
}

async function hasOnePost(ui, url) {
  const posted = await until(async () => {
    const targets = await ui.popups();
    return targets.find((target) => target.url === url);
  }, 'posted URL');
  // The loopback navigation can move to Chrome's error page after we see the intent URL.
  const tabs = await ui.popups();
  return tabs.length === 1 && tabs[0].id === posted.id;
}

async function secureDoors(ui, revision) {
  const { evaluate, click, popups, closePopups, load } = ui;
  await load(revision);
  const tipRun = revision === 'tip';
  console.log(revision, 'secure context:', await evaluate('isSecureContext'));
  const pendingAndSwitched = await evaluate('(() => { $(' + JSON.stringify(share) +
    ').click(); const before = ' + hint + '; $(' + JSON.stringify(week) +
    ').click(); return [before, ' + hint + ', $(".primary").hasAttribute("data-act")]; })()');
  assert.deepEqual(pendingAndSwitched, [fallback, fallback, false]);
  await until(() => evaluate(pngReady), 'week PNG after switching while Today was pending');

  for (const [selector, name] of [[week, 'This week'], [today, 'Today']]) {
    await click(selector);
    await until(() => evaluate(pngReady), name + ' PNG');
    const url = await evaluate(link);
    assert.ok(new URL(url).searchParams.get('text').startsWith(name));
    const preWrites = await evaluate('writes.length');
    await click(post);
    if (tipRun) await click(post);
    const beforeRelease = (await popups()).length;
    const writes = await evaluate('writes.length');
    const copied = writes > preWrites && await evaluate(
      'writes.at(-1)[0].getType("image/png").then(pictureMatch)');
    await evaluate('window.releaseWrite?.()');
    const oneTab = await hasOnePost(ui, url);
    await check(revision, name + ' copies matching 1200x675 pixels before opening one tab', tipRun,
      async () => copied && writes === preWrites + 1 && beforeRelease === 0 && oneTab &&
        await evaluate(hint) === copyHint);
    assert.ok(oneTab);
    await closePopups();
  }

  for (const failure of ['reject', 'throw']) {
    await evaluate('window.mode = ' + JSON.stringify(failure));
    const url = await evaluate(link);
    await click(post);
    const oneTab = await hasOnePost(ui, url);
    assert.ok(oneTab);
    await check(revision, failure + ' opens the text URL and shows right-click instructions', tipRun,
      async () => (await evaluate(message)).includes(fallback));
    await closePopups();
  }

  await click('[data-act="copy"]');
  await check(revision, 'Copy text uses the secure clipboard path and retains the summary', true,
    () => evaluate('writtenText === $(".txt").value && !window.usedLegacyCopy && $("[data-act=copy]").textContent === "Copied"'));

  await load(revision);
  await evaluate('HTMLCanvasElement.prototype.toDataURL = () => { window.canvasRefused = true; throw new Error("canvas refused"); }');
  await click(share);
  await until(() => evaluate('window.canvasRefused'), 'SVG fallback');
  await check(revision, 'SVG fallback keeps the plain link and original hint', true,
    () => evaluate('!(' + pngReady + ') && !$(".primary").hasAttribute("data-act") && ' + hint + ' === ' + JSON.stringify(fallback)));
}

async function pendingDoors(ui) {
  const { evaluate, click, popups, closePopups, load } = ui;
  for (const [selector, name] of [[week, 'period switch'], ['[data-act="back"]', 'Back']]) {
    await load('tip');
    await click(share);
    await until(() => evaluate(pngReady), 'Today PNG');
    const url = await evaluate(link);
    await click(post);
    await until(() => evaluate('writes.length === 1'), 'held write');
    assert.equal(await evaluate('writes[0][0].getType("image/png").then(pictureMatch)'), true);
    await click(selector);
    assert.equal((await popups()).length, 0);
    // Reject after the repaint so the failure path must find the current view.
    await evaluate('rejectWrite(new Error("Copy refused after ' + name + '"))');
    assert.ok(await hasOnePost(ui, url));
    await closePopups();
    await check('tip', 'original Today PNG and URL survive ' + name, true,
      () => evaluate(name === 'Back'
        ? '!$(".msg") && !!$("[data-act=share]") && unhandled.length === 0'
        : message + '.includes("Select Today first.") && ' + recoveryLink +
          '?.href === ' + JSON.stringify(url) + ' && unhandled.length === 0'));
    if (name === 'period switch') {
      await click(today);
      await check('tip', 'failure feedback survives switching back to Today', true,
        () => evaluate(message + '.includes("Could not copy the Today picture.") && !' +
          message + '.includes("Select Today first.") && ' + recoveryLink + '?.href === ' + JSON.stringify(url)));
    }
  }

  await load('tip');
  await click(share);
  await until(() => evaluate(pngReady), 'Today PNG');
  const url = await evaluate(link);
  // A blocked popup can return null, just like a successful noopener popup.
  await evaluate('window.opens = []; window.open = (url) => { opens.push(url); return null; }');
  await click(post);
  await check('tip', 'timeout exposes a working original text link after a blocked popup', true, async () => {
    await until(() => evaluate('!!' + recoveryLink), 'timeout recovery link');
    assert.deepEqual(await evaluate('opens'), [url]);
    const href = await evaluate(recoveryLink + '.href');
    await click('.msg a');
    const followed = await hasOnePost(ui, url);
    await closePopups();
    return href === url && followed;
  });
  await click(week);
  await until(() => evaluate(pngReady), 'This week PNG');
  const weekUrl = await evaluate(link);
  await check('tip', 'late settlement opens no tab and a new press can post This week', true, async () => {
    const beforeRetry = await evaluate('opens');
    await evaluate('window.mode = "reject"');
    await click(post);
    const afterRetry = await evaluate('opens');
    await evaluate('releaseWrite()');
    const afterLate = await evaluate('opens');
    assert.deepEqual(afterRetry, [...beforeRetry, weekUrl]);
    assert.deepEqual(afterLate, afterRetry);
    return true;
  });
}

function clipboardSequence() {
  if (process.platform !== 'win32') return null;
  return execFileSync('powershell.exe', ['-NoProfile', '-Command',
    'Add-Type -Name ClipboardProbe -Namespace Avalon -MemberDefinition ' +
    '\'[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();\'; ' +
    '[Avalon.ClipboardProbe]::GetClipboardSequenceNumber()'], { encoding: 'utf8' }).trim();
}

try {
  await withChrome(false, async (ui) => {
    const snapshots = [];
    for (const revision of ['base', 'tip']) {
      await ui.load(revision);
      console.log(revision, 'secure context:', await ui.evaluate('isSecureContext'));
      await ui.click(share);
      const todayPng = await until(() => ui.evaluate(pngReady), 'Today PNG');
      assert.ok(todayPng);
      const first = await ui.evaluate('$(".pic").getRootNode().innerHTML');
      await ui.click(week);
      await until(() => ui.evaluate(pngReady), 'week PNG');
      snapshots.push([first, await ui.evaluate('$(".pic").getRootNode().innerHTML')]);
      const url = await ui.evaluate(link);
      await ui.click(post);
      assert.ok(await hasOnePost(ui, url));
      await ui.closePopups();
    }
    assert.deepEqual(snapshots[1], snapshots[0]);
    console.log('base and tip PASS without flag: byte-identical Today and This week markup, plain link opens one tab');
  });

  await withChrome(true, async (ui) => {
    if (native) {
      await ui.browser.send('Browser.grantPermissions', { origin, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
      await ui.load('tip');
      await ui.click(share);
      await ui.evaluate('window.mode = "native"');
      for (const [selector, name] of [[today, 'Today'], [week, 'This week']]) {
        await ui.click(selector);
        await until(() => ui.evaluate(pngReady), name + ' PNG');
        const before = clipboardSequence();
        const url = await ui.evaluate(link);
        await ui.click(post);
        assert.ok(await hasOnePost(ui, url));
        await ui.closePopups();
        const after = clipboardSequence();
        console.log('Windows clipboard sequence changed:', before === null ? 'unknown' : before !== after);
        assert.equal(await ui.evaluate(message), '');
        assert.equal(await ui.evaluate(
          'navigator.clipboard.read().then(items => items[0].getType("image/png")).then(pictureMatch)'), true);
        console.log('tip PASS native clipboard readback matched ' + name + ' pixels');
        if (before === null || before !== after) break;
      }
    }
    await secureDoors(ui, 'base');
    await secureDoors(ui, 'tip');
    await pendingDoors(ui);
  });
} finally {
  await new Promise((resolve) => server.close(resolve));
}
if (broken) process.exitCode = 1;
