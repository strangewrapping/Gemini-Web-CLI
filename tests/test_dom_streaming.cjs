// Focused DOM streaming, multi-image attach, and sliding-timeout regression tests.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { makeElement } = require('./test_dom_helpers.cjs');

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

async function testActiveThinkingProgressExtendsTurnTimeout(source) {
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
  stopBtn.attrs['aria-label'] = '停止回答';

  const resp = makeElement('model-response');
  const thoughtP = makeElement('p');
  thoughtP.textContent = 'Step 1: running unit tests';
  const msgContent = makeElement('message-content');
  msgContent.parentElement = resp;
  msgContent.childNodes = [];
  const thumbBtn = makeElement('button');
  thumbBtn.attrs['aria-label'] = '很棒的回答';
  let finished = false;

  resp.querySelectorAll = (sel) => {
    if (sel.includes('model-thoughts')) return [thoughtP];
    if (sel.includes('message-content')) return [msgContent];
    if (sel.includes('很棒的回答')) return finished ? [thumbBtn] : [];
    return [];
  };

  sendBtn.click = () => {
    stopVisible = true;
    responses = [resp];
    // turnTimeoutS = 0.22s (220ms); keep emitting new thinking progress every 100ms up to 440ms (> 2x timeout!)
    setTimeout(() => { thoughtP.textContent = 'Step 1: running unit tests\nStep 2: running preflight'; }, 100);
    setTimeout(() => { thoughtP.textContent = 'Step 1: running unit tests\nStep 2: running preflight\nStep 3: verifying gates'; }, 210);
    setTimeout(() => { thoughtP.textContent = 'Step 1: running unit tests\nStep 2: running preflight\nStep 3: verifying gates\nStep 4: summarizing'; }, 320);
    setTimeout(() => {
      stopVisible = false;
      finished = true;
      msgContent.childNodes = [{ nodeType: 3, nodeValue: '长任务全部门禁通过。' }];
    }, 430);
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
        if (sel.includes('停止')) return stopVisible ? [stopBtn] : [];
        if (sel.includes('发送')) return stopVisible ? [stopBtn] : [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/longtask1234', pathname: '/app/longtask1234' },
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
  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_long_1', text: 'run long task', settleMs: 50, turnTimeoutS: 0.22 } }, {}, () => {});
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE' || e.type === 'TURN_ERROR')) {
    await new Promise((r) => setTimeout(r, 30));
  }
  const done = events.find((e) => e.type === 'TURN_DONE');
  const err = events.find((e) => e.type === 'TURN_ERROR');
  assert.equal(err, undefined, 'active thinking progress must NOT time out: ' + JSON.stringify(err));
  assert.ok(done && done.finalText.includes('长任务全部门禁通过'), 'long active task must finish cleanly');
}

async function testProbeMcpChipAndStrictMissingAbortsBeforeSend(source) {
  let listener = null;
  let mentionHasLocal = true;
  let sendClicked = false;
  const events = [];

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => { sendClicked = true; };

  const localOpt = makeElement('button');
  localOpt.attrs['role'] = 'option';
  localOpt.textContent = 'Local Shell Mcp';
  localOpt.innerText = 'Local Shell Mcp';

  const otherOpt = makeElement('button');
  otherOpt.attrs['role'] = 'option';
  otherOpt.textContent = 'Google Workspace';
  otherOpt.innerText = 'Google Workspace';

  let popoverOpen = false;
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
      dispatchEvent(ev) {
        if (ev && ev.key === 'Escape') popoverOpen = false;
        return true;
      },
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') {
          editor.innerText += val;
          editor.textContent += val;
          if (String(val || '').includes('@')) popoverOpen = true;
          return true;
        }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('发送')) return [sendBtn];
        if (sel.includes('.cdk-overlay-container [role="option"]')) {
          if (!popoverOpen) return [];
          return mentionHasLocal ? [localOpt, otherOpt] : [otherOpt];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/probe1234', pathname: '/app/probe1234' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t, opts) { this.type = t; Object.assign(this, opts || {}); },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout, clearTimeout, Date, Promise,
  };
  vm.runInNewContext(source, context);

  // 1) Probe finds Local Shell Mcp and leaves editor spotless
  const pOk = await context.__GWB_DOM__.probeMcpChipAvailability({ appName: 'Local Shell Mcp', chipQuery: 'Local', waitMs: 400 });
  assert.equal(pOk.ok, true);
  assert.equal(pOk.available, true);
  assert.equal(editor.innerText, '', 'probe must clear editor afterwards');

  // 2) When Local Shell Mcp is missing from @ menu, probe reports available=false
  mentionHasLocal = false;
  const pMiss = await context.__GWB_DOM__.probeMcpChipAvailability({ appName: 'Local Shell Mcp', chipQuery: 'Local', waitMs: 400 });
  assert.equal(pMiss.ok, true);
  assert.equal(pMiss.available, false);
  assert.ok(pMiss.visibleOptions.includes('Google Workspace'));
  assert.equal(editor.innerText, '');

  // 3) Real turn with strict_chip=true aborts BEFORE clicking Send and emits mcp_web_missing
  listener({
    type: 'BRIDGE_SEND_PROMPT',
    payload: {
      turnId: 'turn_strict_miss',
      text: '帮我查目录',
      prefixConfig: { apply: true, app_name: 'Local Shell Mcp', chip_query: 'Local', trigger_chip: true, strict_chip: true, chip_wait_ms: 260 },
    },
  }, {}, () => {});
  const deadline = Date.now() + 2000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_ERROR')) {
    await new Promise((r) => setTimeout(r, 30));
  }
  assert.equal(sendClicked, false, 'strict missing chip MUST abort before clicking Send');
  const errEv = events.find((e) => e.type === 'TURN_ERROR');
  assert.ok(errEv && errEv.code === 'mcp_web_missing', 'must emit TURN_ERROR code=mcp_web_missing');
  assert.equal(editor.innerText, '', 'aborted turn must leave editor clean');
}

function testNestedFenceCodeBlockAndDeltaLineTailFallback(source) {
  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    document: {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout() {},
  };
  vm.runInNewContext(source, context);
  const { extractResponseMarkdown, computeMarkdownDelta } = context.__GWB_DOM__;

  // 1) Whitespace-only code block emits empty markdown
  const respEmpty = makeElement('model-response');
  const msgEmpty = makeElement('message-content');
  msgEmpty.parentElement = respEmpty;
  const emptyBlock = makeElement('code-block');
  const emptyCode = makeElement('code');
  emptyCode.textContent = '   \n\n  ';
  emptyBlock.querySelector = (sel) => (sel.includes('code') && !sel.includes('decoration') ? emptyCode : null);
  msgEmpty.childNodes = [emptyBlock];
  respEmpty.querySelectorAll = (sel) => (sel.includes('message-content') ? [msgEmpty] : []);
  assert.equal(extractResponseMarkdown(respEmpty), '', 'whitespace-only code-block must return empty markdown');

  // 2) Code block containing triple backticks upgrades outer fence to 4 backticks
  const respNested = makeElement('model-response');
  const msgNested = makeElement('message-content');
  msgNested.parentElement = respNested;
  const nestedBlock = makeElement('code-block');
  const langSpan = makeElement('span');
  langSpan.textContent = 'markdown';
  const nestedCode = makeElement('code');
  nestedCode.textContent = 'Intro\n```python\nprint(1)\n```\nOutro';
  nestedBlock.querySelector = (sel) => {
    if (sel.includes('code-block-decoration')) return langSpan;
    if (sel.includes('code')) return nestedCode;
    return null;
  };
  msgNested.childNodes = [nestedBlock];
  respNested.querySelectorAll = (sel) => (sel.includes('message-content') ? [msgNested] : []);
  const md4 = extractResponseMarkdown(respNested);
  assert.equal(md4, '````markdown\nIntro\n```python\nprint(1)\n```\nOutro\n````', 'nested ``` must upgrade fence to 4 backticks');

  // 3) Code block containing 4 backticks upgrades outer fence to 5 backticks
  nestedCode.textContent = '````\ninner\n````';
  const md5 = extractResponseMarkdown(respNested);
  assert.ok(md5.startsWith('`````markdown\n') && md5.endsWith('\n`````'), 'nested ```` must upgrade fence to 5 backticks');

  // 4) computeMarkdownDelta falls back to last-line tail when earlier line shifts
  const prev = 'old header line\nstableLine';
  const next = 'REWRITTEN HEADER LINE\nstableLine + newly appended suffix';
  assert.equal(
    computeMarkdownDelta(prev, next),
    ' + newly appended suffix',
    'delta must anchor on last-line tail when 16-char tail spans a rewritten newline boundary'
  );
}

async function testHistoricalToolCardsExcludedFromCurrentTurnCount(source) {
  const events = [];
  let listener = null;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送消息';

  const oldResp = makeElement('model-response');
  const oldCards = [1, 2, 3, 4].map(() => {
    const c = makeElement('tool-call-card');
    c.closest = (sel) => (sel.includes('model-response') ? oldResp : null);
    return c;
  });
  oldResp.contains = (el) => oldCards.includes(el);

  const newResp = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = newResp;
  msgContent.childNodes = [{ nodeType: 3, nodeValue: 'Local Shell Mcp 这一轮仍然没有接入到会话里。' }];
  const thumbBtn = makeElement('button');
  thumbBtn.attrs['aria-label'] = '很棒的回答';
  newResp.querySelectorAll = (sel) => {
    if (sel.includes('message-content')) return [msgContent];
    if (sel.includes('很棒的回答')) return [thumbBtn];
    return [];
  };
  newResp.contains = (el) => el === msgContent;

  let responses = [oldResp];
  sendBtn.click = () => {
    responses = [oldResp, newResp];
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
        if (sel.includes('tool-call-card')) return oldCards;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/resumed1234', pathname: '/app/resumed1234' },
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
  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_hist_cards_1', text: '继续任务', settleMs: 50 } }, {}, () => {});

  const deadline = Date.now() + 2500;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE')) {
    await new Promise((r) => setTimeout(r, 30));
  }
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, 'TURN_DONE must be emitted');
  assert.equal(done.toolCards, 0, 'historical tool-call-cards from earlier turns MUST NOT be counted in current turn');
}

function testHiddenWindowChatModeAndThoughtExtraction(source) {
  const zeroRect = () => ({ width: 0, height: 0, left: 0, top: 0, right: 0, bottom: 0 });
  const chatBtn = makeElement('button');
  chatBtn.textContent = 'Chat';
  chatBtn.getBoundingClientRect = zeroRect;
  const taskWrap = makeElement('mat-button-toggle');
  taskWrap.className = 'mat-button-toggle-checked';
  const taskBtn = makeElement('button');
  taskBtn.textContent = 'Task';
  taskBtn.parentElement = taskWrap;
  taskBtn.closest = (sel) => (sel.includes('mat-button-toggle') ? taskWrap : (sel.includes('button') ? taskBtn : null));
  taskBtn.getBoundingClientRect = zeroRect;
  chatBtn.closest = (sel) => (sel.includes('button') ? chatBtn : null);

  const resp = makeElement('model-response');
  const srOnly = makeElement('div');
  srOnly.textContent = 'Gemini 说';
  srOnly.parentElement = resp;
  srOnly.getBoundingClientRect = zeroRect;
  const stepLine = makeElement('div');
  stepLine.textContent = '在主入口引入背包管理器与新DOM引用';
  stepLine.parentElement = resp;
  stepLine.getBoundingClientRect = zeroRect;
  resp.querySelectorAll = (sel) => (sel.includes('div') ? [srOnly, stepLine] : []);
  resp.querySelector = () => null;

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1', backgroundColor: 'rgba(0, 0, 0, 0)' }) },
    document: {
      documentElement: {},
      querySelectorAll(sel) {
        if (sel.includes('mat-button-toggle')) return [chatBtn, taskBtn];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3, DOCUMENT_POSITION_FOLLOWING: 4 },
    setTimeout() {},
  };
  vm.runInNewContext(source, context);
  const { findChatModeButtons, getActiveChatMode, extractThinkingText } = context.__GWB_DOM__;

  const btns = findChatModeButtons();
  assert.ok(btns.chat && btns.task, 'hidden window (0x0 rect) must still find Chat and Task mode buttons via isCssVisible');
  assert.equal(getActiveChatMode(), 'Task', 'active Task button must be detected via parent mat-button-toggle-checked');

  taskWrap.className = '';
  assert.equal(getActiveChatMode(), '', 'indeterminate mode buttons must return empty string instead of guessing Chat');

  const thought = extractThinkingText(resp);
  assert.ok(thought.includes('在主入口引入背包管理器与新DOM引用'), 'hidden window must extract CSS-visible thought step lines');
  assert.ok(!thought.includes('Gemini 说'), 'Chinese screen-reader heading Gemini 说 must be filtered out');
}

async function testOpenNewChatRequiresLandingAppPath(source) {
  let fakeNow = 1000;
  const FakeDate = { now: () => fakeNow };
  const editor = makeElement('div');
  editor.attrs['contenteditable'] = 'true';
  const newChatBtn = makeElement('a');

  const loc = { href: 'https://gemini.google.com/app/oldconv123', pathname: '/app/oldconv123' };
  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }) },
    document: {
      documentElement: {},
      querySelectorAll(sel) { return sel.includes('contenteditable') ? [editor] : []; },
      querySelector(sel) { return sel.includes('new-chat-button') ? newChatBtn : null; },
    },
    location: loc,
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    setTimeout: (fn, ms) => { fakeNow += Math.max(200, Number(ms) || 200); fn(); return 0; },
    Date: FakeDate,
    Promise,
  };
  vm.runInNewContext(source, context);
  const stuckRes = await context.__GWB_DOM__.openNewChat();
  assert.equal(stuckRes.ok, false, 'openNewChat MUST fail when location stays on /app/<old_id> even if userTurns === 0');

  fakeNow = 1000;
  newChatBtn.click = () => { loc.pathname = '/app'; loc.href = 'https://gemini.google.com/app'; };
  const okRes = await context.__GWB_DOM__.openNewChat();
  assert.equal(okRes.ok, true, 'openNewChat must succeed once location navigates to /app');
}

module.exports = {
  testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode,
  testTaskModeSendButtonInvariantAndSingleFileInput,
  testActiveThinkingProgressExtendsTurnTimeout,
  testProbeMcpChipAndStrictMissingAbortsBeforeSend,
  testNestedFenceCodeBlockAndDeltaLineTailFallback,
  testHistoricalToolCardsExcludedFromCurrentTurnCount,
  testHiddenWindowChatModeAndThoughtExtraction,
  testOpenNewChatRequiresLandingAppPath,
};

if (require.main === module) {
  const { loadBridgeDomSource } = require('./test_dom_helpers.cjs');
  const source = loadBridgeDomSource();
  (async () => {
    await testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode(source);
    await testTaskModeSendButtonInvariantAndSingleFileInput(source);
    await testActiveThinkingProgressExtendsTurnTimeout(source);
    await testProbeMcpChipAndStrictMissingAbortsBeforeSend(source);
    testNestedFenceCodeBlockAndDeltaLineTailFallback(source);
    await testHistoricalToolCardsExcludedFromCurrentTurnCount(source);
    testHiddenWindowChatModeAndThoughtExtraction(source);
    await testOpenNewChatRequiresLandingAppPath(source);
  })().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
