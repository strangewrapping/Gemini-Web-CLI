// Shared DOM test harness helpers & conversation lifecycle DOM tests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function loadBridgeDomSource() {
  const extDir = path.join(__dirname, '..', 'extension');
  const manifest = JSON.parse(fs.readFileSync(path.join(extDir, 'manifest.json'), 'utf8'));
  const scripts = (manifest.content_scripts && manifest.content_scripts[1] && manifest.content_scripts[1].js) || [];
  const bridgeScripts = scripts.filter(
    (s) => s.startsWith('src/content/bridge/') || s === 'src/content/bridge-dom.js'
  );
  assert.ok(bridgeScripts.length >= 2, 'manifest.json must list modular bridge content scripts');
  return bridgeScripts
    .map((rel) => fs.readFileSync(path.join(extDir, rel), 'utf8'))
    .join('\n;\n');
}

function makeElement(tag) {
  return {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    isConnected: true,
    hidden: false,
    disabled: false,
    className: '',
    classList: { add() {}, remove() {} },
    innerText: '',
    textContent: '',
    parentElement: null,
    childNodes: [],
    style: { display: 'block', visibility: 'visible', opacity: '1' },
    attrs: {},
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 30 }; },
    closest() { return null; },
    contains(other) { return other === this; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    cloneNode() { return { querySelectorAll: () => [], innerText: this.innerText, textContent: this.textContent }; },
    focus() {},
    click() {},
    dispatchEvent() { return true; },
  };
}

async function waitForEvent(events, pred, timeoutMs = 2500) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const hit = events.find(pred);
    if (hit) return hit;
    await new Promise((r) => setTimeout(r, 40));
  }
  return events.find(pred) || null;
}

// 4) Conversation lifecycle helpers: extractConversationIdFromUrl, renameConversation, deleteConversation
async function testConversationLifecycleDom(source) {
  let menuOpen = false;
  let renameDialogOpen = false;
  let deleteDialogOpen = false;
  let currentTitle = 'Quarterly Architecture Review';
  let rowExists = true;
  const clickedLog = [];

  const rowLink = makeElement('a');
  rowLink.attrs['href'] = '/app/abc1234567';
  const titleSpan = makeElement('span');
  Object.defineProperty(titleSpan, 'innerText', { get: () => currentTitle, set: (v) => { currentTitle = v; } });
  Object.defineProperty(titleSpan, 'textContent', { get: () => currentTitle, set: (v) => { currentTitle = v; } });
  Object.defineProperty(rowLink, 'innerText', { get: () => currentTitle });
  Object.defineProperty(rowLink, 'textContent', { get: () => currentTitle });
  rowLink.querySelectorAll = () => [];
  rowLink.querySelector = () => null;

  const rowContainer = makeElement('div');
  rowContainer.attrs['role'] = 'listitem';
  rowLink.parentElement = rowContainer;

  const moreBtn = makeElement('button');
  moreBtn.attrs['aria-label'] = 'More options';
  moreBtn.parentElement = rowContainer;
  moreBtn.click = () => { menuOpen = true; clickedLog.push('more'); };
  moreBtn.dispatchEvent = () => true;

  rowContainer.querySelectorAll = (sel) => {
    if (sel.includes('a[href*="/app/"]')) return rowExists ? [rowLink] : [];
    if (sel.includes('button')) return [moreBtn];
    return [];
  };

  const renameMenuItem = makeElement('button');
  renameMenuItem.attrs['role'] = 'menuitem';
  renameMenuItem.innerText = 'Rename';
  renameMenuItem.textContent = 'Rename';
  renameMenuItem.click = () => { menuOpen = false; renameDialogOpen = true; clickedLog.push('menu_rename'); };

  const deleteMenuItem = makeElement('button');
  deleteMenuItem.attrs['role'] = 'menuitem';
  deleteMenuItem.innerText = 'Delete';
  deleteMenuItem.textContent = 'Delete';
  deleteMenuItem.click = () => { menuOpen = false; deleteDialogOpen = true; clickedLog.push('menu_delete'); };

  const renameDialog = makeElement('div');
  renameDialog.attrs['role'] = 'dialog';
  const renameInput = makeElement('input');
  renameInput.type = 'text';
  renameInput.value = currentTitle;
  renameInput.select = () => {};
  const renameConfirmBtn = makeElement('button');
  renameConfirmBtn.innerText = 'Rename';
  renameConfirmBtn.textContent = 'Rename';
  renameConfirmBtn.click = () => {
    currentTitle = renameInput.value;
    renameDialogOpen = false;
    clickedLog.push('confirm_rename');
  };
  renameDialog.querySelectorAll = (sel) => {
    if (sel.includes('input')) return [renameInput];
    if (sel.includes('button')) return [renameConfirmBtn];
    return [];
  };

  const deleteDialog = makeElement('div');
  deleteDialog.attrs['role'] = 'dialog';
  const deleteConfirmBtn = makeElement('button');
  deleteConfirmBtn.innerText = 'Delete';
  deleteConfirmBtn.textContent = 'Delete';
  deleteConfirmBtn.click = () => {
    deleteDialogOpen = false;
    rowExists = false;
    clickedLog.push('confirm_delete');
  };
  deleteDialog.querySelectorAll = (sel) => {
    if (sel.includes('button')) return [deleteConfirmBtn];
    return [];
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel.includes('a[href*="/app/"]')) return rowExists ? [rowLink] : [];
        if (sel.includes('[role="menuitem"]') || sel.includes('mat-menu-item')) {
          return menuOpen ? [renameMenuItem, deleteMenuItem] : [];
        }
        if (sel.includes('input')) return renameDialogOpen ? [renameInput] : [];
        if (sel.includes('[role="dialog"]') || sel.includes('mat-dialog-container')) {
          if (renameDialogOpen) return [renameDialog];
          if (deleteDialogOpen) return [deleteDialog];
          return [];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/abc1234567', pathname: '/app/abc1234567' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout,
    clearTimeout,
    Date,
    Promise,
  };
  vm.runInNewContext(source, context);
  const dom = context.GeminiBridgeDOM;

  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/abc1234567'), 'abc1234567');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/abc1234567?hl=zh'), 'abc1234567');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/settings'), '');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app'), '');

  const r1 = await dom.renameConversation({ conversationId: 'abc1234567', prefix: '[CLI-DSH]' });
  assert.equal(r1.ok, true, 'rename should succeed: ' + JSON.stringify(r1));
  assert.equal(r1.skipped, false);
  assert.equal(r1.title, '[CLI-DSH] Quarterly Architecture Review');
  assert.equal(currentTitle, '[CLI-DSH] Quarterly Architecture Review');

  const r2 = await dom.renameConversation({ conversationId: 'abc1234567', prefix: '[CLI-DSH]' });
  assert.equal(r2.ok, true);
  assert.equal(r2.skipped, true, 'already prefixed title must be skipped idempotently');

  context.location.href = 'https://gemini.google.com/app';
  context.location.pathname = '/app';
  const dRefuse = await dom.deleteConversation({});
  assert.equal(dRefuse.ok, false, 'deleteConversation must refuse without a valid conversationId');

  const d1 = await dom.deleteConversation({ conversationId: 'abc1234567' });
  assert.equal(d1.ok, true, 'delete should succeed: ' + JSON.stringify(d1));
  assert.equal(d1.deleted, true);
  assert.equal(d1.conversationId, 'abc1234567');
  assert.equal(rowExists, false);

  rowExists = true;
  deleteConfirmBtn.click = () => {
    deleteDialogOpen = false;
    clickedLog.push('confirm_delete_stuck');
  };
  const dStuck = await dom.deleteConversation({ conversationId: 'abc1234567' });
  assert.equal(dStuck.ok, false, 'delete must fail if conversation row remains after timeout');
  assert.equal(dStuck.deleted, false);
}

// 5) Stopping while a permission confirmation card is open must deny FIRST, then click Stop
async function testStopDeniesPendingApprovalThenClicksStop(source) {
  let listener = null;
  let cardVisible = true;
  let stopVisible = false;
  const order = [];

  const card = makeElement('remy-confirmation-card-v2');
  // Hidden Chrome window: 0x0 bounding rect
  card.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  const allowBtn = makeElement('button');
  allowBtn.innerText = '允许一次';
  allowBtn.textContent = '允许一次';
  allowBtn.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  const denyBtn = makeElement('button');
  denyBtn.innerText = '不允许';
  denyBtn.textContent = '不允许';
  denyBtn.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  denyBtn.click = () => {
    order.push('deny');
    cardVisible = false;
    setTimeout(() => { stopVisible = true; }, 80);
  };
  card.querySelectorAll = (sel) => (sel.includes('button') ? [allowBtn, denyBtn] : []);

  const stopBtn = makeElement('button');
  stopBtn.attrs['aria-label'] = '停止生成';
  stopBtn.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  stopBtn.click = () => {
    order.push('stop');
    stopVisible = false;
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage: () => Promise.resolve(),
      },
    },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel.includes('remy-confirmation-card-v2')) return cardVisible ? [card] : [];
        if (sel.includes('aria-label*="Stop"') || sel.includes('aria-label*="停止"')) return stopVisible ? [stopBtn] : [];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/abc1234567', pathname: '/app/abc1234567' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  assert.ok(listener);

  const resp = await new Promise((resolve) => {
    const keepOpen = listener({ type: 'BRIDGE_STOP_TURN' }, {}, resolve);
    assert.equal(keepOpen, true, 'BRIDGE_STOP_TURN must respond asynchronously');
  });
  assert.equal(resp.ok, true);
  assert.equal(resp.deniedApproval, true, 'must deny pending approval card first');
  assert.equal(resp.clickedStop, true, 'must click Stop button after denying approval');
  assert.deepEqual(order, ['deny', 'stop'], 'deny must happen strictly before clicking Stop');
}

// 6) Hidden Chrome window (0x0 rects): CSS-visible Stop button must block premature TURN_DONE
async function testHiddenWindowStopPreventsPrematureTurnDone(source) {
  const events = [];
  let listener = null;
  let stopVisible = false;
  let responses = [];

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';

  const stopBtn = makeElement('button');
  stopBtn.attrs['aria-label'] = '停止生成';
  stopBtn.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });

  const respContainer = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = respContainer;
  msgContent.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  msgContent.childNodes = [{ nodeType: 3, nodeValue: '正在处理中...' }];
  respContainer.querySelectorAll = (sel) => (sel.includes('message-content') ? [msgContent] : []);

  let stopClearedAt = 0;
  sendBtn.click = () => {
    stopVisible = true;
    responses = [respContainer];
    // Stay silent with partial text for 300ms (> settleMs=60ms) while Stop is CSS-visible
    setTimeout(() => {
      msgContent.childNodes = [{ nodeType: 3, nodeValue: '正在处理中... 最终结果已完成' }];
      stopVisible = false;
      stopClearedAt = Date.now();
    }, 300);
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT') events.push(Object.assign({ _ts: Date.now() }, msg.event));
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') { editor.innerText += val; editor.textContent += val; return true; }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('aria-label*="发送"') || sel.includes('button.send-button')) return stopVisible ? [stopBtn] : [sendBtn];
        if (sel.includes('aria-label*="Stop"') || sel.includes('aria-label*="停止"')) return stopVisible ? [stopBtn] : [];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: class { observe() {} disconnect() {} },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);

  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_hidden_stop_1', text: 'run task', settleMs: 60 } }, {}, () => {});
  const doneEv = await waitForEvent(events, (e) => e.type === 'TURN_DONE' && e.turnId === 'turn_hidden_stop_1', 3500);
  assert.ok(doneEv, 'TURN_DONE must eventually fire after hidden Stop clears');
  assert.ok(stopClearedAt > 0 && doneEv._ts >= stopClearedAt, 'TURN_DONE must NEVER fire while hidden Stop button is still CSS-visible');
  assert.ok(doneEv.finalText.includes('最终结果已完成'), 'finalText must include text rendered right before Stop cleared');
}

// 7) Waiting on a pending approval card must pause the turn timeout clock (never time out while awaiting user)
async function testApprovalWaitPausesDomTimeout(source) {
  const events = [];
  let listener = null;
  let cardVisible = false;
  let responses = [];

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';

  const card = makeElement('remy-confirmation-card-v2');
  const allowBtn = makeElement('button');
  allowBtn.innerText = '允许一次';
  allowBtn.textContent = '允许一次';
  const denyBtn = makeElement('button');
  denyBtn.innerText = '不允许';
  denyBtn.textContent = '不允许';
  card.querySelectorAll = (sel) => (sel.includes('button') ? [allowBtn, denyBtn] : []);

  const respContainer = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = respContainer;
  msgContent.childNodes = [];
  respContainer.querySelectorAll = (sel) => {
    if (sel.includes('remy-confirmation-card-v2')) return cardVisible ? [card] : [];
    if (sel.includes('message-content')) return [msgContent];
    return [];
  };

  sendBtn.click = () => {
    cardVisible = true;
    responses = [respContainer];
    // Hold approval card open for 300ms (> turnTimeoutS=0.15s), then approve & finish
    setTimeout(() => {
      cardVisible = false;
      msgContent.childNodes = [{ nodeType: 3, nodeValue: '审批后顺利完成' }];
    }, 300);
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT') events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') { editor.innerText += val; editor.textContent += val; return true; }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('aria-label*="发送"') || sel.includes('button.send-button')) return [sendBtn];
        if (sel.includes('remy-confirmation-card-v2')) return cardVisible ? [card] : [];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: class { observe() {} disconnect() {} },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);

  listener(
    { type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_ap_pause_1', text: 'run', settleMs: 60, turnTimeoutS: 0.15 } },
    {},
    () => {},
  );
  // Wait past turnTimeoutS (150ms) while card is open (300ms) and verify streaming resumes after approval
  const deltaEv = await waitForEvent(
    events,
    (e) => e.type === 'STREAM_DELTA' && String(e.delta || '').includes('审批后顺利完成'),
    1500,
  );
  const errEv = events.find((e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_ap_pause_1');
  assert.equal(errEv, undefined, 'must NOT time out while waiting on confirmation card: ' + JSON.stringify(errEv));
  assert.ok(deltaEv, 'must keep streaming after approval');
  listener({ type: 'BRIDGE_STOP_TURN' }, {}, () => {});
}

module.exports = {
  loadBridgeDomSource,
  makeElement,
  waitForEvent,
  testConversationLifecycleDom,
  testStopDeniesPendingApprovalThenClicksStop,
  testHiddenWindowStopPreventsPrematureTurnDone,
  testApprovalWaitPausesDomTimeout,
};
