// CDP end-to-end check for the homograph-group correction workflow.
//
// Run from the repository root:
//   CHROMIUM_BIN=/tmp/corr-work/chrome-wrap.sh node checks/correction-browser.mjs
//
// It drives the real served UI (and a real Chromium) through the governed
// lifecycle:
//   trap-seed -> confirm 留籽 as a 错例 (raw top is 开翼)
//   opening   -> confirm 开翼 as the 判对参考
//   analyse the two anchors' real readings, enable 主动作·右腕高度
//   seed-direct -> correction hit promotes 留籽, readings + two sources shown
//   confirm seed-direct -> the review keeps the distinction snapshot
//   disable -> trap-seed is judged by the original rule again
//   re-enable -> trap-seed is adjusted again; a source button replays a clip
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..');

async function until(predicate, description) {
  for (let attempt = 0; attempt < 160; attempt++) {
    if (await predicate()) return;
    await delay(70);
  }
  throw new Error('Timed out: ' + description);
}

async function connect(child) {
  let info = '';
  let failure;
  child.stderr.on('data', chunk => { info += chunk; });
  child.once('error', error => { failure = error; });
  await until(() => {
    if (failure) throw failure;
    return info.includes('DevTools listening on ws://127.0.0.1:');
  }, 'local browser started');
  const port = /DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)/.exec(info)[1];
  const tabs = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  const socket = new WebSocket(tabs.find(item => item.type === 'page').webSocketDebuggerUrl);
  await once(socket, 'open');
  let sequence = 0;
  const pending = new Map();
  const pageErrors = [];
  socket.addEventListener('message', event => {
    const result = JSON.parse(event.data);
    if (result.id && pending.has(result.id)) pending.get(result.id)(result);
    if (result.method === 'Runtime.exceptionThrown') {
      const details = result.params.exceptionDetails;
      pageErrors.push(details.exception?.description ?? details.text ?? 'page exception');
    }
    if (result.method === 'Runtime.consoleAPICalled' && result.params.type === 'error') {
      pageErrors.push(result.params.args.map(arg => arg.description ?? arg.value ?? '').join(' '));
    }
  });
  async function send(method, params = {}) {
    const id = ++sequence;
    let timer;
    const reply = await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('Browser request timed out: ' + method)), 8_000);
      pending.set(id, resolve);
      socket.send(JSON.stringify({ id, method, params }));
    }).finally(() => {
      clearTimeout(timer);
      pending.delete(id);
    });
    if (reply.error) throw new Error(reply.error.message);
    return reply.result;
  }
  await send('Runtime.enable');
  return {
    close: () => socket.close(), send, pageErrors,
    async evaluate(action, arg) {
      const expression = '(' + action.toString() + ')(' +
        (arg === undefined ? '' : JSON.stringify(arg)) + ')';
      const outcome = await send('Runtime.evaluate', {
        expression, returnByValue: true, awaitPromise: true,
      });
      if (outcome.exceptionDetails) {
        throw new Error(outcome.exceptionDetails.exception?.description ?? outcome.exceptionDetails.text);
      }
      return outcome.result.value;
    },
  };
}

const directory = await mkdtemp(join(tmpdir(), 'stagevocab-correction-'));
const server = spawn('python', [
  '-B', '-u', '-m', 'stagevocab.web', '--port', '0',
  '--db', join(directory, 'workshop.sqlite'),
], { cwd: repoRoot, stdio: ['ignore', 'pipe', 'pipe'] });
let stdout = '', logs = '';
server.stdout.on('data', buffer => { stdout += buffer; });
server.stderr.on('data', buffer => { logs += buffer; });
const serverClosed = new Promise(resolve => server.once('close', resolve));
let browser, browserClosed, page;

const DEMO_TITLES = {
  'trap-seed': '低腕误判片（纠偏错例）',
  opening: '展腕短片',
  'seed-direct': '留籽动作片（低腕正例）',
};

try {
  await until(() => /StageVocab http:\/\/127\.0\.0\.1:\d+/.test(stdout), 'StageVocab HTTP service');
  const address = stdout.trim().split(' ').at(-1);
  browser = spawn(process.env.CHROMIUM_BIN ?? 'chromium', [
    '--headless', '--disable-gpu', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
    '--window-size=1360,1100', '--user-data-dir=' + join(directory, 'profile'), 'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });
  browserClosed = new Promise(resolve => browser.once('close', resolve));
  page = await connect(browser);
  await page.send('Page.navigate', { url: address });
  // The startup IIFE fills the demo select first and only afterwards runs
  // showReviews()/loadCorrections() inside the app's guarded run() lock. Wait
  // for its last render (both group cards) so the first demo click is not
  // silently dropped by the pending-action guard.
  await until(() => page.evaluate(() =>
    document.querySelector('#demos option[value="trap-seed"]') !== null &&
    document.querySelectorAll('#correction-groups article.correction-card').length >= 2),
    'studio startup finished (demos + correction groups)');
  await delay(300);

  // Clicking a demo runs the app's guarded `run()` action; wait for the new
  // clip's title and then drain the trailing candidate/reference fetch so the
  // shared pending lock is free before the next form/button interaction.
  const loadDemo = async (id) => {
    await page.evaluate((demoId) => {
      document.querySelector('#demos').value = demoId;
      document.querySelector('#open-demo').click();
    }, id);
    await until(() => page.evaluate((title) =>
      document.querySelector('#source-title').textContent === title, DEMO_TITLES[id]),
      'demo title for ' + id);
    await delay(350);
  };

  // 1. The teaching miss loads with the ORIGINAL rule top = 开翼 (wing).
  await loadDemo('trap-seed');
  await until(() => page.evaluate(() => document.querySelector('#candidate').value === 'wing'),
    'trap-seed raw adapter still ranks wing first');
  assert.equal(await page.evaluate(() => document.querySelector('#correction-hit').hidden), true);

  // 2. Teacher confirms it as 留籽 -> outcome 错例 with proposed wing.
  await page.evaluate(() => {
    document.querySelector('#confirmed-word').value = 'seed';
    document.querySelector('#rationale').value = '浏览器检查：横向展开像开翼，但主动作右腕保持留籽低腕位';
    document.querySelector('#review-form').requestSubmit();
  });
  await until(() => page.evaluate(() =>
    [...document.querySelectorAll('#reviews article h3')].some(h => h.textContent.includes('错例') && h.textContent.includes('留籽'))),
    'trap-seed recorded as a 错例');
  // Drain the submit action's post-confirmation review/correction refreshes.
  await delay(350);

  // 3. The wing reference loads and is confirmed 开翼 -> outcome 一致.
  await loadDemo('opening');
  await until(() => page.evaluate(() => document.querySelector('#candidate').value === 'wing'),
    'opening raw adapter ranks wing first');
  await page.evaluate(() => {
    document.querySelector('#confirmed-word').value = 'wing';
    document.querySelector('#rationale').value = '浏览器检查：展腕抬右腕的判对参考';
    document.querySelector('#review-form').requestSubmit();
  });
  await until(() => page.evaluate(() =>
    [...document.querySelectorAll('#reviews article h3')].some(h => h.textContent.includes('一致') && h.textContent.includes('开翼'))),
    'opening recorded as the 判对参考');

  // 4. The group card offers the two anchored reviews; analyse readings.
  await until(() => page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    return card &&
      card.querySelector('.corr-miss option[value]:not([value=""])') &&
      card.querySelector('.corr-ref option[value]:not([value=""])');
  }), 'seed-wing card lists both anchor reviews');
  await delay(250); // let the reference confirmation's refresh run finish
  await page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    const miss = card.querySelector('.corr-miss');
    const ref = card.querySelector('.corr-ref');
    miss.value = miss.selectedOptions[0].value;
    ref.value = ref.selectedOptions[0].value;
    [...card.querySelectorAll('button')].find(b => b.textContent.trim() === '分析动作区别').click();
  });
  await until(() => page.evaluate(() => {
    const sel = document.querySelector('article.correction-card[data-group="seed-wing"]')?.querySelector('.corr-distinction');
    return !!sel && [...sel.options].some(o =>
      o.value === '主动作|right_height' && !o.disabled && o.dataset.supported === 'true');
  }), 'analysis supports 主动作 · 右腕高度 with real readings');

  // Explicitly choose the wrist-height distinction (not merely the largest gap)
  // and enable the policy.
  await page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    const sel = card.querySelector('.corr-distinction');
    sel.value = '主动作|right_height';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    card.querySelector('.corr-enable').click();
  });
  await until(() => page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    return !!card?.querySelector('.corr-policy') &&
      card.querySelector('.badge').textContent.includes('纠偏已启用');
  }), 'correction enabled with policy box');
  const policyText = await page.evaluate(() => document.querySelector('article.correction-card[data-group="seed-wing"]').querySelector('.corr-policy p').textContent);
  assert.match(policyText, /当前纠偏区别：主动作 · 右腕高度/);
  assert.match(policyText, /阈值 -0\.6(?:\s|｜|$)/);
  assert.match(policyText, /错例读数 -0\.8583/);
  assert.match(policyText, /判对参考读数 -0\.3416/);
  await delay(350); // drain the enable action's current-clip refresh

  // 5. A fresh seed-side clip hits the distinction: suggestion promoted to 留籽,
  //    with the actual seven readings and exactly two provenance buttons.
  await loadDemo('seed-direct');
  await until(() => page.evaluate(() => {
    const heading = document.querySelector('#correction-hit .corr-hit h3');
    return heading && heading.textContent.includes('纠偏命中') && heading.textContent.includes('留籽');
  }), 'seed-direct hits and promotes 留籽');
  const hit = await page.evaluate(() => {
    const card = document.querySelector('#correction-hit .corr-hit');
    return {
      candidate: document.querySelector('#candidate').value,
      firstOption: document.querySelector('#candidate').options[0].textContent,
      heading: card.querySelector('h3').textContent,
      body: card.textContent,
      readingCount: card.querySelectorAll('.joint-readings dd').length,
      readings: [...card.querySelectorAll('.joint-readings dt')].map(dt => dt.textContent),
      sources: [...card.querySelectorAll('.source-links button')].map(b => b.textContent),
    };
  });
  assert.equal(hit.candidate, 'seed');
  assert.ok(hit.firstOption.includes('留籽') && hit.firstOption.includes('纠偏调整'), hit.firstOption);
  assert.equal(hit.readingCount, 7, 'all seven joint metrics rendered');
  assert.deepEqual(hit.readings,
    ['右腕高度', '左腕高度', '右腕横向位移', '左腕横向位移', '双腕平均间距', '右腕运动长度', '左腕运动长度']);
  assert.match(hit.body, /本片实际关节读数 -0\.8/);
  assert.equal(hit.sources.length, 2);
  assert.ok(hit.sources.some(s => s.includes('错例') && s.includes('#1') && s.includes('留籽')), JSON.stringify(hit.sources));
  assert.ok(hit.sources.some(s => s.includes('判对参考') && s.includes('#2') && s.includes('开翼')), JSON.stringify(hit.sources));
  // seed-direct is a pure seed motion, so the raw rule already tops seed;
  // the overlay still marks the corrected row and explains the provenance.
  assert.match(hit.body, /原规则首选仍是「留籽」/);

  // 6. Confirming the hitting clip stores the distinction snapshot in the review.
  await page.evaluate(() => {
    document.querySelector('#confirmed-word').value = 'seed';
    document.querySelector('#rationale').value = '浏览器检查：纠偏生效期间确认低腕正例';
    document.querySelector('#review-form').requestSubmit();
  });
  await until(() => page.evaluate(() =>
    [...document.querySelectorAll('#reviews article p')].some(p =>
      p.textContent.includes('当时纠偏区别：主动作 · 右腕高度') &&
      p.textContent.includes('出处 错例 #1 / 参考 #2') &&
      p.textContent.includes('命中→建议「留籽」'))),
    'confirmation keeps the distinction snapshot');
  await delay(350); // drain the confirmation's correction-panel re-render

  // 7. Switch correction off: new clips use the original rule again, and the
  //    historical snapshot stays visible.
  await page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    [...card.querySelectorAll('.corr-policy button')]
      .find(b => b.textContent.trim() === '关闭纠偏').click();
  });
  await until(() => page.evaluate(() =>
    document.querySelector('article.correction-card[data-group="seed-wing"]')?.querySelector('.badge').textContent.includes('纠偏已关闭')),
    'badge shows correction disabled');
  await delay(350); // drain the toggle's current-clip refresh
  await loadDemo('trap-seed');
  await until(() => page.evaluate(() => document.querySelector('#candidate').value === 'wing'),
    'trap-seed back to original wing top after disable');
  const disabledView = await page.evaluate(() => ({
    hitHidden: document.querySelector('#correction-hit').hidden,
    firstOption: document.querySelector('#candidate').options[0].textContent,
    snapshotKept: [...document.querySelectorAll('#reviews article p')].some(p =>
      p.textContent.includes('当时纠偏区别：主动作 · 右腕高度')),
    toggleLabel: [...document.querySelector('article.correction-card[data-group="seed-wing"]').querySelectorAll('.corr-policy button')]
      .map(b => b.textContent.trim()),
  }));
  assert.equal(disabledView.hitHidden, true);
  assert.ok(disabledView.firstOption.startsWith('开翼'), disabledView.firstOption);
  assert.ok(disabledView.snapshotKept, 'old confirmation still shows the distinction');
  assert.ok(disabledView.toggleLabel.includes('重新启用纠偏'), JSON.stringify(disabledView.toggleLabel));

  // 8. Re-enable: the adjustment returns for the trap clip.
  await page.evaluate(() => {
    const card = document.querySelector('article.correction-card[data-group="seed-wing"]');
    [...card.querySelectorAll('.corr-policy button')]
      .find(b => b.textContent.trim() === '重新启用纠偏').click();
  });
  await until(() => page.evaluate(() =>
    document.querySelector('article.correction-card[data-group="seed-wing"]')?.querySelector('.badge').textContent.includes('纠偏已启用')),
    'badge shows correction re-enabled');
  await delay(350); // drain the toggle's current-clip refresh
  await loadDemo('trap-seed');
  await until(() => page.evaluate(() => {
    const heading = document.querySelector('#correction-hit .corr-hit h3');
    return heading && heading.textContent.includes('纠偏命中') && heading.textContent.includes('留籽');
  }), 'trap-seed adjusted to seed after re-enable');
  const trapView = await page.evaluate(() => ({
    candidate: document.querySelector('#candidate').value,
    firstOption: document.querySelector('#candidate').options[0].textContent,
    body: document.querySelector('#correction-hit .corr-hit').textContent,
  }));
  assert.equal(trapView.candidate, 'seed');
  assert.ok(trapView.firstOption.includes('留籽') && trapView.firstOption.includes('纠偏调整'),
    trapView.firstOption);
  // The anchor miss is the clip the original rule actually misjudges: the
  // overlay flips the top suggestion from 开翼 to 留籽.
  assert.match(trapView.body, /本片实际关节读数 -0\.8583/);
  assert.match(trapView.body, /原规则首选仍是「开翼」/);

  // 9. A provenance button replays the named reference clip through the same UI.
  await page.evaluate(() => {
    [...document.querySelectorAll('#correction-hit .corr-hit .source-links button')]
      .find(b => b.textContent.includes('判对参考')).click();
  });
  await until(() => page.evaluate(() =>
    document.querySelector('#source-title').textContent.includes('纠偏出处 #2')),
    'reference source button opens the opening clip');
  await until(() => page.evaluate(() => {
    const heading = document.querySelector('#correction-hit .corr-hit h3');
    return document.querySelector('#candidate').value === 'wing' &&
      heading && heading.textContent.includes('开翼');
  }), 'reference-side clip stays with wing');

  await delay(300);
  assert.deepEqual(page.pageErrors, [], 'no uncaught page errors: ' + page.pageErrors.join(' | '));
  console.log('Correction Edge passed: governed enable gate UI, real readings, two sources, ' +
    'hit adjustment, snapshot persistence, disable/restore, re-enable, and provenance replay.');
} catch (error) {
  const view = page ? await page.evaluate(() => (document.querySelector('dialog[open]') || document.body).innerText.slice(-700)).catch(() => '') : '';
  throw new Error(error.message + '\n--- page view ---\n' + view + '\n--- server logs ---\n' + logs.slice(-1700), { cause: error });
} finally {
  page?.close();
  browser?.kill();
  server.kill();
  await Promise.all([serverClosed, browserClosed]);
  await rm(directory, { recursive: true, force: true, maxRetries: 8, retryDelay: 120 });
}
