// Exercise the actual modular extension DOM engine:
//   1. Zero-size occluded & CSS-hidden answer extraction
//   2. Early BRIDGE_STOP_TURN cancellation before Send / stream cleanup (Issue #6)
//   3. Late non-prefix Markdown reflow before TURN_DONE (Issue #6)
//   4. Conversation lifecycle DOM helpers (via test_dom_helpers.cjs)
//   5. Task-mode switch & rollback fail-fast
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {
  loadBridgeDomSource,
  makeElement,
  waitForEvent,
  testConversationLifecycleDom,
  testStopDeniesPendingApprovalThenClicksStop,
  testHiddenWindowStopPreventsPrematureTurnDone,
  testApprovalWaitPausesDomTimeout,
} = require('./test_dom_helpers.cjs');
const {
  testMcpChipColdLoadRetryAndHiddenWindow,
  testEstimateDomContextDeduplicatesNestedUserQueries,
  testAsyncAtomicPasteDoesNotDoubleInsert,
  testHiddenWindowMultiImageAttachDetection,
  testSandboxCodeWithoutActionBarWaitsAndLightboxAutoCloses,
  testAutoExpandThoughtsNeverClicksMenuOrImageButtons,
  testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode,
  testTaskModeSendButtonInvariantAndSingleFileInput,
} = require('./test_dom_mcp_chip.cjs');

const source = loadBridgeDomSource();

// 1) Zero-size answer & hidden/thought filtering
(function testZeroSizeAnswer() {
  const context = {
    chrome: { runtime: { onMessage: { addListener() {} } } },
    window: { getComputedStyle: (el) => el.style },
    document: {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout() {},
  };
  vm.runInNewContext(source, context);

  const answer = 'Hello from an occluded Chromium window.';
  const container = makeElement('model-response');
  const root = makeElement('message-content');
  root.getBoundingClientRect = () => ({ width: 0, height: 0 });
  root.parentElement = container;
  root.childNodes = [{ nodeType: 3, nodeValue: answer }];
  container.querySelectorAll = (sel) => (sel.includes('message-content') ? [root] : []);
  const extract = context.GeminiBridgeDOM.extractResponseMarkdown;

  assert.equal(extract(container), answer, 'zero geometry must not hide a CSS-visible answer');
  root.style.display = 'none';
  assert.equal(extract(container), '', 'CSS-hidden answer must be ignored');
  root.style.display = 'block';
  container.style.visibility = 'hidden';
  assert.equal(extract(container), '', 'answer hidden by an ancestor must be ignored');
  container.style.visibility = 'visible';
  root.closest = () => ({ tagName: 'MODEL-THOUGHTS' });
  assert.equal(extract(container), '', 'thinking content must be ignored');

  const reactResp = makeElement('section');
  reactResp.setAttribute('data-test-id', 'model-response');
  const reactTurn = makeElement('div');
  reactTurn.setAttribute('data-model-response-turn-id', 'r_123');
  reactTurn.parentElement = reactResp;
  const reactP = makeElement('p');
  reactP.parentElement = reactTurn;
  reactP.childNodes = [{ nodeType: 3, nodeValue: 'Neon answer 42' }];
  const toolbar = makeElement('div');
  toolbar.setAttribute('role', 'toolbar');
  toolbar.setAttribute('data-testid', 'chat-response-action-bar');
  toolbar.parentElement = reactTurn;
  toolbar.childNodes = [{ nodeType: 3, nodeValue: 'thumb_up copy' }];
  reactTurn.childNodes = [reactP, toolbar];
  reactResp.querySelectorAll = (sel) => (sel.includes('data-model-response-turn-id') ? [reactTurn] : []);
  assert.equal(extract(reactResp), 'Neon answer 42', 'React/Neon response should extract cleanly without toolbar');
})();

// 2) Early BRIDGE_STOP_TURN before Send click / Promise cleanup (Issue #6)
async function testEarlyCancelBeforeSend() {
  const events = [];
  let listener = null;
  let sendClicked = false;
  let observerStarted = false;
  let observerDisconnected = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  editor.innerText = '';
  editor.textContent = '';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = 'Send message';
  sendBtn.click = () => { sendClicked = true; };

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
        if (sel.includes('Send')) return [sendBtn];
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
    MutationObserver: function MutationObserver() {
      this.observe = () => { observerStarted = true; };
      this.disconnect = () => { observerDisconnected = true; };
    },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);
  assert.ok(listener, 'onMessage listener should be registered');

  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_cancel_1', text: 'PROMPT_A' } }, {}, () => {});
  await new Promise((r) => setTimeout(r, 15));
  listener({ type: 'BRIDGE_STOP_TURN' }, {}, () => {});
  await new Promise((r) => setTimeout(r, 150));

  assert.equal(sendClicked, false, 'cancelled turn must NEVER click Send');
  assert.equal(editor.innerText, '', 'cancelled prompt must be cleared from composer');
  assert.equal(observerStarted, false, 'cancelled turn must not leak a MutationObserver');
  assert.equal(observerDisconnected, false);
  const termEvents = events.filter((e) => e.type === 'TURN_ERROR' || e.type === 'TURN_DONE');
  assert.equal(termEvents.length, 1, 'exactly one terminal event must be emitted');
  assert.equal(termEvents[0].type, 'TURN_ERROR');
  assert.equal(termEvents[0].code, 'interrupted');
}

// 3) Late non-prefix reflow between finish() and TURN_DONE (Issue #6)
async function testLateReflowBeforeTurnDone() {
  const events = [];
  let listener = null;
  let stage = 'initial';

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = 'Send message';

  const respContainer = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = respContainer;
  msgContent.childNodes = [{ nodeType: 3, nodeValue: 'abc' }];
  respContainer.querySelectorAll = (sel) => {
    if (sel.includes('message-content')) return [msgContent];
    if (sel === 'img') {
      if (stage === 'sent') {
        stage = 'reflowed';
        const strong = makeElement('strong');
        strong.childNodes = [{ nodeType: 3, nodeValue: 'e' }];
        msgContent.childNodes = [{ nodeType: 3, nodeValue: 'abd' }, strong];
      }
      return [];
    }
    return [];
  };

  let responses = [];
  sendBtn.click = () => { stage = 'sent'; responses = [respContainer]; };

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
        if (sel.includes('Send')) return [sendBtn];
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
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);

  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_reflow_1', text: 'hi', settleMs: 60 } }, {}, () => {});
  const deadline = Date.now() + 4000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE')) {
    await new Promise((r) => setTimeout(r, 30));
  }

  const deltas = events.filter((e) => e.type === 'STREAM_DELTA').map((e) => e.delta);
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, 'TURN_DONE must be emitted');
  assert.equal(done.finalText, 'abd**e**');
  assert.ok(deltas.length >= 2, 'late non-prefix reflow must emit an extra STREAM_DELTA');
  assert.ok(deltas.join('').includes('d**e**'), 'reflow tail must be streamed: ' + JSON.stringify(deltas));
}

function createTurnHarness({ switchDelayMs = 0, pageErrorText = '', slowReplyMs = 0, slowReplyText = '' } = {}) {
  const events = [];
  let listener = null;
  let switchedToTask = false;
  let modeActive = 'chat';
  let stopVisible = false;
  const responses = [];

  const chatEditor = makeElement('div');
  chatEditor.className = 'ql-editor';
  chatEditor.attrs['contenteditable'] = 'true';

  const taskEditor = makeElement('div');
  taskEditor.className = 'ql-editor';
  taskEditor.attrs['contenteditable'] = 'true';

  const chatBtn = makeElement('button');
  chatBtn.textContent = 'Chat';
  chatBtn.attrs['aria-pressed'] = 'true';
  chatBtn.getBoundingClientRect = () => ({ left: 100, top: 200, width: 60, height: 36 });

  const taskBtn = makeElement('button');
  taskBtn.textContent = 'Task';
  taskBtn.attrs['aria-pressed'] = 'false';
  taskBtn.getBoundingClientRect = () => ({ left: 170, top: 200, width: 60, height: 36 });
  taskBtn.click = () => {
    const completeSwitch = () => {
      switchedToTask = true;
      modeActive = 'task';
      chatBtn.attrs['aria-pressed'] = 'false';
      taskBtn.attrs['aria-pressed'] = 'true';
      chatEditor.isConnected = false;
    };
    if (switchDelayMs > 0) setTimeout(completeSwitch, switchDelayMs);
    else completeSwitch();
  };

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => {
    stopVisible = true;
    setTimeout(() => { stopVisible = false; }, 300);
    if (slowReplyMs > 0) {
      setTimeout(() => {
        const resp = makeElement('model-response');
        const md = makeElement('div');
        md.className = 'markdown';
        const reply = slowReplyText || 'delayed ok';
        md.textContent = reply;
        md.innerText = reply;
        md.childNodes = [{ nodeType: 3, nodeValue: reply, textContent: reply }];
        resp.children = [md];
        resp.childNodes = [md];
        resp.textContent = reply;
        resp.innerText = reply;
        resp.querySelector = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? md : null);
        resp.querySelectorAll = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? [md] : []);
        responses.push(resp);
      }, slowReplyMs);
    }
  };

  const stopBtn = makeElement('button');
  stopBtn.attrs['aria-label'] = '停止生成';

  const snackbar = makeElement('div');
  snackbar.className = 'mat-mdc-snack-bar-label';

  let activeEditor = chatEditor;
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
        if (cmd === 'delete') { activeEditor.innerText = ''; activeEditor.textContent = ''; }
        else if (cmd === 'insertText') { activeEditor.innerText += String(val || ''); activeEditor.textContent += String(val || ''); }
        return true;
      },
      querySelectorAll(sel) {
        if (sel.includes('contenteditable="true"')) {
          activeEditor = switchedToTask ? taskEditor : chatEditor;
          return [activeEditor];
        }
        if (sel.includes('mat-button-toggle')) return [chatBtn, taskBtn];
        if (sel.includes('aria-label*="发送"') || sel.includes('button.send-button')) return stopVisible ? [stopBtn] : [sendBtn];
        if (sel.includes('aria-label*="Stop"') || sel.includes('aria-label*="停止"')) return stopVisible ? [stopBtn] : [];
        if (sel.includes('model-response') && !sel.includes('mat-mdc-snack-bar')) return responses;
        if (sel.includes('mat-mdc-snack-bar-label') && pageErrorText) {
          snackbar.textContent = pageErrorText;
          snackbar.innerText = pageErrorText;
          return [snackbar];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    MutationObserver: class { observe() {} disconnect() {} },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout, clearTimeout, setInterval, clearInterval, Date, Promise,
  };
  vm.runInNewContext(source, context);
  return { events, listener, chatEditor, taskEditor, getSwitched: () => switchedToTask, getMode: () => modeActive };
}

// 5) Task-mode switch re-binds editor & rolled-back submission fails fast
async function testModeSwitchAndRollbackFailFast() {
  const hA = createTurnHarness({ switchDelayMs: 350 });
  hA.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: { turnId: 'turn_rollback_1', text: 'hello task mode', preferredMode: 'task', settleMs: 100, turnTimeoutS: 60, rollbackFailFastMs: 250 },
    },
    {},
    () => {},
  );
  const errEv = await waitForEvent(hA.events, (e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_rollback_1', 2500);
  assert.equal(hA.getSwitched(), true, 'should click Task mode button and wait for async swap');
  assert.equal(hA.taskEditor.innerText, 'hello task mode', 'prompt must be written into re-bound Task editor');
  assert.equal(hA.chatEditor.innerText, '', 'stale Chat editor must not receive prompt text');
  assert.ok(errEv, 'rolled-back submission must emit TURN_ERROR instead of hanging');
  assert.equal(errEv.code, 'send_failed');

  const hB = createTurnHarness({ pageErrorText: '出了点问题。请刷新并重试。' });
  hB.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: { turnId: 'turn_zh_err_2', text: 'hello zh error', preferredMode: 'keep', settleMs: 100, turnTimeoutS: 60, rollbackFailFastMs: 250 },
    },
    {},
    () => {},
  );
  const zhErr = await waitForEvent(hB.events, (e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_zh_err_2', 2500);
  assert.ok(zhErr, 'Chinese error banner must emit TURN_ERROR');
  assert.equal(zhErr.code, 'upstream_error');
  assert.ok(zhErr.error.includes('出了点问题'));

  const hC = createTurnHarness({ slowReplyMs: 450, slowReplyText: 'slow answer ok' });
  hC.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: { turnId: 'turn_slow_ok_3', text: 'hello slow', preferredMode: 'keep', settleMs: 100, turnTimeoutS: 60, rollbackFailFastMs: 0 },
    },
    {},
    () => {},
  );
  const doneEv = await waitForEvent(hC.events, (e) => e.type === 'TURN_DONE' && e.turnId === 'turn_slow_ok_3', 5000);
  assert.ok(doneEv, 'disabled rollbackFailFastMs must allow slow response to complete');
  assert.equal(doneEv.finalText, 'slow answer ok');
}

(async () => {
  await testEarlyCancelBeforeSend();
  await testLateReflowBeforeTurnDone();
  await testConversationLifecycleDom(source);
  await testModeSwitchAndRollbackFailFast();
  await testStopDeniesPendingApprovalThenClicksStop(source);
  await testHiddenWindowStopPreventsPrematureTurnDone(source);
  await testApprovalWaitPausesDomTimeout(source);
  await testMcpChipColdLoadRetryAndHiddenWindow(source);
  testEstimateDomContextDeduplicatesNestedUserQueries(source);
  await testAsyncAtomicPasteDoesNotDoubleInsert(source);
  await testHiddenWindowMultiImageAttachDetection(source);
  await testSandboxCodeWithoutActionBarWaitsAndLightboxAutoCloses(source);
  testAutoExpandThoughtsNeverClicksMenuOrImageButtons(source);
  await testSandboxEmptyCodeBlockDoesNotCloseOrSpillCode(source);
  await testTaskModeSendButtonInvariantAndSingleFileInput(source);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
