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

async function testSandboxCodeWithoutActionBarWaitsAndLightboxAutoCloses(source) {
  const events = [];
  let listener = null;
  let lightboxOpen = true;
  let lightboxClosed = false;
  let finishedBarVisible = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';

  const lb = makeElement('image-viewer');
  const lbImg = makeElement('img');
  lbImg.src = 'blob:https://gemini.google.com/abc';
  lbImg.currentSrc = lbImg.src;
  const lbBack = makeElement('button');
  lbBack.attrs['aria-label'] = '返回';
  lbBack.click = () => { lightboxOpen = false; lightboxClosed = true; };
  lb.querySelectorAll = (sel) => (sel === 'img' ? [lbImg] : []);
  lb.querySelector = (sel) => (sel.includes('返回') ? lbBack : null);

  const resp = makeElement('model-response');
  const thoughtP = makeElement('p');
  thoughtP.textContent = 'Designing pixel-art peek animations';
  const codeBlock = makeElement('code-block');
  const preEl = makeElement('pre');
  preEl.textContent = 'import os\nprint("sandbox")';
  codeBlock.querySelector = (sel) => (sel.includes('pre') ? preEl : null);
  const msgContent = makeElement('message-content');
  msgContent.parentElement = resp;
  msgContent.childNodes = [codeBlock];
  const thumbBtn = makeElement('button');
  thumbBtn.attrs['aria-label'] = '很棒的回答';

  resp.querySelectorAll = (sel) => {
    if (sel.includes('message-content')) return [msgContent];
    if (sel.includes('model-thoughts')) return [thoughtP];
    if (sel.includes('thumb-up-button') || sel.includes('很棒的回答')) return finishedBarVisible ? [thumbBtn] : [];
    return [];
  };
  resp.querySelector = (sel) => (sel.includes('model-thoughts') ? thoughtP : null);

  let responses = [];
  sendBtn.click = () => {
    responses = [resp];
    setTimeout(() => {
      msgContent.childNodes = [codeBlock, { nodeType: 3, nodeValue: '\n最终结论已完成。' }];
      finishedBarVisible = true;
    }, 260);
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
      dispatchEvent() { return true; },
      querySelectorAll(sel) {
        if (sel.includes('image-viewer')) return lightboxOpen ? [lb] : [];
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('发送')) return [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/5492fc4c1d97f960', pathname: '/app/5492fc4c1d97f960' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);
  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_sandbox_1', text: '现在呢', settleMs: 60 } }, {}, () => {});

  // At 180ms (well past settleMs=60ms), sandbox code is present without finished action bar -> must NOT be TURN_DONE yet!
  await new Promise((r) => setTimeout(r, 180));
  assert.equal(lightboxClosed, true, 'stray image lightbox must be auto-closed before turn starts');
  assert.equal(events.some((e) => e.type === 'TURN_DONE'), false, 'must NOT end turn prematurely while only sandbox code & thinking exist without action bar');

  const deadline = Date.now() + 3000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE')) {
    await new Promise((r) => setTimeout(r, 30));
  }
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, 'TURN_DONE must fire once finished action bar appears');
  assert.ok(done.finalText.includes('最终结论已完成'));
}

function testAutoExpandThoughtsNeverClicksMenuOrImageButtons(source) {
  let menuClicked = false;
  let imageClicked = false;
  let thoughtClicked = false;

  const menuBtn = makeElement('button');
  menuBtn.className = 'mat-mdc-menu-trigger';
  menuBtn.attrs['aria-expanded'] = 'false';
  menuBtn.attrs['aria-haspopup'] = 'menu';
  menuBtn.attrs['aria-label'] = '更多选项';
  menuBtn.click = () => { menuClicked = true; };

  const imgBtn = makeElement('button');
  imgBtn.attrs['aria-expanded'] = 'false';
  imgBtn.closest = (sel) => (sel.includes('message-content') ? {} : null);
  imgBtn.click = () => { imageClicked = true; };

  const thoughtBtn = makeElement('button');
  thoughtBtn.className = 'thoughts-header-button';
  thoughtBtn.attrs['aria-expanded'] = 'false';
  thoughtBtn.textContent = '显示思考过程';
  thoughtBtn.click = () => { thoughtClicked = true; };

  const resp = makeElement('model-response');
  resp.querySelectorAll = (sel) => {
    assert.equal(sel.includes('[class*="thought"]'), false, 'must NOT use broad [class*="thought"] wildcard');
    return [menuBtn, imgBtn, thoughtBtn];
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    document: { body: makeElement('body'), querySelectorAll: () => [], querySelector: () => null },
    location: { href: 'https://gemini.google.com/app/94659e0631378bfd', pathname: '/app/94659e0631378bfd' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  context.__GWB_DOM__.autoExpandThoughtsIfCollapsed(resp, new WeakSet());
  assert.equal(menuClicked, false, 'must NEVER click mat-menu-trigger / table export popup menu');
  assert.equal(imageClicked, false, 'must NEVER click buttons inside message-content / image containers');
  assert.equal(thoughtClicked, true, 'must still click genuine thought-toggle button');
}

async function testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode(source) {
  const events = [];
  let listener = null;
  let finishedBarVisible = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送消息';

  const resp = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = resp;

  const codeBlock = makeElement('code-block');
  const langSpan = makeElement('span');
  langSpan.textContent = '';
  const preCode = makeElement('code');
  preCode.textContent = '';
  codeBlock.querySelector = (sel) => {
    if (sel.includes('code-block-decoration')) return langSpan;
    if (sel.includes('code')) return preCode;
    return null;
  };
  msgContent.childNodes = [codeBlock];

  const thumbBtn = makeElement('button');
  thumbBtn.attrs['aria-label'] = '很棒的回答';
  const spinnerEl = makeElement('mat-progress-spinner');
  let isSpinning = true;

  resp.querySelectorAll = (sel) => {
    if (sel.includes('message-content')) return [msgContent];
    if (sel.includes('mat-progress-spinner')) return isSpinning ? [spinnerEl] : [];
    if (sel.includes('thumb-up-button') || sel.includes('很棒的回答')) return finishedBarVisible ? [thumbBtn] : [];
    return [];
  };
  resp.querySelector = () => null;
  resp.contains = (el) => el === spinnerEl || el === msgContent;

  let responses = [];
  sendBtn.click = () => {
    responses = [resp];
    // Poll 1: empty <code-block> mounted while stopVisible=false, spinning=true, !hasActionBar
    setTimeout(() => {
      preCode.textContent = 'import os\nimport weasyprint';
    }, 90);
    setTimeout(() => {
      langSpan.textContent = 'python';
      preCode.textContent = 'import os\nimport weasyprint\nBASE_CSS = """\n* { margin: 0; }\n"""';
    }, 180);
    setTimeout(() => {
      isSpinning = false;
      finishedBarVisible = true;
    }, 260);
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
        if (sel.includes('发送')) return [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/5492fc4c1d97f960', pathname: '/app/5492fc4c1d97f960' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);
  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_code_stream_1', text: 'run', settleMs: 60 } }, {}, () => {});

  const deadline = Date.now() + 3000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE')) {
    await new Promise((r) => setTimeout(r, 30));
  }
  const deltas = events.filter((e) => e.type === 'STREAM_DELTA').map((e) => e.delta);
  const combined = deltas.join('');
  assert.equal((combined.match(/```/g) || []).length, 2, 'must emit exactly one opening and one closing fence: ' + JSON.stringify(deltas));
  assert.ok(!combined.includes('```\n\n```'), 'empty <code-block> placeholder must not emit empty text card');
  assert.ok(combined.includes('import weasyprint') && combined.includes('* { margin: 0; }'), 'code body must stay intact inside fence');
}

async function testTaskModeSendButtonInvariantAndSingleFileInput(source) {
  let pasteCount = 0;
  let fileInputChangeCount = 0;
  let dropCount = 0;
  let sendBtnReady = false;
  const externalBlobImgs = [];

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.innerText = '';
  editor.closest = () => formArea;
  editor.focus = () => {};
  editor.dispatchEvent = (ev) => {
    if (ev && ev.type === 'paste') {
      pasteCount++;
      // Simulate Task mode: thumbnails render OUTSIDE formArea + Send button turns enabled
      setTimeout(() => {
        for (let i = 0; i < 4; i++) {
          const im = makeElement('img');
          im.src = 'blob:https://gemini.google.com/task-' + i;
          im.closest = () => null;
          externalBlobImgs.push(im);
        }
        sendBtnReady = true;
      }, 100);
    }
    return true;
  };

  const inp1 = makeElement('input');
  inp1.attrs.accept = 'image/*';
  inp1.dispatchEvent = () => { fileInputChangeCount++; return true; };
  const inp2 = makeElement('input');
  inp2.dispatchEvent = () => { fileInputChangeCount++; return true; };

  const formArea = makeElement('input-area-v2');
  formArea.querySelectorAll = (sel) => (sel.includes('input[type="file"]') ? [inp1, inp2] : []);
  formArea.dispatchEvent = (ev) => { if (ev && ev.type === 'drop') dropCount++; return true; };

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送消息';

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      documentElement: makeElement('html'),
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel.includes('img[src^="blob:"]')) return externalBlobImgs;
        if (sel.includes('发送')) return sendBtnReady ? [sendBtn] : [];
        if (sel.includes('input[type="file"]')) return [inp1, inp2];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/94659e0631378bfd', pathname: '/app/94659e0631378bfd' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    File: class { constructor(p, n, o) { this.name = n; this.type = (o && o.type) || ''; } },
    DataTransfer: class { constructor() { this.files = []; this.items = { add: (f) => this.files.push(f) }; } },
    ClipboardEvent: function ClipboardEvent(t, o) { this.type = t; this.clipboardData = o && o.clipboardData; },
    DragEvent: function DragEvent(t, o) { this.type = t; this.dataTransfer = o && o.dataTransfer; },
    Event: function Event(t) { this.type = t; },
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);
  const imgs = [1, 2, 3, 4].map((i) => ({ mimeType: 'image/png', dataBase64: 'iVBORw0KGgo=', filename: `shot_${i}.png` }));
  const ok = await context.__GWB_DOM__.attachImages(editor, imgs, 'turn_task_img_1', { cancelled: false });
  assert.equal(ok, true, 'Task mode external blob thumbnails + Send button invariant must succeed on 1st paste');
  assert.equal(pasteCount, 1, 'must paste exactly once');
  assert.equal(fileInputChangeCount, 0, 'must NOT duplicate via file input after paste succeeded');
  assert.equal(dropCount, 0, 'must NOT duplicate via drop after paste succeeded');
}

module.exports = {
  testMcpChipColdLoadRetryAndHiddenWindow,
  testEstimateDomContextDeduplicatesNestedUserQueries,
  testAsyncAtomicPasteDoesNotDoubleInsert,
  testHiddenWindowMultiImageAttachDetection,
  testSandboxCodeWithoutActionBarWaitsAndLightboxAutoCloses,
  testAutoExpandThoughtsNeverClicksMenuOrImageButtons,
  testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode,
  testTaskModeSendButtonInvariantAndSingleFileInput,
};
