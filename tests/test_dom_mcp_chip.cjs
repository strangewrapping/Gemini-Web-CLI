// Cold-load MCP @chip retry + hidden Chrome (0x0 rect) + stale overlay dismissal DOM test.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { makeElement } = require('./test_dom_helpers.cjs');

async function testMcpChipColdLoadRetryAndHiddenWindow(source) {
  const events = [];
  let escPressed = false;
  let staleMenuOpen = true;
  let mentionVisible = false;
  let mentionClicked = false;
  let sawSeparateAt = false;
  let appendedFallbackP = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  editor.appendChild = () => { appendedFallbackP = true; };
  const staleMenu = makeElement('div');
  staleMenu.attrs['role'] = 'menu';

  const mentionOpt = makeElement('button');
  mentionOpt.attrs['role'] = 'option';
  mentionOpt.textContent = 'Local Shell Mcp';
  mentionOpt.innerText = 'Local Shell Mcp';
  mentionOpt.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
  mentionOpt.click = () => {
    mentionClicked = true;
    mentionVisible = false;
    editor.innerText = '@Local Shell Mcp';
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener() {} },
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
      createElement: (tag) => makeElement(tag),
      dispatchEvent(ev) {
        if (ev && ev.key === 'Escape') { escPressed = true; staleMenuOpen = false; }
        return true;
      },
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') {
          editor.innerText += val;
          editor.textContent += val;
          if (val === '@') { sawSeparateAt = true; mentionVisible = true; }
          return true;
        }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('.cdk-overlay-pane')) return staleMenuOpen ? [staleMenu] : [];
        if (sel.includes('.cdk-overlay-container [role="option"]')) return mentionVisible ? [mentionOpt] : [];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t, opts) { this.type = t; Object.assign(this, opts || {}); },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  const res = await context.__GWB_DOM__.injectMcpChipPrefix(
    editor,
    { app_name: 'Local Shell Mcp', chip_query: 'Local', trigger_chip: true, chip_wait_ms: 260 },
    'turn_chip_cold_1',
  );
  assert.equal(escPressed, true, 'must dismiss stale overlay menu before typing @chip');
  assert.equal(sawSeparateAt, true, 'must retry with separate "@" keystroke on cold load');
  assert.equal(mentionClicked, true, 'must click hidden-window 0x0 mention option via isCssVisible');
  assert.equal(appendedFallbackP, false, 'trailing space insert must not trigger fallback <p> append');
  assert.equal(res.chipTriggered, true);
  assert.equal(events.some((e) => e.stage === 'chip_fallback'), false);
  assert.equal(events.some((e) => e.stage === 'chip_bound'), true);
}

function testEstimateDomContextDeduplicatesNestedUserQueries(source) {
  const outer = makeElement('user-query');
  const mid = makeElement('div');
  mid.className = 'user-query-container';
  const inner = makeElement('div');
  inner.attrs['data-test-id'] = 'user-query';
  const payloadText = 'A'.repeat(22000); // ~10,000 tokens
  outer.innerText = payloadText;
  outer.textContent = payloadText;
  mid.innerText = payloadText;
  mid.textContent = payloadText;
  inner.innerText = payloadText;
  inner.textContent = payloadText;
  outer.contains = (el) => el === outer || el === mid || el === inner;
  mid.contains = (el) => el === mid || el === inner;
  inner.contains = (el) => el === inner;

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel === 'user-query') return [outer];
        if (sel.includes('user-query')) return [outer, mid, inner];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/newchat1234', pathname: '/app/newchat1234' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  const stats = context.__GWB_DOM__.estimateDomContext();
  assert.equal(stats.turns, 1, 'nested user-query wrappers must count as 1 turn, not 3-4x');
  assert.equal(stats.userTurns, 1);
  assert.equal(stats.estInTokens, 10000, 'nested user-query text must not be summed multiple times');
}

async function testAsyncAtomicPasteDoesNotDoubleInsert(source) {
  let execInsertCount = 0;
  const longPrompt = '[Session Handoff Brief]\n' + '- item line with markdown\n'.repeat(20) + '继续';
  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  editor.dispatchEvent = (ev) => {
    if (ev && ev.type === 'paste') {
      ev.defaultPrevented = true;
      const pasted = ev.clipboardData && ev.clipboardData.getData('text/plain');
      setTimeout(() => {
        editor.innerText += pasted;
        editor.textContent += pasted;
      }, 20);
    }
    return true;
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      createElement: (tag) => makeElement(tag),
      execCommand(cmd, _ui, val) {
        if (cmd === 'insertText') {
          execInsertCount++;
          editor.innerText += val;
          editor.textContent += val;
          return true;
        }
        return false;
      },
      querySelectorAll() { return []; },
      querySelector() { return null; },
    },
    DataTransfer: function DataTransfer() {
      const store = {};
      this.setData = (k, v) => { store[k] = String(v); };
      this.getData = (k) => store[k] || '';
    },
    ClipboardEvent: function ClipboardEvent(t, opts) {
      this.type = t;
      this.defaultPrevented = false;
      this.clipboardData = opts && opts.clipboardData;
    },
    KeyboardEvent: function KeyboardEvent(t, opts) { this.type = t; Object.assign(this, opts || {}); },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  await context.__GWB_DOM__.insertTextAtCursor(editor, longPrompt);
  assert.equal(execInsertCount, 0, 'async Quill paste must NOT fall through to execCommand double-insert');
  assert.equal(editor.innerText, longPrompt, 'prompt must be inserted exactly once');
}

async function testHiddenWindowMultiImageAttachDetection(source) {
  let pasteCalls = 0;
  let fileInputCalls = 0;
  let dropCalls = 0;
  const previews = [];

  const area = makeElement('input-container');
  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.closest = (sel) => (sel.includes('input-container') ? area : null);

  const fileInput = makeElement('input');
  fileInput.dispatchEvent = () => { fileInputCalls++; return true; };

  const previewContainer = makeElement('uploader-file-preview-container');
  previewContainer.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });

  editor.dispatchEvent = (ev) => {
    if (ev && ev.type === 'paste') {
      pasteCalls++;
      const count = (ev.clipboardData && ev.clipboardData.files && ev.clipboardData.files.length) || 0;
      for (let i = 0; i < count; i++) {
        const item = makeElement('uploader-file-preview');
        // Hidden Chrome window: 0x0 rect AND paused CSS fade-in animation at opacity:0!
        item.getBoundingClientRect = () => ({ left: 0, top: 0, width: 0, height: 0 });
        item.style.opacity = '0';
        previews.push(item);
      }
      previewContainer.contains = (el) => el === previewContainer || previews.includes(el);
    }
    return true;
  };
  area.dispatchEvent = (ev) => {
    if (ev && ev.type === 'drop') dropCalls++;
    return true;
  };
  area.querySelectorAll = (sel) => {
    if (sel.includes('input[type="file"]')) return [fileInput];
    if (sel.includes('uploader-file-preview')) return previews.slice();
    return [];
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    document: { body: makeElement('body'), querySelectorAll: () => [], querySelector: () => null },
    DataTransfer: function DataTransfer() {
      const files = [];
      this.files = files;
      this.items = { add: (f) => files.push(f) };
    },
    File: function File(parts, name, opts) { this.parts = parts; this.name = name; this.type = (opts && opts.type) || ''; },
    ClipboardEvent: function ClipboardEvent(t, opts) { this.type = t; this.clipboardData = opts && opts.clipboardData; },
    DragEvent: function DragEvent(t, opts) { this.type = t; this.dataTransfer = opts && opts.dataTransfer; },
    Event: function Event(t) { this.type = t; },
    atob: (b64) => Buffer.from(b64, 'base64').toString('binary'),
    Uint8Array,
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  const ok = await context.__GWB_DOM__.attachImages(
    editor,
    [
      { mimeType: 'image/png', filename: 'a.png', dataBase64: 'iVBORw0KGgo=' },
      { mimeType: 'image/png', filename: 'b.png', dataBase64: 'iVBORw0KGgo=' },
    ],
    'turn_img_hidden_1',
    null,
  );
  assert.equal(ok, true, '2 images in hidden 0x0 Chrome window must be detected as attached');
  assert.equal(pasteCalls, 1, 'must succeed on first paste without retrying');
  assert.equal(fileInputCalls, 0, 'must NOT fall through to file input (no 2x duplicate upload)');
  assert.equal(dropCalls, 0, 'must NOT fall through to drop (no 3x duplicate upload)');
}

module.exports = {
  testMcpChipColdLoadRetryAndHiddenWindow,
  testEstimateDomContextDeduplicatesNestedUserQueries,
  testAsyncAtomicPasteDoesNotDoubleInsert,
  testHiddenWindowMultiImageAttachDetection,
};
