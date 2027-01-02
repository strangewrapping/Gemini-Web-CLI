// Regression tests for smart Submit-Ack state machine in dom-turn.js.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { loadBridgeDomSource, makeElement } = require('./test_dom_helpers.cjs');

async function testVirtualScrollCappedAt10NeverDoubleClicksAndAcceptsFreshNode(source) {
  let listener = null;
  const events = [];
  let clickCount = 0;
  let submitAt = 0;
  let fakeNow = 1000;

  // Simulate Gemini's 10-turn virtual scroll window: 10 existing user-query + 10 existing model-response nodes.
  const userQueries = Array.from({ length: 10 }, () => makeElement('user-query'));
  const responses = Array.from({ length: 10 }, () => makeElement('model-response'));

  const editor = makeElement('div');
  editor.attrs['contenteditable'] = 'true';
  editor.className = 'ql-editor';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => {
    clickCount += 1;
    submitAt = fakeNow;
  };

  let pushedFresh = false;
  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT' && msg.event) events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }),
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      documentElement: {},
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(_cmd, _ui, val) {
        if (typeof val === 'string') { editor.innerText += val; editor.textContent += val; }
        return true;
      },
      querySelectorAll(sel) {
        // After 5.5s (past old 4s double-click trap!), Gemini evicts oldest turn and appends fresh turn -> length STAYS 10!
        if (submitAt && !pushedFresh && (fakeNow - submitAt) >= 5500) {
          pushedFresh = true;
          editor.innerText = '\u200b';
          editor.textContent = '\u200b';
          userQueries.shift();
          userQueries.push(makeElement('user-query'));
          responses.shift();
          const r = makeElement('model-response');
          const m = makeElement('message-content');
          m.innerText = 'OK in 10-turn virtual scroll window';
          m.textContent = 'OK in 10-turn virtual scroll window';
          m.childNodes = [{ nodeType: 3, nodeValue: 'OK in 10-turn virtual scroll window' }];
          m.parentElement = r;
          r.childNodes = [m];
          r.querySelectorAll = (s) => (s.includes('message-content') ? [m] : []);
          responses.push(r);
        }
        if (sel.includes('ql-editor') || sel.includes('contenteditable')) return [editor];
        if (sel.includes('发送')) return [sendBtn];
        if (sel.includes('user-query')) return userQueries;
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/2a330996e978cb41', pathname: '/app/2a330996e978cb41' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout: (fn, ms) => { fakeNow += Math.max(10, Number(ms) || 10); fn(); return 0; },
    clearTimeout() {},
    setInterval: (fn, ms) => {
      if (Number(ms) >= 5000) return { stopped: true };
      const id = { stopped: false };
      Promise.resolve().then(async () => {
        for (let i = 0; i < 40 && !id.stopped; i++) {
          fakeNow += Math.max(50, Number(ms) || 200);
          fn();
          await Promise.resolve();
        }
      });
      return id;
    },
    clearInterval(id) { if (id) id.stopped = true; },
    Date: { now: () => fakeNow },
    Promise,
  };

  vm.runInNewContext(source, context);
  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_vscroll_1', text: '干脆用生图功能生一个涂鸦概念图', settleMs: 100 } }, {}, () => {});

  for (let i = 0; i < 60 && !events.some((e) => e.type === 'TURN_DONE' || e.type === 'TURN_ERROR'); i++) {
    await new Promise((r) => setTimeout(r, 15));
  }
  assert.equal(clickCount, 1, 'slow background submit MUST NEVER double-click send button and send duplicate prompts');
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, '10-turn virtual-scroll fresh node must be accepted and finish with TURN_DONE');
  assert.ok(done.finalText.includes('OK in 10-turn virtual scroll window'));
}

async function testInFlightHeavySubmitExtendsPastBaseAckTimeout(source) {
  let listener = null;
  const events = [];
  let clickCount = 0;
  let fakeNow = 1000;
  let submitAt = 0;
  const responses = [];
  const loc = { href: 'https://gemini.google.com/app', pathname: '/app' };

  const editor = makeElement('div');
  editor.attrs['contenteditable'] = 'true';
  editor.className = 'ql-editor';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => {
    clickCount += 1;
    submitAt = fakeNow;
    // Gemini disables send button while heavy handoff+MCP submit is in-flight for 40s
    sendBtn.disabled = true;
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT' && msg.event) events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }),
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      documentElement: {},
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(_cmd, _ui, val) {
        if (typeof val === 'string') { editor.innerText += val; editor.textContent += val; }
        return true;
      },
      querySelectorAll(sel) {
        if (submitAt && (fakeNow - submitAt) >= 40000 && responses.length === 0) {
          loc.href = 'https://gemini.google.com/app/newconv777';
          loc.pathname = '/app/newconv777';
          const r = makeElement('model-response');
          const m = makeElement('message-content');
          m.innerText = 'Heavy submit succeeded';
          m.textContent = 'Heavy submit succeeded';
          m.childNodes = [{ nodeType: 3, nodeValue: 'Heavy submit succeeded' }];
          m.parentElement = r;
          r.childNodes = [m];
          r.querySelectorAll = (s) => (s.includes('message-content') ? [m] : []);
          responses.push(r);
        }
        if (sel.includes('ql-editor') || sel.includes('contenteditable')) return [editor];
        if (sel.includes('发送')) return [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: loc,
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    setTimeout: (fn, ms) => { fakeNow += Math.max(10, Number(ms) || 10); fn(); return 0; },
    clearTimeout() {},
    setInterval: (fn, ms) => {
      if (Number(ms) >= 5000) return { stopped: true };
      const id = { stopped: false };
      Promise.resolve().then(async () => {
        for (let i = 0; i < 40 && !id.stopped; i++) {
          fakeNow += Math.max(50, Number(ms) || 200);
          fn();
          await Promise.resolve();
        }
      });
      return id;
    },
    clearInterval(id) { if (id) id.stopped = true; },
    Date: { now: () => fakeNow },
    Promise,
  };

  vm.runInNewContext(source, context);
  listener({
    type: 'BRIDGE_SEND_PROMPT',
    payload: { turnId: 'turn_heavy_1', text: 'x'.repeat(4000), settleMs: 100 },
  }, {}, () => {});

  for (let i = 0; i < 60 && !events.some((e) => e.type === 'TURN_DONE' || e.type === 'TURN_ERROR'); i++) {
    await new Promise((r) => setTimeout(r, 15));
  }
  assert.equal(clickCount, 1, 'in-flight disabled send button MUST NOT be double-clicked');
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, 'in-flight heavy submit taking 40s must extend deadline and finish with TURN_DONE');
}

(async () => {
  const source = loadBridgeDomSource();
  await testVirtualScrollCappedAt10NeverDoubleClicksAndAcceptsFreshNode(source);
  await testInFlightHeavySubmitExtendsPastBaseAckTimeout(source);
  console.log('test_dom_submit_ack OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
