// Uses local browser dependencies. See ../deploy/README.md for commands.
import assert from 'node:assert/strict';
import { execFile, execFileSync } from 'node:child_process';
import { createDecipheriv, createECDH, hkdfSync, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const require = createRequire(import.meta.url);
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const route = '/wisp/';
const api = route + 'api/plugins/wisp-core/';
const workerPath = route + 'wisp-service-worker.js';
const browserRoot = process.env.WISP_PLAYWRIGHT_ROOT;
const reactRoot = process.env.WISP_TEST_REACT_ROOT ?? browserRoot;
const dependency = (name, at) => require.resolve(name, at ? {paths: [at]} : undefined);

const sdk = `
import React from 'react';
const h = React.createElement;
const atom = value => ({get:()=>value});
export const TRANSCRIPT_DIRECTIVE_AREA = 'transcript.directives';
export const host = {state:{profile:atom('fixture')},openSession:()=>{}};
export const useValue = state => state.get();
export const gatewayActivationEpoch = () => 1;
export const useGatewayActivationEpoch = gatewayActivationEpoch;
export const Button = ({variant, size, ...props}) => h('button',{type:'button',...props});
const state = React.createContext(null);
export const Popover = ({children,...props}) => h(state.Provider,{value:props},children);
export const PopoverTrigger = ({children}) => {
  const {open,onOpenChange} = React.useContext(state);
  return React.cloneElement(children,{onClick:()=>onOpenChange(!open)});
};
export const PopoverContent = ({align,...props}) => h('section',{role:'dialog',...props});
`;

async function fixtureDist(temporary) {
  const source = join(temporary, 'source');
  const dist = join(temporary, 'dist');
  const assets = join(source, 'assets');
  const plugin = join(root, 'extensions/core/desktop/plugin.js');
  const esbuild = require(dependency('esbuild', process.env.WISP_TEST_ESBUILD_ROOT ?? reactRoot));
  const bundle = await esbuild.build({bundle: true, write: false, format: 'iife',
    define: {'process.env.NODE_ENV': '"production"'},
    stdin: {resolveDir: dirname(plugin), contents: `
      import {createRoot} from 'react-dom/client';
      import plugin from ${JSON.stringify(plugin.replaceAll('\\', '/'))};
      const contributions = [];
      plugin.register({register(item) {contributions.push(item);}, async rest(path, {method='GET', body}={}) {
        const response = await fetch(${JSON.stringify(api.slice(0, -1))}+path, {method,
          headers: body ? {'Content-Type':'application/json'} : {}, body: body && JSON.stringify(body)});
        if (!response.ok) throw new Error('Unexpected fixture status');
        return response.json();
      }});
      createRoot(document.querySelector('#root')).render(contributions.find(item=>item.id==='case-notices').render());
    `},
    plugins: [{name: 'fixture-sdk', setup(builder) {
      builder.onResolve({filter: /^@hermes\/plugin-sdk$/}, () => ({path: 'sdk', namespace: 'fixture'}));
      builder.onLoad({filter: /.*/, namespace: 'fixture'}, () => ({contents: sdk}));
      builder.onResolve({filter: /^react(?:-dom)?(?:\/.*)?$/}, args => ({path: dependency(args.path, reactRoot)}));
    }}],
  });
  await mkdir(assets, {recursive: true});
  await writeFile(join(source, 'index.html'), '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>Wisp fixture</title></head><body><div id="root"></div><script src="./assets/bundle.js"></script></body></html>');
  await writeFile(join(assets, 'bundle.js'), bundle.outputFiles[0].contents);
  execFileSync(process.env.WISP_TEST_PYTHON ?? 'python3', ['-B', join(root, 'build-pwa.py'), '--source', source, '--output', dist]);
  return dist;
}

function openEnvelope(encoded, receiver, auth) {
  const wire = Buffer.from(encoded, 'base64');
  assert.equal(wire.readUInt32BE(16), 4096);
  assert.equal(wire[20], 65);
  const salt = wire.subarray(0, 16);
  const sender = wire.subarray(21, 86);
  const info = Buffer.concat([Buffer.from('WebPush: info\0'), receiver.getPublicKey(), sender]);
  const ikm = hkdfSync('sha256', receiver.computeSecret(sender), auth, info, 32);
  const key = hkdfSync('sha256', ikm, salt, Buffer.from('Content-Encoding: aes128gcm\0'), 16);
  const nonce = hkdfSync('sha256', ikm, salt, Buffer.from('Content-Encoding: nonce\0'), 12);
  const decrypt = createDecipheriv('aes-128-gcm', key, nonce);
  decrypt.setAuthTag(wire.subarray(-16));
  const clear = Buffer.concat([decrypt.update(wire.subarray(86, -16)), decrypt.final()]);
  assert.equal(clear.at(-1), 2);
  return JSON.parse(clear.subarray(0, -1));
}

async function serve(dist, temporary) {
  const assets = new Map(await Promise.all([
    ['index.html', 'text/html; charset=utf-8'], ['assets/bundle.js', 'text/javascript'],
    ['wisp-service-worker.js', 'text/javascript'], ['assets/wisp-manifest.webmanifest', 'application/manifest+json'],
    ...[180, 192, 512].map(size => [`assets/wisp-icon-${size}.png`, 'image/png']),
  ].map(async ([path, type]) => [route + (path === 'index.html' ? '' : path), [type, await readFile(join(dist, path))]])));
  const gateway = (operation, body = null) => JSON.parse(execFileSync(
    process.env.WISP_TEST_CORE_PYTHON ?? process.env.WISP_TEST_PYTHON ?? 'python3',
    ['-B', join(root, 'tests/case_push_gateway_fixture.py'), temporary, operation],
    {input: JSON.stringify(body), timeout: 8000, stdio: ['pipe', 'pipe', 'pipe']}
  ));
  const methods = [];
  const server = createServer(async (request, response) => {
    const path = new URL(request.url, 'http://loopback').pathname;
    const file = assets.get(path);
    if (file) {
      response.writeHead(200, {'Content-Type': file[0]}).end(file[1]);
      return;
    }
    if (path === '/') {
      response.writeHead(200, {'Content-Type': 'text/html'}).end('<!doctype html><title>Outside Wisp</title>');
      return;
    }
    let answer;
    try {
      if (path === api + 'case-push') answer = gateway('public-key');
      else if (path === api + 'case-notifications') answer = gateway('notices');
      else if (path === api + 'case-push/subscription') {
        const body = [];
        for await (const part of request) body.push(part);
        answer = gateway(request.method, JSON.parse(Buffer.concat(body)));
        methods.push(request.method);
      }
    } catch {
      response.writeHead(500).end('Case fixture request failed');
      return;
    }
    if (answer) response.writeHead(200, {'Content-Type': 'application/json'}).end(JSON.stringify(answer));
    else response.writeHead(404).end();
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return {server, gateway, methods, origin: `http://127.0.0.1:${server.address().port}`};
}

function restrictNetwork(context, origin) {
  return context.route('**/*', request => new URL(request.request().url()).origin === origin ? request.continue() : request.abort());
}

function manifest(page) {
  return page.evaluate(async () => {
    const href = document.querySelector('link[rel=manifest]').href;
    const response = await fetch(href);
    if (!response.ok) throw new Error('Manifest is unavailable');
    const value = await response.json();
    const start = new URL(value.start_url, href);
    return {display: value.display, start: start.pathname, scope: new URL(value.scope, href).pathname,
      id: new URL(value.id ?? start.href, start.origin).href};
  });
}

async function verifyChrome(temporary, env, {origin, methods, gateway}) {
  const {chromium} = require(dependency('playwright', browserRoot));
  const receiver = createECDH('prime256v1');
  const subscriberKeys = {p256dh: receiver.generateKeys().toString('base64url')};
  const auth = randomBytes(16);
  subscriberKeys.auth = auth.toString('base64url');
  const executablePath = process.env.WISP_CHROME ?? chromium.executablePath();
  const context = await chromium.launchPersistentContext(join(temporary, 'chrome-profile'), {env, executablePath,
    args: ['--disable-background-networking', '--disable-component-update'], permissions: ['notifications']});
  let installed;
  let protocol;
  try {
    await restrictNetwork(context, origin);
    await context.addInitScript(keys => {
      window.fixtureSubscribed = 0;
      let active;
      PushManager.prototype.getSubscription = async () => active ?? null;
      PushManager.prototype.subscribe = async options => {
        if (!navigator.userActivation.isActive || !options.userVisibleOnly || options.applicationServerKey.length !== 65) {
          throw new Error('Subscription did not originate from the opt-in click');
        }
        window.fixtureSubscribed++;
        active = {endpoint: 'https://web.push.apple.com/synthetic-token', options,
          toJSON() { return {endpoint: this.endpoint, keys}; },
          async unsubscribe() { active = null; return true; }};
        return active;
      };
    }, subscriberKeys);
    const installer = context.pages()[0];
    protocol = await context.newCDPSession(installer);
    const registrations = new Map();
    protocol.on('ServiceWorker.workerRegistrationUpdated', ({registrations: updates}) => {
      for (const {scopeURL, registrationId} of updates) registrations.set(scopeURL, registrationId);
    });
    await protocol.send('ServiceWorker.enable');
    await installer.goto(origin + route);
    const {id, ...metadata} = await manifest(installer);
    assert.deepEqual(metadata, {display: 'standalone', start: route, scope: route});
    const {parsed} = await protocol.send('Page.getAppManifest');
    assert.equal(parsed.scope, origin + route);
    assert.deepEqual((await protocol.send('Page.getInstallabilityErrors')).installabilityErrors, []);
    await protocol.send('PWA.install', {manifestId: id, installUrlOrBundleUrl: origin + route});
    installed = id;
    await protocol.send('PWA.changeAppUserSettings', {manifestId: installed, displayMode: 'standalone'});
    const newPage = context.waitForEvent('page', {timeout: 10000});
    const {targetId} = await protocol.send('PWA.launch', {manifestId: installed});
    assert.ok(targetId);
    const app = await newPage;
    app.setDefaultTimeout(10000);
    await app.waitForURL(origin + route);
    await app.waitForFunction(() => matchMedia('(display-mode: standalone)').matches);
    await app.getByRole('button', {name: '案件通知'}).click();
    const enable = app.getByRole('button', {name: '開啟此裝置通知'});
    await app.waitForFunction(path => new URL(navigator.serviceWorker.controller?.scriptURL ?? location.href).pathname === path, workerPath);
    assert.equal(await app.evaluate(() => window.fixtureSubscribed), 0);
    assert.deepEqual(methods, []);
    await enable.click();
    const disable = app.getByRole('button', {name: '關閉此裝置通知'});
    await disable.waitFor();
    assert.equal(await app.evaluate(() => window.fixtureSubscribed), 1);
    assert.deepEqual(methods, ['PUT']);
    const scope = await app.evaluate(async () => (await navigator.serviceWorker.ready).scope);
    assert.equal(scope, origin + route);

    const worker = context.serviceWorkers().find(candidate => candidate.url() === origin + workerPath);
    assert.ok(worker);
    // Count completed effects without replacing the browser's notification implementation.
    await worker.evaluate(() => {
      const prototype = ServiceWorkerRegistration.prototype;
      const show = prototype.showNotification;
      self.fixtureNotifications = 0;
      prototype.showNotification = async function (...args) {
        await show.apply(this, args);
        self.fixtureNotifications++;
      };
    });
    const {wire, topic: tag, state} = gateway('publish');
    assert.equal(state, 'ACTION_REQUIRED_USER');
    const notice = openEnvelope(wire, receiver, auth);
    assert.match(tag, /^[A-Za-z0-9_-]{32}$/);
    assert.deepEqual(notice, {id: tag});
    assert.deepEqual(gateway('poll-after-reopen'), {attempted: 0});
    const registrationId = registrations.get(scope);
    assert.ok(registrationId);
    for (const expected of [1, 2]) {
      await protocol.send('ServiceWorker.deliverPushMessage', {origin, registrationId,
        data: JSON.stringify(expected === 1 ? notice : {...notice, body: 'Synthetic private content'})});
      const deadline = Date.now() + 5000;
      while (await worker.evaluate(() => self.fixtureNotifications) !== expected) {
        assert.ok(Date.now() < deadline, 'Service worker did not finish handling the synthetic push');
        await new Promise(done => setTimeout(done, 30));
      }
    }
    const notifications = await app.evaluate(async () => {
      const registration = await navigator.serviceWorker.ready;
      return (await registration.getNotifications()).map(({title, body, tag}) => ({title, body, tag}));
    });
    assert.deepEqual(notifications, [{title: 'Wisp', body: '有案件等待你確認。', tag: 'wisp-case-' + tag}]);
    await disable.click();
    await enable.waitFor();
    assert.deepEqual(methods, ['PUT', 'DELETE']);
    const outside = await context.newPage();
    await outside.goto(origin + '/');
    assert.equal(await outside.evaluate(() => navigator.serviceWorker.controller), null);
    return {browser: 'chromium', installable: true, installedAndLaunchedStandalone: true,
      workerScope: route, siblingOutsideScope: true, explicitOptIn: true, deliveredPushEvents: 2,
      visibleNotifications: notifications.length, genericContent: true, optedOut: true, caseState: state,
      decryptedCaseEnvelope: true, repeatedDispatchesAfterReopen: 0, transport: 'synthetic-cdp'};
  } finally {
    try {
      if (installed) await protocol.send('PWA.uninstall', {manifestId: installed});
    } finally {
      await context.close();
    }
  }
}

async function verifyWebKit(env, {origin, methods}) {
  const python = process.env.WISP_TEST_WEBKIT_PYTHON ?? process.env.WISP_TEST_PYTHON ?? 'python3';
  const {stdout} = await promisify(execFile)(python,
    ['-B', join(root, 'tests/case_push_webkit_fixture.py'), origin + route], {env, timeout: 18000});
  assert.deepEqual(methods, []);
  return {...JSON.parse(stdout), subscriptionAttempted: false};
}

const arguments_ = process.argv.slice(2);
assert.ok(arguments_.length === 0 || (arguments_.length === 1 && arguments_[0] === '--webkit-manifest'),
  'Usage: node wisp/tests/case-push-browser.mjs [--webkit-manifest]');
const temporary = await mkdtemp(join(tmpdir(), 'wisp-case-push-'));
const env = {...process.env, XDG_DATA_HOME: join(temporary, 'desktop-data'),
  XDG_CONFIG_HOME: join(temporary, 'desktop-config'), XDG_CACHE_HOME: join(temporary, 'desktop-cache')};
let fixture;
try {
  fixture = await serve(await fixtureDist(temporary), temporary);
  const evidence = arguments_.length ? await verifyWebKit(env, fixture) : await verifyChrome(temporary, env, fixture);
  console.log(JSON.stringify({result: 'passed', ...evidence, externalPushProviders: 'unused'}));
} finally {
  if (fixture) {
    const closed = once(fixture.server, 'close');
    fixture.server.close();
    await closed;
  }
  await rm(temporary, {recursive: true, force: true});
}
