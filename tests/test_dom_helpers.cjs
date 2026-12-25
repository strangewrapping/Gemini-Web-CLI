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

module.exports = {
  loadBridgeDomSource,
  makeElement,
  waitForEvent,
  testConversationLifecycleDom,
};
