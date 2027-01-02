'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function makeElement(tag) {
  const attrs = {};
  const el = {
    tagName: String(tag || 'DIV').toUpperCase(),
    attrs,
    children: [],
    parentElement: null,
    style: {},
    className: '',
    innerText: '',
    textContent: '',
    disabled: false,
    isConnected: true,
    clicked: 0,
    setAttribute(k, v) { attrs[String(k).toLowerCase()] = String(v); },
    getAttribute(k) { return attrs[String(k).toLowerCase()] || null; },
    appendChild(child) {
      child.parentElement = el;
      el.children.push(child);
      return child;
    },
    click() {
      el.clicked += 1;
      if (typeof el.onclick === 'function') el.onclick();
    },
    dispatchEvent() { return true; },
    getBoundingClientRect() { return { width: 0, height: 0, top: 0, left: 0 }; },
    matches(sel) {
      return sel.split(',').some((raw) => {
        const s = raw.trim();
        if (!s) return false;
        if (s === 'button') return el.tagName === 'BUTTON';
        if (s === '[role="button"]') return el.getAttribute('role') === 'button';
        if (s === '[role="dialog"]') return el.getAttribute('role') === 'dialog';
        if (s === '[role="alertdialog"]') return el.getAttribute('role') === 'alertdialog';
        if (s === 'mat-dialog-container') return el.tagName === 'MAT-DIALOG-CONTAINER';
        if (s === '.mdc-dialog__container') return el.className.includes('mdc-dialog__container');
        if (s === '.cdk-overlay-pane') return el.className.includes('cdk-overlay-pane');
        if (s === '[data-test-id="stop-button"]') return el.getAttribute('data-test-id') === 'stop-button';
        return false;
      });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const c of node.children || []) {
          if (c.isConnected && c.matches && c.matches(sel)) out.push(c);
          walk(c);
        }
      };
      walk(el);
      return out;
    },
  };
  return el;
}

function loadApprovalSandbox() {
  const root = makeElement('BODY');
  const document = {
    body: root,
    querySelectorAll(sel) { return root.querySelectorAll(sel); },
    querySelector(sel) { return root.querySelectorAll(sel)[0] || null; },
  };
  const D = {
    state: { activeTurn: null, currentPermissionMode: 'auto' },
    normText(s) { return String(s || '').replace(/\s+/g, ' ').trim(); },
    isCssVisible(el) { return !!(el && el.isConnected && el.style.display !== 'none'); },
    sleep() { return Promise.resolve(); },
    dispatchRealClick(el) { el.click(); },
    isStopButtonElement(el) {
      return !!(el && el.isConnected && el.getAttribute('data-test-id') === 'stop-button' && !el.disabled);
    },
    isStopButtonVisible() {
      return document.querySelectorAll('[data-test-id="stop-button"]').some((el) => D.isStopButtonElement(el));
    },
  };

  let fakeNow = 100000;
  const FakeDate = { now: () => fakeNow };
  D.sleep = (ms) => {
    fakeNow += Math.max(10, Number(ms) || 10);
    return Promise.resolve();
  };

  const sandbox = {
    window: {},
    globalThis: {},
    document,
    Date: FakeDate,
    console,
    setTimeout,
    clearTimeout,
    __GWB_DOM__: D,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;

  const src = fs.readFileSync(
    path.join(__dirname, '..', 'extension', 'src', 'content', 'bridge', 'dom-approval.js'),
    'utf8'
  );
  vm.runInNewContext(src, sandbox, { filename: 'dom-approval.js' });
  return { D, root };
}

async function testChineseTaskCancelDialogConfirmed() {
  const { D, root } = loadApprovalSandbox();
  const stopBtn = makeElement('BUTTON');
  stopBtn.setAttribute('data-test-id', 'stop-button');
  root.appendChild(stopBtn);

  const dlg = makeElement('DIV');
  dlg.setAttribute('role', 'dialog');
  dlg.innerText = '要取消生成回答吗？ 如需提出新问题，你可以等待当前回答被取消，或发起新对话。 不要 是，取消';
  dlg.style.display = 'none';

  const noBtn = makeElement('BUTTON');
  noBtn.innerText = '不要';
  const yesBtn = makeElement('BUTTON');
  yesBtn.innerText = '是，取消';
  yesBtn.onclick = () => {
    dlg.style.display = 'none';
    stopBtn.isConnected = false;
  };
  dlg.appendChild(noBtn);
  dlg.appendChild(yesBtn);
  root.appendChild(dlg);

  stopBtn.onclick = () => {
    dlg.style.display = 'block';
  };

  const res = await D.stopTurnWithApprovalCleanup();
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.clickedStop, true);
  assert.strictEqual(res.confirmedCancelDialog, true);
  assert.strictEqual(res.stopped, true);
  assert.strictEqual(noBtn.clicked, 0, 'Must NOT click 不要');
  assert.strictEqual(yesBtn.clicked, 1, 'Must click 是，取消 once');
}

async function testEnglishTaskCancelDialogConfirmed() {
  const { D, root } = loadApprovalSandbox();
  const stopBtn = makeElement('BUTTON');
  stopBtn.setAttribute('data-test-id', 'stop-button');
  root.appendChild(stopBtn);

  const dlg = makeElement('MAT-DIALOG-CONTAINER');
  dlg.innerText = 'Cancel response? To ask a new question, wait for the response to be canceled or start a new chat. No Yes, cancel';
  dlg.style.display = 'none';

  const noBtn = makeElement('BUTTON');
  noBtn.innerText = 'No';
  const yesBtn = makeElement('BUTTON');
  yesBtn.innerText = 'Yes, cancel';
  yesBtn.onclick = () => {
    dlg.style.display = 'none';
    stopBtn.isConnected = false;
  };
  dlg.appendChild(noBtn);
  dlg.appendChild(yesBtn);
  root.appendChild(dlg);

  stopBtn.onclick = () => {
    dlg.style.display = 'block';
  };

  const res = await D.stopTurnWithApprovalCleanup();
  assert.strictEqual(res.confirmedCancelDialog, true);
  assert.strictEqual(res.stopped, true);
  assert.strictEqual(noBtn.clicked, 0);
  assert.strictEqual(yesBtn.clicked, 1);
}

async function testUnrelatedDialogIsNeverClicked() {
  const { D, root } = loadApprovalSandbox();
  const dlg = makeElement('DIV');
  dlg.setAttribute('role', 'dialog');
  dlg.innerText = 'Delete this conversation? This cannot be undone. Cancel Delete';
  const cancelBtn = makeElement('BUTTON');
  cancelBtn.innerText = 'Cancel';
  const delBtn = makeElement('BUTTON');
  delBtn.innerText = 'Delete';
  dlg.appendChild(cancelBtn);
  dlg.appendChild(delBtn);
  root.appendChild(dlg);

  assert.strictEqual(D.confirmCancelGenerationDialog(), false);
  assert.strictEqual(cancelBtn.clicked, 0);
  assert.strictEqual(delBtn.clicked, 0);
}

async function testChatModeDirectStopWithoutDialog() {
  const { D, root } = loadApprovalSandbox();
  const stopBtn = makeElement('BUTTON');
  stopBtn.setAttribute('data-test-id', 'stop-button');
  stopBtn.onclick = () => { stopBtn.isConnected = false; };
  root.appendChild(stopBtn);

  const res = await D.stopTurnWithApprovalCleanup();
  assert.strictEqual(res.clickedStop, true);
  assert.strictEqual(res.confirmedCancelDialog, false);
  assert.strictEqual(res.stopped, true);
}

async function testPreExistingResponsesNeverCapturedAfterRollback() {
  const oldComms = makeElement('MODEL-RESPONSE');
  oldComms.innerText = 'Old COMMS reply 04_COMMS.jpg';
  const oldVent = makeElement('MODEL-RESPONSE');
  oldVent.innerText = 'Canceled Vent reply';
  const freshReply = makeElement('MODEL-RESPONSE');
  freshReply.innerText = 'Fresh reply after auto-vision!\n[[VIEW_IMAGE: next.png]]';

  const body = makeElement('BODY');
  let containers = [oldComms, oldVent];
  const document = {
    body,
    querySelectorAll() { return []; },
  };
  let fakeNow = 500000;
  let tick = 0;
  const timers = [];
  const D = {
    state: { currentPermissionMode: 'auto' },
    getResponseContainers() { return containers; },
    getVisibleConfirmationCards() { return []; },
    hasActiveToolOrThinkingSpinner() { return false; },
    isStopButtonVisible() { return false; },
    detectComposerOrPageError() { return null; },
    autoExpandThoughtsIfCollapsed() {},
    hasResponseFinishedActionBar() { return false; },
    extractThinkingText() { return 'Thought step'; },
    extractResponseMarkdown(el) { return el ? el.innerText : ''; },
    computeMarkdownDelta(prev, next) { return next.startsWith(prev) ? next.slice(prev.length) : next; },
    countExistingUserTurns() { return 2; },
    sendBridgeEvent() {},
    normText(s) { return String(s || '').trim(); },
    isCssVisible() { return true; },
  };

  class FakeMutationObserver {
    observe() {}
    disconnect() {}
  }

  const sandbox = {
    window: {},
    globalThis: {},
    document,
    MutationObserver: FakeMutationObserver,
    Date: { now: () => fakeNow },
    setInterval(fn, ms) {
      const id = timers.length + 1;
      timers.push({ id, fn, ms, active: true });
      return id;
    },
    clearInterval(id) {
      const t = timers.find((x) => x.id === id);
      if (t) t.active = false;
    },
    console,
    __GWB_DOM__: D,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;

  const src = fs.readFileSync(
    path.join(__dirname, '..', 'extension', 'src', 'content', 'bridge', 'dom-turn-stream.js'),
    'utf8'
  );
  vm.runInNewContext(src, sandbox, { filename: 'dom-turn-stream.js' });

  const preExisting = new WeakSet([oldComms, oldVent]);
  const turnState = { cancelled: false, cleanup: null };
  const promise = D.streamTurnResponse({
    turnId: 'turn_rollback_test',
    turnState,
    beforeRespCount: 2,
    lastBeforeResp: oldVent,
    preExistingResponses: preExisting,
    existingUserTurns: 2,
    preExistingToolCards: new WeakSet(),
    settleMs: 1000,
    timeoutMs: 60000,
    rollbackFailFastMs: 20000,
  });

  // Tick 1: oldVent is removed by Gemini Task cancel rollback -> last container shrinks back to oldComms!
  containers = [oldComms];
  for (let i = 0; i < 6; i++) {
    fakeNow += 400;
    for (const t of timers) if (t.active) t.fn();
  }
  // Tick 2: real new response arrives with [[VIEW_IMAGE:...]] ending (should fast-settle in 1s, not 25s!)
  containers = [oldComms, freshReply];
  for (let i = 0; i < 10; i++) {
    fakeNow += 300;
    for (const t of timers) if (t.active) t.fn();
    tick += 1;
  }

  const res = await promise;
  assert.strictEqual(res.targetResp, freshReply, 'Must NEVER capture rolled-back oldComms reply');
  assert.ok(res.lastText.includes('Fresh reply after auto-vision'), 'Must return fresh reply text');
  assert.ok(tick <= 10, 'Ending with [[VIEW_IMAGE:...]] must fast-settle without waiting 25s');
}

async function testUnscrolledActionBarAutoScrollsAndCompletesPromptly() {
  const resp = makeElement('MODEL-RESPONSE');
  resp.innerText = '已修复配电室黑盒子并验证构建 0 报错，强刷即可看到正常亮起来的配电室。';
  let scrolledToBottom = false;
  let scrollCalls = 0;

  const body = makeElement('BODY');
  const document = { body, querySelectorAll() { return []; } };
  let fakeNow = 600000;
  const timers = [];
  const D = {
    state: { currentPermissionMode: 'auto' },
    getResponseContainers() { return [resp]; },
    getVisibleConfirmationCards() { return []; },
    hasActiveToolOrThinkingSpinner() { return false; },
    isStopButtonVisible() { return false; },
    detectComposerOrPageError() { return null; },
    autoExpandThoughtsIfCollapsed() {},
    hasResponseFinishedActionBar() { return scrolledToBottom; },
    scrollResponseFooterIntoView(el) {
      assert.strictEqual(el, resp);
      scrollCalls += 1;
      scrolledToBottom = true;
      return true;
    },
    extractThinkingText() { return 'Fixed power room black-box rendering and added visual checks.'; },
    extractResponseMarkdown(el) { return el ? el.innerText : ''; },
    computeMarkdownDelta(prev, next) { return next.startsWith(prev) ? next.slice(prev.length) : next; },
    countExistingUserTurns() { return 1; },
    sendBridgeEvent() {},
    normText(s) { return String(s || '').trim(); },
    isCssVisible() { return true; },
  };

  class FakeMutationObserver { observe() {} disconnect() {} }
  const sandbox = {
    window: {}, globalThis: {}, document, MutationObserver: FakeMutationObserver,
    Date: { now: () => fakeNow },
    setInterval(fn, ms) { const id = timers.length + 1; timers.push({ id, fn, ms, active: true }); return id; },
    clearInterval(id) { const t = timers.find((x) => x.id === id); if (t) t.active = false; },
    console, __GWB_DOM__: D,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  const src = fs.readFileSync(
    path.join(__dirname, '..', 'extension', 'src', 'content', 'bridge', 'dom-turn-stream.js'),
    'utf8'
  );
  vm.runInNewContext(src, sandbox, { filename: 'dom-turn-stream.js' });

  const turnState = { cancelled: false, cleanup: null };
  const promise = D.streamTurnResponse({
    turnId: 'turn_scroll_footer_test',
    turnState,
    beforeRespCount: 0,
    lastBeforeResp: null,
    preExistingResponses: new WeakSet(),
    existingUserTurns: 0,
    preExistingToolCards: new WeakSet(),
    settleMs: 1000,
    timeoutMs: 60000,
    rollbackFailFastMs: 20000,
  });

  // Advance only ~3.5s total — must auto-scroll footer into view and settle instead of waiting 25s!
  for (let i = 0; i < 12; i++) {
    fakeNow += 300;
    for (const t of timers) if (t.active) t.fn();
  }

  const res = await promise;
  assert.ok(scrollCalls >= 1, 'Must call scrollResponseFooterIntoView when action bar is off-viewport');
  assert.ok(res.lastText.includes('已修复配电室黑盒子'));
}

async function testCompletedThoughtHeaderCheckingDoesNotFreezeSpinner() {
  const resp = makeElement('MODEL-RESPONSE');
  const header = makeElement('DIV');
  header.className = 'thinking-header';
  header.textContent = 'Checking power room and verifying visual checks';
  resp.appendChild(header);
  header.matches = (sel) => sel.includes('thinking-header');
  resp.contains = (node) => node === resp || node === header;

  const body = makeElement('BODY');
  body.appendChild(resp);
  const document = {
    body,
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
  };
  const sandbox = {
    window: {},
    globalThis: {},
    document,
    getComputedStyle() { return { display: 'block', visibility: 'visible', opacity: '1' }; },
    console,
    setTimeout,
    chrome: { runtime: { sendMessage() {} } },
    __GWB_DOM__: { state: {} },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  const src = fs.readFileSync(
    path.join(__dirname, '..', 'extension', 'src', 'content', 'bridge', 'dom-utils.js'),
    'utf8'
  );
  vm.runInNewContext(src, sandbox, { filename: 'dom-utils.js' });
  const D = sandbox.__GWB_DOM__;
  // Stop button is NOT visible -> completed thought header with "Checking / verifying" must NOT count as spinning!
  assert.strictEqual(D.hasActiveToolOrThinkingSpinner(resp), false);
}

(async () => {
  await testChineseTaskCancelDialogConfirmed();
  await testEnglishTaskCancelDialogConfirmed();
  await testUnrelatedDialogIsNeverClicked();
  await testChatModeDirectStopWithoutDialog();
  await testPreExistingResponsesNeverCapturedAfterRollback();
  await testUnscrolledActionBarAutoScrollsAndCompletesPromptly();
  await testCompletedThoughtHeaderCheckingDoesNotFreezeSpinner();
  console.log('test_dom_stop_dialog.cjs: all assertions passed');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
