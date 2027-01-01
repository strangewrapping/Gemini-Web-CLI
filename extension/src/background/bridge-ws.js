/*
 * Gemini Web Local Bridge — MV3 Service Worker WebSocket Client & Tab Relay.
 * Loaded after bridge-ws-usage.js and bridge-ws-commands.js.
 */
(function (root) {
  'use strict';

  const W = root.__GWB_WS__ = root.__GWB_WS__ || {};

  const STORAGE_KEY = 'gemini_bridge_settings';
  const KEEPALIVE_ALARM = 'gwb-ws-keepalive';
  const HEARTBEAT_MS = 20000;
  const MIN_BACKOFF_MS = 1000;
  const MAX_BACKOFF_MS = 10000;
  const MANIFEST_VERSION = (
    typeof chrome !== 'undefined' &&
    chrome.runtime &&
    typeof chrome.runtime.getManifest === 'function' &&
    chrome.runtime.getManifest().version
  ) || '1.3.29';
  const EXT_VERSION = MANIFEST_VERSION + '-bridge';

  const CONTENT_SCRIPT_FILES = [
    'src/shared/config.js',
    'src/content/core.js',
    'src/content/engine.js',
    'src/content/boot.js',
    'src/content/bridge/dom-utils.js',
    'src/content/bridge/dom-approval.js',
    'src/content/bridge/dom-models.js',
    'src/content/bridge/dom-mode-health.js',
    'src/content/bridge/dom-composer.js',
    'src/content/bridge/dom-markdown.js',
    'src/content/bridge/dom-media.js',
    'src/content/bridge/dom-conversations.js',
    'src/content/bridge/dom-conv-manage.js',
    'src/content/bridge/dom-turn-stream.js',
    'src/content/bridge/dom-turn.js',
    'src/content/bridge-dom.js'
  ];

  let ws = null;
  let wsConnected = false;
  let connecting = false;
  let backoffMs = MIN_BACKOFF_MS;
  let reconnectTimer = 0;
  let heartbeatTimer = 0;
  const clientId = 'ext_' + Math.random().toString(36).slice(2, 10);
  const lastTabInfo = {
    tabId: null,
    url: '',
    activeModel: '',
    thinkingLevel: '',
    availableModels: [],
    availableThinkingLevels: [],
    chatMode: ''
  };

  function log() {
    const args = Array.prototype.slice.call(arguments);
    args.unshift('[GeminiBridgeWS]');
    console.log.apply(console, args);
  }

  function warn() {
    const args = Array.prototype.slice.call(arguments);
    args.unshift('[GeminiBridgeWS]');
    console.warn.apply(console, args);
  }

  async function loadBridgeSettings() {
    const boot = root.GEMINI_BRIDGE_BOOTSTRAP || {};
    let stored = {};
    try {
      const res = await chrome.storage.local.get([STORAGE_KEY]);
      stored = (res && res[STORAGE_KEY]) || {};
    } catch (e) {}

    const wsUrl = boot.wsUrl || stored.wsUrl || 'ws://127.0.0.1:18765/ws/extension';
    const httpUrl = boot.httpUrl || stored.httpUrl || 'http://127.0.0.1:18765';
    const token = boot.token || stored.token || '';
    let hintedProfile = '';
    try {
      const tabs = await chrome.tabs.query({ url: ['https://gemini.google.com/*'] });
      for (const t of tabs || []) {
        const m = t && t.url && /#gwb_profile=([a-zA-Z0-9_-]{1,32})\b/.exec(t.url);
        if (m && m[1]) { hintedProfile = m[1]; break; }
      }
    } catch (e) {}

    const profileId = hintedProfile || stored.profileId || boot.profileId || 'default';
    if (boot.token && (stored.token !== boot.token || stored.profileId !== profileId || stored.wsUrl !== wsUrl)) {
      try { await chrome.storage.local.set({ [STORAGE_KEY]: { wsUrl, httpUrl, token, profileId } }); } catch (e) {}
    }
    return { wsUrl, httpUrl, token, profileId };
  }

  async function getAAStats() {
    try {
      if (root.AAConfig && typeof root.AAConfig.loadStats === 'function') {
        const stats = await root.AAConfig.loadStats();
        const today = root.AAConfig.localDayKey();
        if (stats.day !== today) {
          return { totalClicks: stats.totalClicks || 0, todayClicks: 0, day: today, lastAt: stats.lastAt || 0 };
        }
        return stats;
      }
    } catch (e) {}
    return { totalClicks: 0, todayClicks: 0, day: '', lastAt: 0 };
  }

  function isGeminiAppUrl(url) {
    return typeof url === 'string' && /^https:\/\/([^/]+\.)?gemini\.google(\.com)?\//i.test(url);
  }

  function waitForTabComplete(tabId, timeoutMs) {
    return new Promise(function (resolve) {
      let done = false;
      const timer = setTimeout(function () {
        if (done) return;
        done = true;
        chrome.tabs.onUpdated.removeListener(onUpdated);
        resolve(false);
      }, timeoutMs || 15000);

      function onUpdated(id, info) {
        if (id === tabId && info.status === 'complete' && !done) {
          done = true;
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          setTimeout(function () { resolve(true); }, 600);
        }
      }
      chrome.tabs.onUpdated.addListener(onUpdated);
      chrome.tabs.get(tabId, function (tab) {
        if (!chrome.runtime.lastError && tab && tab.status === 'complete' && !done) {
          done = true;
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          resolve(true);
        }
      });
    });
  }

  async function findGeminiTab(openIfMissing) {
    try {
      if (W.ensureUsageTabIdLoaded) await W.ensureUsageTabIdLoaded();
      const tabs = await chrome.tabs.query({ url: ['https://gemini.google.com/*', 'https://*.gemini.google.com/*'] });
      const appTabs = (tabs || []).filter(function (t) {
        if (W.isUsageMonitorTab && W.isUsageMonitorTab(t)) return false;
        return /^https:\/\/([^/]+\.)?gemini\.google\.com\/(?:u\/\d+\/)?app(?:[/?#]|$)/i.test(t.url || '');
      });
      if (appTabs.length) {
        const sorted = appTabs.slice().sort(function (a, b) {
          const score = function (t) {
            let s = 0;
            if (t.active) s += 100;
            if (t.url && t.url.indexOf('/app') !== -1) s += 50;
            if (t.url && t.url.indexOf('/customize') === -1 && t.url.indexOf('/settings') === -1) s += 20;
            if (t.id === lastTabInfo.tabId) s += 10;
            return s;
          };
          return score(b) - score(a);
        });
        return sorted[0];
      }
      if (openIfMissing) {
        const created = await chrome.tabs.create({ url: 'https://gemini.google.com/app', active: true });
        await waitForTabComplete(created.id, 15000);
        return created;
      }
    } catch (e) {
      warn('findGeminiTab failed', e);
    }
    return null;
  }

  function sendTabMessage(tabId, payload) {
    return new Promise(function (resolve, reject) {
      chrome.tabs.sendMessage(tabId, payload, function (resp) {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message || 'tabs.sendMessage failed'));
          return;
        }
        resolve(resp);
      });
    });
  }

  async function ensureContentScriptAndSend(tab, payload) {
    try {
      return await sendTabMessage(tab.id, payload);
    } catch (err) {
      try {
        await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: CONTENT_SCRIPT_FILES });
        await new Promise(function (r) { setTimeout(r, 400); });
        return await sendTabMessage(tab.id, payload);
      } catch (e2) {
        throw err;
      }
    }
  }

  function wsSend(obj) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    try {
      ws.send(JSON.stringify(obj));
      return true;
    } catch (e) {
      warn('wsSend error', e);
      return false;
    }
  }

  async function sendHello(extra) {
    const cfg = await loadBridgeSettings();
    const aaStats = await getAAStats();
    const tab = await findGeminiTab(false);
    let tabStatus = null;
    if (tab && tab.id) {
      lastTabInfo.tabId = tab.id;
      lastTabInfo.url = tab.url || lastTabInfo.url;
      try {
        tabStatus = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
        if (tabStatus && tabStatus.ok) {
          if (tabStatus.activeModel) lastTabInfo.activeModel = tabStatus.activeModel;
          if (tabStatus.thinkingLevel !== undefined) lastTabInfo.thinkingLevel = tabStatus.thinkingLevel;
          if (tabStatus.chatMode) lastTabInfo.chatMode = tabStatus.chatMode;
          if (Array.isArray(tabStatus.availableModels) && tabStatus.availableModels.length) {
            lastTabInfo.availableModels = tabStatus.availableModels;
          }
          if (tabStatus.url) lastTabInfo.url = tabStatus.url;
        }
      } catch (e) {}
    }

    wsSend(Object.assign({
      type: 'HELLO',
      version: EXT_VERSION,
      clientId: clientId,
      profileId: cfg.profileId,
      tabId: tab ? tab.id : null,
      url: (tabStatus && tabStatus.url) || (tab && tab.url) || '',
      activeModel: lastTabInfo.activeModel || '',
      thinkingLevel: lastTabInfo.thinkingLevel || '',
      availableModels: lastTabInfo.availableModels || [],
      availableThinkingLevels: lastTabInfo.availableThinkingLevels || [],
      chatMode: lastTabInfo.chatMode || '',
      userTurns: (tabStatus && typeof tabStatus.userTurns === 'number') ? tabStatus.userTurns : 0,
      contextStats: (tabStatus && tabStatus.contextStats) || null,
      aaStats: aaStats,
      editorReady: !!(tabStatus && tabStatus.editorReady),
      pageHealthy: tabStatus ? (tabStatus.pageHealthy !== false) : true,
      pageIssue: (tabStatus && tabStatus.pageIssue) || '',
      pageIssueDetail: (tabStatus && tabStatus.pageIssueDetail) || '',
      capabilities: { guarded_mcp_turn: true, rename_conversation: true, delete_conversation: true }
    }, extra || {}));
  }

  function stopHeartbeat() {
    if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = 0; }
  }

  function startHeartbeat() {
    stopHeartbeat();
    heartbeatTimer = setInterval(function () {
      if (ws && ws.readyState === WebSocket.OPEN) wsSend({ type: 'PING', ts: Date.now() });
    }, HEARTBEAT_MS);
  }

  function scheduleReconnect() {
    if (reconnectTimer) return;
    const delay = backoffMs;
    backoffMs = Math.min(MAX_BACKOFF_MS, Math.round(backoffMs * 1.8));
    reconnectTimer = setTimeout(function () { reconnectTimer = 0; connect(); }, delay);
  }

  async function connect() {
    if (connecting) return;
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    connecting = true;
    let cfg;
    try { cfg = await loadBridgeSettings(); }
    catch (e) { connecting = false; scheduleReconnect(); return; }
    if (!cfg.token) { connecting = false; scheduleReconnect(); return; }

    const sep = cfg.wsUrl.indexOf('?') === -1 ? '?' : '&';
    const url = cfg.wsUrl + sep + 'token=' + encodeURIComponent(cfg.token) + '&profileId=' + encodeURIComponent(cfg.profileId || 'default');
    try {
      log('Connecting to local bridge:', cfg.wsUrl, 'profile=', cfg.profileId);
      const sock = new WebSocket(url);
      ws = sock;

      sock.onopen = function () {
        connecting = false;
        wsConnected = true;
        backoffMs = MIN_BACKOFF_MS;
        log('Connected to local bridge:', cfg.wsUrl, 'profile=', cfg.profileId);
        startHeartbeat();
        sendHello();
      };
      sock.onmessage = function (evt) {
        let msg = null;
        try { msg = JSON.parse(evt.data); } catch (e) { return; }
        W.handleBridgeCommand(msg);
      };
      sock.onerror = function (evt) {
        connecting = false;
        warn('WebSocket error while connecting to', cfg.wsUrl, evt && evt.message ? evt.message : '');
      };
      sock.onclose = function (evt) {
        connecting = false;
        wsConnected = false;
        stopHeartbeat();
        warn('WebSocket closed:', evt && evt.code, evt && evt.reason ? evt.reason : '');
        if (ws === sock) ws = null;
        scheduleReconnect();
      };
    } catch (e) {
      connecting = false;
      warn('WebSocket init error', e);
      scheduleReconnect();
    }
  }

  function ensureKeepaliveAlarm() {
    try {
      if (chrome.alarms && typeof chrome.alarms.create === 'function') {
        chrome.alarms.create(KEEPALIVE_ALARM, { periodInMinutes: 0.5 });
      }
    } catch (e) {}
  }

  async function dedupeBlankGeminiTabs() {
    try {
      if (W.ensureUsageTabIdLoaded) await W.ensureUsageTabIdLoaded();
      const rawTabs = await chrome.tabs.query({ url: ['https://gemini.google.com/app', 'https://gemini.google.com/app/'] });
      const tabs = (rawTabs || []).filter(function (t) {
        return !(W.isUsageMonitorTab && W.isUsageMonitorTab(t));
      });
      if (tabs.length > 1) {
        const keep = tabs.find(function (t) { return t.active; }) || tabs[0];
        for (const t of tabs) {
          if (t.id !== keep.id) { try { await chrome.tabs.remove(t.id); } catch (e) {} }
        }
      }
    } catch (e) {}
  }

  Object.assign(W, {
    lastTabInfo: lastTabInfo,
    warn: warn,
    wsSend: wsSend,
    sendHello: sendHello,
    findGeminiTab: findGeminiTab,
    waitForTabComplete: waitForTabComplete,
    sendTabMessage: sendTabMessage,
    ensureContentScriptAndSend: ensureContentScriptAndSend
  });

  if (chrome.alarms && chrome.alarms.onAlarm) {
    chrome.alarms.onAlarm.addListener(function (alarm) {
      if (alarm && alarm.name === KEEPALIVE_ALARM) {
        if (!ws || ws.readyState !== WebSocket.OPEN) connect();
        else wsSend({ type: 'PING', ts: Date.now() });
      }
    });
  }

  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || typeof msg !== 'object') return;
    if (sender && sender.tab && W.isUsageMonitorTab && W.isUsageMonitorTab(sender.tab)) {
      if (msg.type === 'BRIDGE_EVENT' || msg.type === 'AA_EVENT') {
        sendResponse({ ok: true, ignored: true });
        return true;
      }
    }
    if (msg.type === 'BRIDGE_EVENT' && msg.event) {
      const ev = msg.event;
      if (sender && sender.tab) {
        lastTabInfo.tabId = sender.tab.id;
        if (sender.tab.url) lastTabInfo.url = sender.tab.url;
        if (Number.isInteger(sender.tab.id) && ev.tabId == null) ev.tabId = sender.tab.id;
      }
      if (ev.chatMode) lastTabInfo.chatMode = String(ev.chatMode);
      if (ev.type === 'TAB_READY') {
        if (ev.activeModel) lastTabInfo.activeModel = ev.activeModel;
        if (Array.isArray(ev.availableModels) && ev.availableModels.length) lastTabInfo.availableModels = ev.availableModels;
        sendHello();
      } else {
        wsSend(ev);
      }
      sendResponse({ ok: true, connected: wsConnected });
      return true;
    }
    if (msg.type === 'BRIDGE_FETCH_IMAGE' && msg.url) {
      W.fetchImageAsBase64(msg.url)
        .then(function (data) { sendResponse({ ok: true, data: data }); })
        .catch(function (err) { sendResponse({ ok: false, error: String(err && err.message || err) }); });
      return true;
    }
    if (msg.type === 'AA_EVENT' && msg.event === 'click') {
      setTimeout(function () { if (wsConnected) sendHello(); }, 250);
    }
  });

  chrome.tabs.onUpdated.addListener(function (tabId, changeInfo, tab) {
    if (W.isUsageMonitorTab && (W.isUsageMonitorTab(tabId) || W.isUsageMonitorTab(tab))) return;
    if (changeInfo.status === 'complete' && tab && isGeminiAppUrl(tab.url)) {
      lastTabInfo.tabId = tabId;
      lastTabInfo.url = tab.url;
      if (wsConnected) setTimeout(function () { sendHello(); }, 800);
    }
  });

  chrome.runtime.onStartup.addListener(function () {
    ensureKeepaliveAlarm();
    connect();
    setTimeout(dedupeBlankGeminiTabs, 2500);
  });

  chrome.runtime.onInstalled.addListener(function () {
    ensureKeepaliveAlarm();
    connect();
  });

  ensureKeepaliveAlarm();
  connect();

  root.GeminiBridgeWS = {
    connect: connect,
    sendHello: sendHello,
    isConnected: function () { return wsConnected; }
  };
})(typeof globalThis !== 'undefined' ? globalThis : self);
