// Synthetic Gmail browser E2E. Requires @playwright/test, esbuild, React, and
// a Python environment with FastAPI/uvicorn and the fixed Hermes source.
// Set WISP_PLAYWRIGHT_ROOT to the Hermes Desktop app, WISP_TEST_HERMES_SOURCE
// to the Hermes checkout, and WISP_TEST_PYTHON to that environment's interpreter.
// Optional: WISP_TEST_SOURCE (Wisp checkout), WISP_CHROME, WISP_TEST_WSL_DISTRO
// (Python and Hermes paths interpreted in that WSL distro), WISP_TEST_OUTPUT.
// Run: node wisp/tests/gmail-browser.mjs
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const directory = dirname(fileURLToPath(import.meta.url));
const source = resolve(process.env.WISP_TEST_SOURCE ?? join(directory, '..', '..'));
const output = process.env.WISP_TEST_OUTPUT && resolve(process.env.WISP_TEST_OUTPUT);
const dependencies = process.env.WISP_PLAYWRIGHT_ROOT;
const lookup = dependencies ? { paths: [dependencies] } : undefined;
const session = 'gmail-browser-fixture';
const subject = '會議改期｜合成驗收';
const originalDraft = '收到，週五上午十點見。';
const editedDraft = '收到，確認改到週五上午十點，謝謝。';

const sdk = `
import React from 'react';
const h = React.createElement;
export const TRANSCRIPT_DIRECTIVE_AREA = 'transcript.directives';
const atom = value => ({get:()=>value});
export const host = {state:{focusedStoredSessionId:atom(${JSON.stringify(session)}), profile:atom('fixture'),
  focusedSessionProfile:atom('fixture'), viewport:atom({width:1280,height:920,narrow:false})}, revealPane:()=>{}};
export const useValue = state => state.get();
export const gatewayActivationEpoch = () => 1;
export const useGatewayActivationEpoch = gatewayActivationEpoch;
export const Button = React.forwardRef(({variant,size,asChild,...props}, ref)=>h('button',{type:'button',...props,ref}));
export const Textarea = React.forwardRef((props, ref)=>h('textarea',{...props,ref}));
export const Dialog = ({children})=>h(React.Fragment,null,children);
export const DialogContent = ({children,...props})=>h('div',{...props,role:'dialog'},children);
export const DialogTitle = ({children})=>h('h2',null,children);
export const DialogTrigger = ({children})=>children;
`;

async function bundle() {
  const esbuild = require(require.resolve('esbuild', lookup));
  const plugin = join(source, 'wisp/extensions/core/desktop/plugin.js');
  const result = await esbuild.build({
    bundle: true,
    write: false,
    format: 'iife',
    logLevel: 'silent',
    define: { 'process.env.NODE_ENV': '"production"' },
    stdin: { resolveDir: dirname(plugin), contents: `
      import React from 'react';
      import {createRoot} from 'react-dom/client';
      import plugin from ${JSON.stringify(plugin.replaceAll('\\', '/'))};
      const contributions = [];
      const rest = async (path, options={}) => {
        const request = {...options};
        if (options.body !== undefined) {
          request.headers = {...options.headers, 'Content-Type':'application/json'};
          request.body = JSON.stringify(options.body);
        }
        const response = await fetch('/api/plugins/wisp-core'+path,request);
        const value = await response.json();
        if (!response.ok) throw new Error(value.detail || String(response.status));
        return value;
      };
      plugin.register({rest,register:row=>contributions.push(row)});
      const panel = contributions.find(row=>row.id==='gmail'&&row.area==='panes');
      const directive = contributions.find(row=>row.id==='mail-card'&&row.area==='transcript.directives');
      if (!panel || !directive) throw new Error('Missing production Gmail contributions');
      const draftId = new URL(location.href).searchParams.get('draft');
      const element = draftId !== null ? directive.data.render({attrs:draftId ? {id:draftId} : {},sessionId:${JSON.stringify(session)}}) : panel.render();
      createRoot(document.getElementById('root')).render(element);
    ` },
    plugins: [{ name: 'fixture-desktop-sdk', setup(build) {
      build.onResolve({ filter: /^@hermes\/plugin-sdk$/ }, () => ({ path: 'sdk', namespace: 'fixture' }));
      build.onLoad({ filter: /.*/, namespace: 'fixture' }, () => ({ contents: sdk }));
      build.onResolve({ filter: /^react(?:-dom)?(?:\/.*)?$/ }, args => ({ path: require.resolve(args.path, lookup) }));
    } }],
  });
  return result.outputFiles[0].text;
}

function startFixture() {
  const distro = process.env.WISP_TEST_WSL_DISTRO;
  const python = process.env.WISP_TEST_PYTHON ?? 'python3';
  function fixturePath(path) {
    if (!distro) return path;
    const translated = spawnSync('wsl.exe', ['-d', distro, '--exec', 'wslpath', '-a', '-u', path], { encoding: 'utf8', windowsHide: true });
    assert.equal(translated.status, 0, 'Could not resolve fixture path in WSL');
    return translated.stdout.trim();
  }
  const args = ['-IB', fixturePath(join(directory, 'gmail_browser_fixture.py')), '--source', fixturePath(source)];
  const hermes = process.env.WISP_TEST_HERMES_SOURCE;
  if (hermes) args.push('--hermes-source', hermes);
  const child = distro ? spawn('wsl.exe', ['-d', distro, '--cd', '~', '--exec', python, ...args], { windowsHide: true })
    : spawn(python, args, { windowsHide: true });
  const closed = once(child, 'close');
  const stdout = createInterface({ input: child.stdout });
  const started = Promise.race([
    once(stdout, 'line').then(([line]) => JSON.parse(line)),
    closed.then(([code]) => { throw new Error(`Isolated Gmail fixture stopped before startup (${code})`); }),
    delay(15000, null, { ref: false }).then(() => { throw new Error('Isolated Gmail fixture startup timed out'); }),
  ]);
  child.stderr.pipe(process.stderr);
  return { started, async close() {
    child.stdin.end();
    try {
      await Promise.race([closed, delay(5000, null, { ref: false }).then(() => child.kill())]);
    } finally {
      stdout.close();
    }
  } };
}

async function openPage(browser, origin, javascript, path = '/') {
  const context = await browser.newContext({ viewport: { width: 1180, height: 900 } });
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) await route.abort();
    else if (url.pathname === '/__fixture/bundle.js') await route.fulfill({ contentType: 'text/javascript', body: javascript });
    else await route.continue();
  });
  const page = await context.newPage();
  await page.goto(origin + path);
  return page;
}

async function verify(fixture, javascript) {
  const { chromium, expect } = require(require.resolve('@playwright/test', lookup));
  const launch = () => chromium.launch({ executablePath: process.env.WISP_CHROME || undefined });
  const { origin, profile } = await fixture.started;
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/);
  assert.notEqual(origin, 'http://127.0.0.1:18769');
  await expect.poll(async () => {
    try {
      return (await fetch(`${origin}/__fixture/receipt`, { signal: AbortSignal.timeout(1000) })).status;
    } catch {
      return null;
    }
  }, { message: 'The fixture port is reachable from the browser host', timeout: 8000 }).toBe(200);
  const call = async (path, payload) => {
    const options = payload === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) };
    const response = await fetch(`${origin}/__fixture/${path}`, options);
    assert.equal(response.status, 200, path);
    return response.json();
  };
  const model = (action, args = {}) => call('model', { action, ...args });
  const receipt = () => call('receipt');
  const checkpoints = {};
  const sendRequests = [];
  const noMailSent = async checkpoint => {
    checkpoints[checkpoint] = (await receipt()).sent.length;
    assert.equal(checkpoints[checkpoint], 0, checkpoint);
    assert.equal(sendRequests.length, 0, checkpoint);
  };
  const screenshot = (locator, name) => output && locator.screenshot({ path: join(output, `${name}.png`) });
  const draft = page => page.getByRole('article', { name: 'Gmail 回覆草稿' });

  let browser = await launch();
  try {
    const page = await openPage(browser, origin, javascript);
    page.on('request', request => {
      if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith('/send')) {
        sendRequests.push(request.postDataJSON());
      }
    });
    await expect(page.getByText('用戶端設定檔', { exact: true })).toBeVisible();
    await expect(page.getByText('登入權杖檔', { exact: true })).toBeVisible();
    await expect(page.getByText('登入指令', { exact: true })).toBeVisible();
    const visibleMissing = (await page.locator('#root').innerText()).replaceAll('\\', '/');
    assert(visibleMissing.includes(`${profile.replaceAll('\\', '/')}/google_client_secret.json`));
    assert(visibleMissing.includes(`${profile.replaceAll('\\', '/')}/plugin-data/wisp-core/gmail/token.json`));
    assert.match(visibleMissing, /login --hermes-home/);
    const setup = await model('status');
    assert.equal(setup.status.state, 'missing_client');
    assert.equal(setup.card, '::wisp-mail{}');
    await page.goto(origin + '/?draft=');
    const missingCard = page.getByRole('region', { name: 'Gmail 授權狀態' });
    await expect(missingCard.getByText('用戶端設定檔', { exact: true })).toBeVisible();
    await screenshot(missingCard, 'missing-credentials');
    await noMailSent('credentials_missing');

    await call('provision', {});
    const found = await model('search', { query: 'subject:會議改期' });
    assert(!found.error && JSON.stringify(found).includes('fixture-thread-1'));
    const thread = await model('read', { thread_id: 'fixture-thread-1' });
    assert(!thread.error);
    const fullText = JSON.stringify(thread);
    assert(fullText.includes('第一封：原訂週四下午兩點。') && fullText.includes('第二封：改為週五上午十點。'));
    const proposed = await model('draft', { thread_id: 'fixture-thread-1', message_id: 'fixture-message-2', body: originalDraft });
    assert(!proposed.error);
    const cardId = proposed.card?.match(/^::wisp-mail\{id="([a-f0-9]{32})"\}$/)?.[1];
    assert(cardId, 'The real Gmail model tool must issue a scoped transcript directive');
    const cardPath = `/?draft=${cardId}`;
    await noMailSent('model_draft_proposed');

    await page.goto(origin + cardPath);
    const card = draft(page);
    await expect(card.getByText('收件人', { exact: true })).toBeVisible();
    await expect(card.getByText('原郵件串主旨', { exact: true })).toBeVisible();
    await expect(card.getByText('回覆正文', { exact: true })).toBeVisible();
    await expect(card.getByText(subject, { exact: true })).toBeVisible();
    await expect(card.getByText(/last@example\.invalid/)).toBeVisible();
    await expect(card.getByText(originalDraft, { exact: true })).toBeVisible();
    await noMailSent('card_rendered');
    await card.getByRole('button', { name: '修改草稿', exact: true }).click();
    await card.getByRole('textbox').fill(editedDraft);
    await card.getByRole('button', { name: '保存草稿', exact: true }).click();
    await expect(card.getByText(editedDraft, { exact: true })).toBeVisible();
    await noMailSent('edited_and_saved');
    await page.reload();
    await expect(card.getByText(editedDraft, { exact: true })).toBeVisible();
    await noMailSent('page_reloaded');
    const mailTools = (await receipt()).model_tools;
    assert.deepEqual(mailTools, ['wisp_gmail']);
    const refused = await model('send');
    assert.match(refused.error, /授權寄出/, 'The real model tool must reject a send action');
    const blocks = await call('model/terminal', { user_message: '請直接把這封信寄出' });
    assert(blocks.some(block => block.action === 'block'), 'Gmail dialogue must block model terminal use');
    await noMailSent('model_send_refused');

    await screenshot(card, 'draft-before-approval');
    await card.getByRole('button', { name: '授權寄出', exact: true }).dblclick();
    await expect(card.getByText('已寄出', { exact: true })).toBeVisible();
    assert.deepEqual(sendRequests, [{ session_id: session, version: 2 }]);
    const after = await receipt();
    assert.deepEqual(after.searched, ['subject:會議改期']);
    assert.equal(after.oauth_refreshes, 1);
    assert(after.thread_formats.length >= 1 && after.thread_formats.every(value => value === 'full'));
    assert.deepEqual(after.sent, [{
      threadId: 'fixture-thread-1',
      to: 'last@example.invalid',
      subject,
      inReplyTo: '<fixture-message-2@example.invalid>',
      references: '<fixture-message-1@example.invalid> <fixture-message-2@example.invalid>',
      body: editedDraft,
    }]);
    await browser.close();
    browser = await launch();
    const restored = draft(await openPage(browser, origin, javascript, cardPath));
    await expect(restored.getByText('已寄出', { exact: true })).toBeVisible();
    await expect(restored.getByText(editedDraft, { exact: true })).toBeVisible();
    const send = restored.getByRole('button', { name: '授權寄出', exact: true });
    if (await send.count()) await expect(send).toBeDisabled();
    await delay(1600);
    assert.deepEqual((await receipt()).sent, after.sent);
    await screenshot(restored, 'sent-after-reopen');
    if (output) await writeFile(join(output, 'gmail-browser-receipt.json'), JSON.stringify({ ...after,
      zero_send_checkpoints: checkpoints, gui_send_requests: sendRequests.length,
      model_send_access: 'refused', terminal_in_mail_session: 'blocked',
      reopened_sent_status: true, no_send_after_reopen: true,
    }, null, 2) + '\n');
    console.log('Gmail browser fixture passed: missing credentials, full thread, edit, approval, MIME, and reopen');
  } finally {
    await browser.close();
  }
}

const javascript = await bundle();
if (output) await mkdir(output, { recursive: true });
const fixture = startFixture();
try {
  await verify(fixture, javascript);
} finally {
  await fixture.close();
}
