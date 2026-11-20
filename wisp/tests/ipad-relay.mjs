// Windows 5090 acceptance harness. Run only against a disposable Wisp fixture.
// Environment: WISP_PLAYWRIGHT_ROOT, WISP_CHROME. Usage:
// node dual-context.mjs --check|--apply|--read-applied <fixture> <chat-id> <new-output-directory>
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const origin = 'http://127.0.0.1:18769';
const require = createRequire(import.meta.url);
const [mode, fixture, chat, output] = process.argv.slice(2);
const button = (area, name) => area.getByRole('button', { name, exact: true });
const digest = value => createHash('sha256').update(value).digest('hex');
let step = 'initialization';

function playwright() {
  const root = process.env.WISP_PLAYWRIGHT_ROOT;
  const lookup = root ? { paths: [root] } : undefined;
  return require(require.resolve('@playwright/test', lookup));
}

function launchLink() {
  const result = spawnSync('wsl.exe', [
    '-d', 'Ubuntu', '--cd', '~', '--exec', '.local/bin/wisp', 'webapp', '--no-open',
  ], { encoding: 'utf8', timeout: 20000, windowsHide: true, env: { ...process.env, WSL_UTF8: '1' } });
  const links = [...(result.stdout ?? '').matchAll(/^\s*(http:\/\/127\.0\.0\.1:18769\/webapp\/launch#ticket=[A-Za-z0-9_-]{43}(?:&[^\s]*)?)\s*$/gm)];
  assert(result.status === 0 && links.length === 1, 'Wisp did not produce the loopback launch handoff');
  return links[0][1];
}

async function openContext(browser, device = {}) {
  const label = device.hasTouch ? 'B' : 'A';
  step = `${label} handoff`;
  const context = await browser.newContext({ viewport: { width: 1280, height: 920 }, ...device });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  try {
    await page.goto(launchLink(), { waitUntil: 'domcontentloaded' });
    await page.waitForURL(url => url.origin === origin && url.pathname !== '/webapp/launch');
  } catch {
    throw new Error('The official launch handoff failed');
  }
  step = `${label} Capabilities navigation`;
  const capabilities = page.getByText('Capabilities', { exact: true }).last();
  const sidebar = button(page, 'Show sidebar');
  await capabilities.or(sidebar).first().waitFor();
  if (!await capabilities.isVisible()) await sidebar.click();
  await capabilities.click();
  await page.getByText('Plugins', { exact: true }).last().click();
  step = `${label} Desktop plugin switch`;
  await page.getByText('Wisp 開發流程', { exact: true }).last().click();
  const desktop = page.getByRole('switch', { name: 'Desktop: Wisp 開發流程', exact: true });
  await desktop.waitFor();
  if (await desktop.getAttribute('aria-checked') === 'false') await desktop.click();
  await page.goto(`${origin}/#/${encodeURIComponent(chat)}`, { waitUntil: 'domcontentloaded' });
  step = `${label} persisted chat card`;
  let container = page;
  if (device.hasTouch) {
    await button(page, '展開 Wisp 任務').last().click();
    container = page.getByRole('dialog', { name: 'Wisp 任務' });
    await container.waitFor();
  }
  const card = container.locator('article[aria-label]:visible').filter({ hasText: fixture }).last();
  await card.waitFor();
  return { page, card, container };
}

async function openDetails(summary) {
  await summary.waitFor();
  if (await summary.locator('xpath=..').getAttribute('open') === null) await summary.click();
}

async function captureTablet({ page, card, container }, name) {
  step = `B ${name} layout`;
  const footer = card.locator('footer[aria-label="任務操作"]');
  const region = card.getByRole('region', { name: '任務內容' });
  const viewport = page.viewportSize();
  await page.waitForFunction(({ height }) => Math.abs(window.visualViewport.height - height) <= 1, viewport);
  const metrics = await region.evaluate(async node => {
    const dock = node.parentElement.querySelector('footer[aria-label="任務操作"]');
    const dialog = node.closest('[role="dialog"]');
    await Promise.all((dialog?.getAnimations() ?? []).map(animation => animation.finished.catch(() => {})));
    const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    node.scrollTop = 0;
    await frame();
    const scrollBefore = node.scrollTop;
    const before = dock?.getBoundingClientRect().toJSON();
    node.scrollTop = node.scrollHeight;
    await frame();
    const after = dock?.getBoundingClientRect().toJSON();
    const parent = dock?.parentElement.getBoundingClientRect().toJSON();
    const bottomGap = after ? dialog.getBoundingClientRect().bottom - after.bottom : null;
    return { scroll_before: scrollBefore, scroll_top: node.scrollTop, scroll_height: node.scrollHeight,
      client_height: node.clientHeight, footer_before: before, footer_after: after, card: parent,
      footer_bottom_gap: bottomGap, passed: Boolean(before && after && Math.abs(before.y - after.y) <= 1 &&
        node.scrollTop > scrollBefore && bottomGap >= -1 && bottomGap <= 18) };
  });
  const diff = card.locator('pre:visible').filter({ hasText: /^--- a\// }).first();
  const shell = await container.evaluate(node => {
    const rect = element => element?.getBoundingClientRect().toJSON();
    const frame = window.visualViewport;
    return { root: rect(document.getElementById('root')), dialog: rect(node),
      inner_height: window.innerHeight, screen_orientation: window.screen.orientation?.type,
      visual_viewport: { width: frame.width, height: frame.height, offset_top: frame.offsetTop, scale: frame.scale } };
  });
  await diff.scrollIntoViewIfNeeded();
  const mask = card.getByText(/^(OpenCode session|來源：|對話 .*任務 |備份：|操作 [a-f0-9]{32})/);
  await page.screenshot({ path: join(output, `ipad-${name}.png`), mask: [mask], maskColor: '#e4e4e7',
    style: '[data-slot="dialog-overlay"] { background: #e4e4e7 !important; opacity: 1 !important; }' });
  const receipt = { ...shell, ...metrics, viewport: page.viewportSize(),
    viewport_bottom_gap: metrics.footer_after ? shell.visual_viewport.offset_top + shell.visual_viewport.height - metrics.footer_after.bottom : null,
    footer_y_after_diff_scroll: (await footer.boundingBox())?.y };
  console.log(`${name} layout ${JSON.stringify(receipt)}`);
  return receipt;
}

async function observe({ page, card }, label, stage) {
  step = `${stage} ${label} card history`;
  await card.getByRole('heading', { name: 'Round 2', exact: true }).waitFor();
  const review = card.locator('section[aria-label="Diff 驗收"]');
  const diff = review.locator('pre:visible').filter({ hasText: /^--- a\// }).first();
  const tests = review.locator('pre:visible').filter({ hasText: /pass 3/ }).first();
  const applied = stage === 'applied';
  if (applied) {
    await card.locator('section[aria-label="套回原專案"]').getByRole('status')
      .filter({ hasText: /^已套回本機專案/ }).waitFor();
  }
  else assert(await button(card, '批准套用').isEnabled());
  const [patch, stdout] = await Promise.all([diff.innerText(), tests.innerText()]);
  assert(patch.includes('儲存未完成，請按儲存重試') && stdout.includes('fail 0'));
  const history = review.locator('summary').filter({ hasText: /^追修歷史$/ }).first();
  await openDetails(history);
  const firstRound = history.locator('xpath=..').locator('summary').filter({ hasText: /^Round 1$/ }).first();
  await openDetails(firstRound);
  const first = firstRound.locator('xpath=..');
  await openDetails(first.locator('summary').filter({ hasText: /^候選 Diff(?:（Unified）)?$/ }));
  await openDetails(first.locator('summary').filter({ hasText: /^自動化測試$/ }));
  const oldPatch = await first.locator('pre:visible').filter({ hasText: /^--- a\// }).innerText();
  const oldTest = await first.locator('pre:visible').filter({ hasText: /pass 2/ }).innerText();
  assert(oldPatch !== patch && !oldPatch.includes('儲存未完成，請按儲存重試') && oldTest.includes('fail 0'));
  const dimensions = await diff.evaluate(node => ({ clientWidth: node.clientWidth,
    scrollWidth: node.scrollWidth, whiteSpace: getComputedStyle(node).whiteSpace }));
  const hitAreas = {};
  if (label === 'B') {
    assert(dimensions.whiteSpace === 'pre-wrap' && dimensions.scrollWidth <= dimensions.clientWidth + 1);
    await review.getByText('候選 Diff（Unified）', { exact: true }).first().waitFor();
    if (!applied) {
      for (const name of ['批准套用', '繼續調整']) {
        const size = await button(card, name).boundingBox();
        assert(size && size.width >= 44 && size.height >= 44, `${name} must have a 44px hit area`);
        hitAreas[name] = { width: size.width, height: size.height };
      }
    }
  }
  const mask = card.getByText(/^(OpenCode session|來源：|對話 .*任務 |備份：|操作 [a-f0-9]{32})/);
  await card.screenshot({ path: join(output, `${stage}-${label}.png`), mask: [mask], maskColor: '#e4e4e7' });
  if (label === 'B') await Promise.all([
    writeFile(join(output, `${stage}-round-2.patch`), patch),
    writeFile(join(output, `${stage}-round-1.patch`), oldPatch),
  ]);
  return { patch_sha256: digest(patch), test_sha256: digest(stdout), round: 2, applied, dimensions,
    archive_patch_sha256: digest(oldPatch), archive_test_sha256: digest(oldTest),
    touch_points: await page.evaluate(() => navigator.maxTouchPoints),
    standalone_display_mode: await page.evaluate(() => matchMedia('(display-mode: standalone)').matches),
    hit_areas: hitAreas };
}

async function run() {
  const { chromium, devices } = playwright();
  if (mode === '--self-check') {
    assert.equal(typeof chromium.launch, 'function');
    assert(devices['iPad Mini']?.hasTouch);
    console.log('Playwright and iPad emulation descriptor available');
    return;
  }
  assert(['--check', '--apply', '--read-applied'].includes(mode));
  assert(/^\/tmp\/wisp-night-m1-[a-z0-9_]+\/quick-save$/.test(fixture));
  assert(/^[A-Za-z0-9_-]{8,128}$/.test(chat) && output);
  await mkdir(output);
  const openBrowser = () => chromium.launch({ executablePath: process.env.WISP_CHROME || undefined, headless: false });
  const { defaultBrowserType, ...tablet } = devices['iPad Mini'];
  let browser = await openBrowser();
  try {
    const a = await openContext(browser);
    const b = await openContext(browser, tablet);
    const same = async (left, right, stage) => {
      const observations = await Promise.all([observe(left, 'A', stage), observe(right, 'B', stage)]);
      assert.equal(observations[0].patch_sha256, observations[1].patch_sha256);
      assert.equal(observations[0].test_sha256, observations[1].test_sha256);
      assert.equal(observations[0].archive_patch_sha256, observations[1].archive_patch_sha256);
      assert.equal(observations[0].archive_test_sha256, observations[1].archive_test_sha256);
      assert.equal(observations[0].touch_points, 0);
      assert(observations[1].touch_points > 0);
      return observations;
    };
    const result = { contexts: 'Chromium desktop and independent iPad emulation' };
    if (mode === '--read-applied') {
      result.reopened = await same(a, b, 'applied');
      await writeFile(join(output, 'dual-context-receipt.json'), JSON.stringify(result, null, 2) + '\n');
      console.log('Applied Wisp card read from two fresh browser contexts');
      return;
    }
    result.before = await same(a, b, 'review');
    result.portrait = await captureTablet(b, 'portrait');
    const portraitSize = b.page.viewportSize();
    await b.page.setViewportSize({ width: portraitSize.height, height: portraitSize.width });
    result.landscape = await captureTablet(b, 'landscape');
    await b.page.setViewportSize(portraitSize);
    await writeFile(join(output, 'dual-context-receipt.json'), JSON.stringify(result, null, 2) + '\n');
    assert(result.portrait.passed && result.landscape.passed,
      'card footer must sit at the dialog bottom after content scroll');
    if (mode === '--apply') {
      step = 'B approval and destination review';
      await button(b.card, '批准套用').click();
      await b.card.getByText(`目的地：${fixture}`, { exact: true }).waitFor();
      const confirm = button(b.card, '確認套回這些檔案');
      const hitArea = await confirm.boundingBox();
      assert(hitArea && hitArea.width >= 44 && hitArea.height >= 44, 'Apply confirmation must have a 44px hit area');
      result.confirm_hit_area = { width: hitArea.width, height: hitArea.height };
      await b.card.locator('section[aria-label="套回原專案"]').screenshot({ path: join(output, 'apply-preview-B.png') });
      step = 'B source confirmation';
      await confirm.click();
      result.after = await same(a, b, 'applied');
      await browser.close();
      assert(!browser.isConnected());
      browser = await openBrowser();
      result.reopened = await same(await openContext(browser), await openContext(browser, tablet), 'applied');
      assert.equal(result.before[0].patch_sha256, result.reopened[0].patch_sha256);
      assert.equal(result.before[0].test_sha256, result.reopened[0].test_sha256);
      assert.equal(result.before[0].archive_patch_sha256, result.reopened[0].archive_patch_sha256);
      assert.equal(result.before[0].archive_test_sha256, result.reopened[0].archive_test_sha256);
      result.closed_and_reopened_browser = true;
    }
    await writeFile(join(output, 'dual-context-receipt.json'), JSON.stringify(result, null, 2) + '\n');
    console.log('Dual-context Wisp receipt written');
  } finally {
    await browser.close();
  }
}

delete process.env.DEBUG;
delete process.env.PWDEBUG;
await run().catch(error => {
  console.error(`${step}: ${String(error.message).split('\n')[0].replace(/#ticket=[^\s]+/g, '#ticket=[private]')}`);
  process.exitCode = 1;
});
