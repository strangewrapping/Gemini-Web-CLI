// Regression test: persistent usage monitor tab reuse & isolation from main chat tab.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const USAGE_SRC = fs.readFileSync(path.join(ROOT, 'extension/src/background/bridge-ws-usage.js'), 'utf8');
const WS_SRC = fs.readFileSync(path.join(ROOT, 'extension/src/background/bridge-ws.js'), 'utf8');

function makeHarness(initialTabs, initialSession, initialLocal) {
  const tabs = initialTabs.map((t) => Object.assign({}, t));
  const sessionStore = Object.assign({}, initialSession || {});
  const localStore = Object.assign({ gemini_bridge_settings: { token: 'test_tok' } }, initialLocal || {});
  const createdTabs = [];
  const removedIds = [];
  const execCalls = [];
  const removedListeners = [];
  let nextId = 100;

  const chrome = {
    runtime: {
      lastError: null,
      getManifest: () => ({ version: '1.3.15' }),
      onMessage: { addListener() {} },
      onStartup: { addListener() {} },
      onInstalled: { addListener() {} },
    },
    alarms: { create() {}, onAlarm: { addListener() {} } },
    storage: {
      local: {
        get: async (keys) => {
          const out = {};
          for (const k of keys) if (k in localStore) out[k] = localStore[k];
          return out;
        },
        set: async (obj) => { Object.assign(localStore, obj); },
        remove: async (keys) => { for (const k of keys) delete localStore[k]; },
      },
      session: {
        get: async (keys) => {
          const out = {};
          for (const k of keys) if (k in sessionStore) out[k] = sessionStore[k];
          return out;
        },
        set: async (obj) => { Object.assign(sessionStore, obj); },
        remove: async (keys) => { for (const k of keys) delete sessionStore[k]; },
      },
    },
    tabs: {
      query: async () => tabs.slice(),
      get: async (id) => {
        const found = tabs.find((t) => t.id === id);
        if (!found) throw new Error('Tab not found');
        return Object.assign({}, found);
      },
      create: async (opts) => {
        const t = { id: nextId++, url: opts.url, active: !!opts.active, pinned: !!opts.pinned, status: 'complete' };
        tabs.push(t);
        createdTabs.push(t);
        return Object.assign({}, t);
      },
      reload: async () => {},
      update: async (id, patch) => {
        const found = tabs.find((t) => t.id === id);
        if (found) {
          if (patch.url) found.url = patch.url;
          if (typeof patch.pinned === 'boolean') found.pinned = patch.pinned;
        }
        return found ? Object.assign({}, found) : null;
      },
      remove: async (id) => {
        removedIds.push(id);
        const idx = tabs.findIndex((t) => t.id === id);
        if (idx >= 0) tabs.splice(idx, 1);
        for (const fn of removedListeners) fn(id);
      },
      sendMessage: (_id, _msg, cb) => cb({ ok: true, found: false }),
      onUpdated: { addListener() {}, removeListener() {} },
      onRemoved: { addListener(fn) { removedListeners.push(fn); } },
    },
    scripting: {
      executeScript: async (spec) => {
        execCalls.push({ tabId: spec.target.tabId, args: Array.from(spec.args || []) });
        return [{ result: { currentPct: 24, currentReset: 'Resets in 2h', weeklyPct: 12, weeklyReset: '', rawSnippet: '24%' } }];
      },
    },
  };

  function FakeWebSocket() { this.readyState = 1; }
  FakeWebSocket.OPEN = 1;
  FakeWebSocket.CONNECTING = 0;
  FakeWebSocket.prototype.send = function () {};

  const ctx = {
    chrome,
    console,
    setTimeout: (fn) => {
      const t = setTimeout(fn, 0);
      if (t && typeof t.unref === 'function') t.unref();
      return t;
    },
    clearTimeout: (t) => clearTimeout(t),
    setInterval: () => 0,
    clearInterval() {},
    Date,
    Promise,
    WebSocket: FakeWebSocket,
  };
  ctx.globalThis = ctx;
  ctx.self = ctx;
  vm.runInNewContext(USAGE_SRC, ctx);
  ctx.__GWB_WS__.handleBridgeCommand = () => {};
  vm.runInNewContext(WS_SRC, ctx);
  ctx.__GWB_WS__.waitForTabComplete = async () => true;
  return { ctx, tabs, sessionStore, createdTabs, removedIds, execCalls };
}

async function main() {
  // 1) Creates one persistent monitor tab, leaves it open, reuses on 2nd scrape, and hides it from findGeminiTab.
  const h1 = makeHarness([{ id: 10, url: 'https://gemini.google.com/app/conv123456', active: true }]);
  const u1 = await h1.ctx.__GWB_WS__.scrapeOfficialUsage();
  assert.equal(u1.currentPct, 24);
  assert.equal(h1.createdTabs.length, 1);
  assert.equal(h1.createdTabs[0].active, false);
  assert.equal(h1.createdTabs[0].pinned, true, 'monitor tab must be pinned');
  assert.match(h1.createdTabs[0].url, /#gwb_usage_monitor$/);
  assert.equal(h1.removedIds.length, 0, 'monitor tab must remain open after scrape');
  assert.deepEqual(h1.execCalls[0].args, [false]);

  const u2 = await h1.ctx.__GWB_WS__.scrapeOfficialUsage();
  assert.equal(u2.currentPct, 24);
  assert.equal(h1.createdTabs.length, 1, 'second scrape must reuse existing monitor tab');
  assert.equal(h1.removedIds.length, 0);
  assert.deepEqual(h1.execCalls[1].args, [true], 'second scrape must pass isReuse=true');

  const mainTab = await h1.ctx.__GWB_WS__.findGeminiTab(false);
  assert.equal(mainTab.id, 10, 'findGeminiTab must ignore usage monitor tab');

  // 2) After SW restart (new context with existing sessionStore + open tab), adopts existing monitor tab.
  const h2 = makeHarness(h1.tabs, h1.sessionStore);
  const u3 = await h2.ctx.__GWB_WS__.scrapeOfficialUsage();
  assert.equal(u3.currentPct, 24);
  assert.equal(h2.createdTabs.length, 0, 'must adopt existing monitor tab after SW restart');
  assert.deepEqual(h2.execCalls[0].args, [true]);

  // 3) If Angular strips #gwb_usage_monitor and session storage is wiped, pinned tab is STILL adopted.
  const strippedTabs = [
    { id: 10, url: 'https://gemini.google.com/app/conv123456', active: true, pinned: false },
    { id: 100, url: 'https://gemini.google.com/app', active: false, pinned: true },
  ];
  const h3 = makeHarness(strippedTabs, {}, {});
  const u3b = await h3.ctx.__GWB_WS__.scrapeOfficialUsage();
  assert.equal(u3b.currentPct, 24);
  assert.equal(h3.createdTabs.length, 0, 'must adopt pinned /app tab even after Angular strips URL hash');
  assert.equal(h3.removedIds.length, 0);
  const mainTab3 = await h3.ctx.__GWB_WS__.findGeminiTab(false);
  assert.equal(mainTab3.id, 10, 'findGeminiTab must skip pinned usage monitor tab');

  // 4) If user closes monitor tab, onRemoved clears cached ID and next scrape creates a single replacement.
  await h2.ctx.chrome.tabs.remove(100);
  const u4 = await h2.ctx.__GWB_WS__.scrapeOfficialUsage();
  assert.equal(u4.currentPct, 24);
  assert.equal(h2.createdTabs.length, 1, 'must recreate one monitor tab if user closed it');

  console.log('test_usage_monitor_tab.cjs OK');
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
