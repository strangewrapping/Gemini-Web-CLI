/*
 * Gemini Web Local Bridge —— MV3 Service Worker WebSocket Client
 * -----------------------------------------------------------------
 * Runs inside the MV3 Service Worker (exempt from gemini.google.com page CSP).
 * Maintains a persistent WebSocket to ws://127.0.0.1:18765/ws/extension with
 * 20-second PING/PONG heartbeat + alarm watchdog + exponential backoff reconnect.
 * Routes bridge commands to the active gemini.google.com tab and fetches cross-origin
 * generated images (googleusercontent.com) with credentials.
 */
(function (root) {
  'use strict';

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
  ) || '1.3.7';
  const EXT_VERSION = MANIFEST_VERSION + '-bridge';

  let ws = null;
  let wsConnected = false;
  let connecting = false;
  let backoffMs = MIN_BACKOFF_MS;
  let reconnectTimer = 0;
  let heartbeatTimer = 0;
  let clientId = 'ext_' + Math.random().toString(36).slice(2, 10);
  let lastTabInfo = {
    tabId: null,
    url: '',
    activeModel: '',
    thinkingLevel: '',
    availableModels: [],
    availableThinkingLevels: [],
    chatMode: 'Chat'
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
    } catch (e) { /* ignore */ }

    // Bootstrap written by Start-Engine.ps1 takes precedence if token is non-empty
    const wsUrl = boot.wsUrl || stored.wsUrl || 'ws://127.0.0.1:18765/ws/extension';
    const httpUrl = boot.httpUrl || stored.httpUrl || 'http://127.0.0.1:18765';
    const token = boot.token || stored.token || '';
    // Allow explicit #gwb_profile=<id> launch fragment on a Gemini tab to bind/heal this window's profileId.
    let hintedProfile = '';
    try {
      const tabs = await chrome.tabs.query({ url: ['https://gemini.google.com/*'] });
      for (const t of tabs || []) {
        const m = t && t.url && /#gwb_profile=([a-zA-Z0-9_-]{1,32})\b/.exec(t.url);
        if (m && m[1]) {
          hintedProfile = m[1];
          break;
        }
      }
    } catch (e) { /* ignore */ }

    // Keep each isolated browser profile's bound profileId once stored so launching
    // another profile never hijacks this window's identity via shared bridge-bootstrap.js.
    const profileId = hintedProfile || stored.profileId || boot.profileId || 'default';

    if (boot.token && (stored.token !== boot.token || stored.profileId !== profileId || stored.wsUrl !== wsUrl)) {
      try {
        await chrome.storage.local.set({
          [STORAGE_KEY]: { wsUrl, httpUrl, token, profileId }
        });
      } catch (e) { /* ignore */ }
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
    } catch (e) { /* ignore */ }
    return { totalClicks: 0, todayClicks: 0, day: '', lastAt: 0 };
  }

  function isGeminiAppUrl(url) {
    return typeof url === 'string' && /^https:\/\/([^/]+\.)?gemini\.google(\.com)?\//i.test(url);
  }

  async function findGeminiTab(openIfMissing) {
    try {
      const tabs = await chrome.tabs.query({
        url: ['https://gemini.google.com/*', 'https://*.gemini.google.com/*']
      });
      // Usage/settings pages can be open too, but only /app (or /u/N/app) tabs have a composer.
      const appTabs = (tabs || []).filter(function (t) {
        return /^https:\/\/([^/]+\.)?gemini\.google\.com\/(?:u\/\d+\/)?app(?:[/?#]|$)/i.test(t.url || '');
      });
      if (appTabs.length) {
        // Prefer active tab in current window, then any active tab, then /app tab, then most recently accessed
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
        if (id === tabId && info.status === 'complete') {
          if (done) return;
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
      // Content script might not have been injected yet (e.g. tab was open before extension reload)
      try {
        await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          files: [
            'src/shared/config.js',
            'src/content/core.js',
            'src/content/engine.js',
            'src/content/boot.js',
            'src/content/bridge-dom.js'
          ]
        });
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
      } catch (e) { /* tab may still be loading */ }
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
      capabilities: {
        guarded_mcp_turn: true,
        rename_conversation: true,
        delete_conversation: true
      }
    }, extra || {}));
  }

  async function fetchImageAsBase64(url) {
    const resp = await fetch(url, { credentials: 'include' });
    if (!resp.ok) {
      throw new Error('HTTP ' + resp.status);
    }
    const contentType = resp.headers.get('content-type') || 'image/png';
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = '';
    const chunkSize = 0x8000;
    for (let i = 0; i < bytes.length; i += chunkSize) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    return {
      mimeType: contentType.split(';')[0].trim(),
      dataBase64: btoa(binary),
      sizeBytes: bytes.length
    };
  }

  /**
   * Scrapes official Gemini Web "Usage limits" without disturbing the active chat tab:
   * Opens a background tab to https://gemini.google.com/app, navigates/clicks Settings -> Usage limits
   * (or inspects usage DOM directly), extracts currentPct/currentReset/weeklyPct/weeklyReset,
   * and closes the temporary tab.
   */
  async function scrapeOfficialUsage() {
    // First try active tab if it already happens to display usage limits modal/page
    const activeTab = await findGeminiTab(false);
    if (activeTab && activeTab.id) {
      try {
        const quick = await sendTabMessage(activeTab.id, { type: 'BRIDGE_SCRAPE_USAGE_INLINE' });
        if (quick && quick.ok && quick.found) {
          return quick.usage;
        }
      } catch (e) { /* ignore */ }
    }

    // Open a background tab so we never interrupt an ongoing conversation
    let tempTab = null;
    try {
      tempTab = await chrome.tabs.create({
        url: 'https://gemini.google.com/app',
        active: false
      });
      await waitForTabComplete(tempTab.id, 18000);
      await new Promise(function (r) { setTimeout(r, 1800); });

      const results = await chrome.scripting.executeScript({
        target: { tabId: tempTab.id },
        func: async function () {
          function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
          function norm(s) { return String(s || '').replace(/\s+/g, ' ').trim(); }

          function parseUsageText(text) {
            const cleaned = norm(text);
            if (!cleaned) return null;

            // Match patterns such as:
            // "Current usage 12% used Resets at 5:30 PM" / "当前用量 12%..."
            // "Weekly limit 34% used Resets Mon, Nov 30" / "每周限额 34%..."
            const result = {
              currentPct: null,
              currentReset: '',
              weeklyPct: null,
              weeklyReset: '',
              rawSnippet: ''
            };

            function extractSection(labelRe, stopRe) {
              const m = cleaned.match(labelRe);
              if (!m) return { pct: null, reset: '' };
              const startIdx = m.index + m[0].length;
              let slice = cleaned.slice(startIdx, startIdx + 140);
              if (stopRe) {
                const sm = slice.match(stopRe);
                if (sm) slice = slice.slice(0, sm.index);
              }
              const pctM = slice.match(/(\d{1,3})\s*%/);
              const resetM = slice.match(/((?:Resets?|重置)[^%\n]{1,50}?)(?=\s+\d{1,3}\s*%|\s+Get\s|\s+Upgrade|\s+Updated|$)/i);
              return {
                pct: pctM ? Number(pctM[1]) : null,
                reset: resetM ? norm(resetM[1]) : ''
              };
            }

            const curSec = extractSection(/(?:Current\s+usage|当前用量|当前使用量|当前使用情况|当前限额|当前窗口|5\s*小时用量|5\s*小时限额|每\s*5\s*小时)/i, /(?:Weekly\s+limit|每周限额|每周用量|每周上限|每周使用量|周限额|本周)/i);
            const wkSec = extractSection(/(?:Weekly\s+limit|每周限额|每周用量|每周上限|每周使用量|周限额|本周)/i, /(?:Get\s+\d+x|Upgrade|升级|AI\s+Ultra|管理订阅)/i);
            result.currentPct = curSec.pct;
            result.currentReset = curSec.reset;
            result.weeklyPct = wkSec.pct;
            result.weeklyReset = wkSec.reset;

            if (result.currentPct !== null || result.weeklyPct !== null) {
              const idx = cleaned.search(/Usage\s+limits|Current\s+usage|用量限额|用量限制|使用限额|使用限制|当前用量|每周限额/i);
              result.rawSnippet = idx >= 0 ? cleaned.slice(idx, idx + 320) : cleaned.slice(0, 320);
              return result;
            }
            return null;
          }

          function isNodeShown(el) {
            if (!el || !el.isConnected) return false;
            try {
              const st = window.getComputedStyle(el);
              if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
            } catch (e) {}
            return true;
          }

          function parseUsageFromDialogOrBars() {
            const scopes = Array.from(document.querySelectorAll('[role="dialog"], mat-dialog-container, .cdk-overlay-pane'));
            for (const sc of scopes) {
              if (!isNodeShown(sc)) continue;
              const txt = norm(sc.innerText || sc.textContent || '');
              if (!txt) continue;
              const parsed = parseUsageText(txt);
              if (parsed) return parsed;
              if (/(?:Usage\s+limits|用量限额|用量限制|使用限额|每周|小时|重置)/i.test(txt)) {
                const pctMatches = Array.from(txt.matchAll(/(\d{1,3})\s*%/g)).map(function (m) { return Number(m[1]); });
                const barVals = Array.from(sc.querySelectorAll('[role="progressbar"], mat-progress-bar'))
                  .map(function (b) {
                    const v = b.getAttribute('aria-valuenow');
                    return (v !== null && v !== '' && !isNaN(Number(v))) ? Math.round(Number(v)) : null;
                  })
                  .filter(function (v) { return v !== null; });
                const vals = pctMatches.length ? pctMatches : barVals;
                if (vals.length) {
                  const resetMatches = Array.from(txt.matchAll(/((?:Resets?|重置|恢复)[^%\n。]{1,40})/gi)).map(function (m) { return norm(m[1]); });
                  return {
                    currentPct: vals[0],
                    currentReset: resetMatches[0] || '',
                    weeklyPct: vals.length >= 2 ? vals[1] : null,
                    weeklyReset: resetMatches[1] || '',
                    rawSnippet: txt.slice(0, 320)
                  };
                }
              }
            }
            return null;
          }

          function realClick(el) {
            if (!el) return;
            try {
              const r = el.getBoundingClientRect();
              const opts = { bubbles: true, cancelable: true, view: window, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
              el.dispatchEvent(new PointerEvent('pointerdown', opts));
              el.dispatchEvent(new MouseEvent('mousedown', opts));
              el.dispatchEvent(new PointerEvent('pointerup', opts));
              el.dispatchEvent(new MouseEvent('mouseup', opts));
              el.click();
            } catch (e) {
              try { el.click(); } catch (e2) {}
            }
          }

          function clickItemClean(el) {
            if (!el) return;
            try {
              el.focus && el.focus();
              el.click();
            } catch (e) {
              realClick(el);
            }
          }

          function clickByText(patterns, rootScope, useCleanClick) {
            const scope = rootScope || document;
            const nodes = scope.querySelectorAll('button, a, [role="menuitem"], [role="button"], [role="listitem"]');
            for (const re of patterns) {
              for (const el of nodes) {
                if (!isNodeShown(el)) continue;
                const clone = el.cloneNode(true);
                if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
                const txt = norm(clone.textContent);
                const aria = norm(el.getAttribute && el.getAttribute('aria-label'));
                if ((txt && re.test(txt)) || (aria && re.test(aria))) {
                  if ((txt.length + aria.length) < 120) {
                    if (useCleanClick) clickItemClean(el);
                    else realClick(el);
                    return txt || aria;
                  }
                }
              }
            }
            return '';
          }

          function clickSettingsButton() {
            const directSels = [
              '[data-test-id*="settings" i]',
              'button[aria-label*="Settings" i]',
              'button[aria-label*="设置"]',
              'a[aria-label*="Settings" i]',
              'a[aria-label*="设置"]'
            ];
            for (const sel of directSels) {
              for (const el of document.querySelectorAll(sel)) {
                if (isNodeShown(el)) {
                  clickItemClean(el);
                  return true;
                }
              }
            }
            for (const icon of document.querySelectorAll('mat-icon, .mat-icon')) {
              const fn = String(icon.getAttribute('fonticon') || icon.getAttribute('data-mat-icon-name') || norm(icon.textContent)).toLowerCase();
              if (fn === 'settings' || fn === 'settings_outlined') {
                const btn = icon.closest('button, a, [role="button"]') || icon;
                if (isNodeShown(btn)) {
                  clickItemClean(btn);
                  return true;
                }
              }
            }
            return !!clickByText([/Settings\s*&?\s*help/i, /^Settings$/i, /设置与帮助/, /设置和帮助/, /^设置$/], document, true);
          }

          // Step 1: Wait for Gemini app shell to hydrate, ensure sidebar expanded, then open Settings
          let openedSettings = false;
          for (let w = 0; w < 8 && !openedSettings; w++) {
            openedSettings = clickSettingsButton();
            if (!openedSettings && w === 2) {
              clickByText([/Main\s+menu/i, /Expand\s+menu/i, /主菜单/, /展开菜单/], document, true);
            }
            if (!openedSettings) await sleep(600);
          }
          await sleep(1000);

          // Collect visible settings menu labels for diagnostics
          const seenMenuLabels = [];
          const overlayRoot = document.querySelector('.cdk-overlay-container') || document;
          for (const mi of overlayRoot.querySelectorAll('[role="menuitem"], button, a')) {
            if (!isNodeShown(mi)) continue;
            const clone = mi.cloneNode(true);
            if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
            const lbl = norm(clone.textContent || mi.getAttribute('aria-label') || '');
            if (lbl && lbl.length <= 40 && seenMenuLabels.indexOf(lbl) === -1) seenMenuLabels.push(lbl);
          }

          // Step 2: Check if usage is already rendered, otherwise click "用量限额" / "Usage limits" (with 1 clean retry if dialog didn't mount)
          const immediate = parseUsageFromDialogOrBars() || parseUsageText(document.body ? document.body.innerText : '');
          if (immediate) return immediate;

          const usagePatterns = [
            /^(?:Usage\s+limits|用量限额|用量限制|使用限额|使用限制)$/i,
            /Usage\s+limits|用量限额|用量限制|使用限额|使用限制/i,
            /用量上限|使用量|用量|额度/
          ];
          let clickedUsage = clickByText(usagePatterns, overlayRoot, true) || clickByText(usagePatterns, document, true);
          await sleep(1600);

          // Poll up to 6 seconds; if after 2s still no dialog appeared, re-open Settings & click once more via realClick
          for (let attempt = 0; attempt < 12; attempt++) {
            const parsed = parseUsageFromDialogOrBars() || parseUsageText(document.body ? document.body.innerText : '');
            if (parsed) return parsed;
            if (attempt === 3 && !document.querySelector('[role="dialog"], mat-dialog-container')) {
              clickSettingsButton();
              await sleep(700);
              const retryClick = clickByText(usagePatterns, document.querySelector('.cdk-overlay-container') || document, false);
              if (retryClick) clickedUsage = retryClick;
            }
            await sleep(500);
          }

          let afterSnippet = '';
          const dlgs = document.querySelectorAll('[role="dialog"], mat-dialog-container, .cdk-overlay-pane');
          for (const d of dlgs) {
            if (!isNodeShown(d)) continue;
            const t = norm(d.innerText || d.textContent || '');
            if (t && t.length > afterSnippet.length) afterSnippet = t;
          }
          if (!afterSnippet && location.href.indexOf('/app') === -1) {
            afterSnippet = location.href + ' | ' + norm((document.body && document.body.innerText) || '');
          }
          const diag = clickedUsage
            ? (' [已点击:' + clickedUsage + ' | 页面内容: ' + (afterSnippet.slice(0, 180) || '(未弹出对话框)') + ']')
            : (seenMenuLabels.length
              ? (' [设置菜单项: ' + seenMenuLabels.slice(0, 12).join(' / ') + ']')
              : (openedSettings ? ' [已点设置但未检测到菜单项]' : ' [未找到设置按钮]'));
          return {
            currentPct: null,
            currentReset: '',
            weeklyPct: null,
            weeklyReset: '',
            rawSnippet: '',
            note: '未解析到官方用量数值' + diag
          };
        }
      });

      const out = (results && results[0] && results[0].result) || {};
      out.fetchedAt = new Date().toISOString();
      return out;
    } finally {
      if (tempTab && tempTab.id) {
        try { await chrome.tabs.remove(tempTab.id); } catch (e) { /* ignore */ }
      }
    }
  }

  let lastConversations = [];

  async function handleBridgeCommand(msg) {
    if (!msg || typeof msg !== 'object') return;
    const type = msg.type;

    if (type === 'PONG') {
      return;
    }

    if (type === 'GET_STATUS') {
      await sendHello({ requestId: msg.requestId || null });
      return;
    }

    if (type === 'FETCH_OFFICIAL_USAGE') {
      try {
        const usage = await scrapeOfficialUsage();
        wsSend({
          type: 'OFFICIAL_USAGE',
          requestId: msg.requestId || null,
          currentPct: usage.currentPct,
          currentReset: usage.currentReset || '',
          weeklyPct: usage.weeklyPct,
          weeklyReset: usage.weeklyReset || '',
          rawSnippet: usage.rawSnippet || '',
          note: usage.note || '',
          fetchedAt: usage.fetchedAt || new Date().toISOString()
        });
      } catch (err) {
        wsSend({
          type: 'OFFICIAL_USAGE',
          requestId: msg.requestId || null,
          error: String(err && err.message || err),
          fetchedAt: new Date().toISOString()
        });
      }
      return;
    }

    if (type === 'SET_PERMISSION_MODE') {
      const mode = String(msg.mode || 'ask').toLowerCase();
      try {
        if (root.AAConfig && typeof root.AAConfig.load === 'function' && typeof root.AAConfig.save === 'function') {
          const aaCfg = await root.AAConfig.load();
          aaCfg.enabled = (mode === 'auto');
          await root.AAConfig.save(aaCfg);
        }
      } catch (e) { warn('Failed updating AAConfig for permission mode:', e); }
      const t = await findGeminiTab(false);
      if (t && t.id) {
        try {
          await ensureContentScriptAndSend(t, { type: 'BRIDGE_SET_PERMISSION_MODE', payload: { mode: mode } });
        } catch (e) { /* ignore */ }
      }
      wsSend({
        type: 'PERMISSION_MODE_RESULT',
        requestId: msg.requestId || null,
        ok: true,
        mode: mode
      });
      return;
    }

    if (type === 'RESOLVE_APPROVAL') {
      const action = String(msg.action || '').toLowerCase();
      const t = await findGeminiTab(false);
      let resp = { ok: false, error: 'No active Gemini tab.' };
      if (t && t.id) {
        try {
          resp = await ensureContentScriptAndSend(t, { type: 'BRIDGE_RESOLVE_APPROVAL', payload: { action: action } });
        } catch (e) {
          resp = { ok: false, error: String(e && e.message || e) };
        }
      }
      wsSend({
        type: 'APPROVAL_RESULT',
        requestId: msg.requestId || null,
        ok: !!(resp && resp.ok),
        action: action,
        clickedLabel: (resp && resp.clickedLabel) || '',
        error: (resp && resp.error) || ''
      });
      return;
    }

    if (type === 'RELOAD_EXTENSION') {
      wsSend({ type: 'RELOAD_ACK', requestId: msg.requestId || null, ok: true });
      if (chrome.runtime && typeof chrome.runtime.reload === 'function') {
        setTimeout(function () { chrome.runtime.reload(); }, 150);
      }
      return;
    }

    const allowCreate = !msg.requireExistingTab && (type === 'NEW_CHAT' || type === 'SEND_PROMPT' || type === 'LIST_MODELS');
    let tab = null;
    if (Number.isInteger(msg.targetTabId) && msg.targetTabId > 0) {
      try {
        const pinned = await chrome.tabs.get(msg.targetTabId);
        if (pinned && pinned.id && /^https:\/\/gemini\.google\.com\//i.test(pinned.url || '')) {
          tab = pinned;
        }
      } catch (e) { /* pinned tab closed or unavailable */ }
      if (!tab && msg.strictTargetTab) {
        if (msg.turnId) {
          wsSend({
            type: 'TURN_ERROR',
            turnId: msg.turnId,
            code: 'pinned_tab_lost',
            dispatchPhase: 'preflight_rejected',
            error: 'Pinned Gemini tab is no longer available; refusing to fall back to another tab.'
          });
        } else if (msg.requestId) {
          wsSend({
            type: 'COMMAND_ERROR',
            requestId: msg.requestId,
            code: 'pinned_tab_lost',
            error: 'Pinned Gemini tab is no longer available; refusing to fall back to another tab.'
          });
        }
        return;
      }
    }
    if (!tab) {
      tab = await findGeminiTab(allowCreate);
    }
    if (!tab || !tab.id) {
      if (msg.turnId) {
        wsSend({
          type: 'TURN_ERROR',
          turnId: msg.turnId,
          code: 'no_tab',
          dispatchPhase: 'preflight_rejected',
          error: 'No https://gemini.google.com tab found in Chrome profile.'
        });
      } else if (msg.requestId) {
        wsSend({
          type: 'COMMAND_ERROR',
          requestId: msg.requestId,
          code: 'no_tab',
          error: 'No https://gemini.google.com tab found.'
        });
      }
      return;
    }

    try {
      // Ensure the Gemini tab is the active tab within its dedicated browser window
      // (does NOT steal OS foreground focus from agy CLI, but guarantees composer/popover DOM works!)
      if (!tab.active && (type === 'SEND_PROMPT' || type === 'LIST_MODELS' || type === 'SWITCH_MODEL' || type === 'SWITCH_THINKING' || type === 'SWITCH_CHAT_MODE' || type === 'INSPECT_DOM' || type === 'UPLOAD_ONLY' || type === 'NEW_CHAT' || type === 'RENAME_CONVERSATION' || type === 'DELETE_CONVERSATION')) {
        try {
          await chrome.tabs.update(tab.id, { active: true });
          await new Promise(function (r) { setTimeout(r, 250); });
        } catch (e) { /* ignore */ }
      }

      if (type === 'SEND_PROMPT') {
        await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_SEND_PROMPT',
          payload: msg
        });
      } else if (type === 'UPLOAD_ONLY') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_UPLOAD_ONLY',
          payload: msg
        });
        wsSend({
          type: 'UPLOAD_RESULT',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          error: (resp && resp.error) || ''
        });
      } else if (type === 'NEW_CHAT') {
        let resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_NEW_CHAT',
          payload: msg
        });
        // If the sidebar New Chat button wasn't found or didn't reset cleanly,
        // navigate directly to /app and wait until the fresh editor is ready.
        if (!resp || !resp.ok) {
          try {
            await chrome.tabs.update(tab.id, { url: 'https://gemini.google.com/app' });
            await waitForTabComplete(tab.id, 20000);
            const deadline = Date.now() + 20000;
            while (Date.now() < deadline) {
              const current = await chrome.tabs.get(tab.id);
              if (/^https:\/\/gemini\.google\.com\/app\/?(?:[?#]|$)/i.test(current.url || '')) {
                try {
                  const status = await ensureContentScriptAndSend(current, { type: 'BRIDGE_DOM_STATUS' });
                  if (status && status.editorReady && status.userTurns === 0) {
                    resp = { ok: true, url: current.url };
                    break;
                  }
                } catch (e) { /* wait for the page's content script */ }
              }
              await new Promise(function (r) { setTimeout(r, 400); });
            }
          } catch (e) { /* report the original failure */ }
        }
        wsSend({
          type: 'NEW_CHAT_DONE',
          requestId: msg.requestId || null,
          tabId: tab.id,
          ok: !!(resp && resp.ok),
          url: (resp && resp.url) || tab.url || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'LIST_MODELS') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_LIST_MODELS',
          payload: msg
        });
        if (resp && resp.ok) {
          lastTabInfo.activeModel = resp.activeModel || lastTabInfo.activeModel;
          lastTabInfo.availableModels = resp.models || [];
        }
        wsSend({
          type: 'MODELS_LIST',
          requestId: msg.requestId || null,
          url: tab.url || '',
          activeModel: (resp && resp.activeModel) || lastTabInfo.activeModel || '',
          models: (resp && resp.models) || [],
          error: (resp && resp.error) || ''
        });
      } else if (type === 'SWITCH_MODEL') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_SWITCH_MODEL',
          payload: msg
        });
        if (resp && resp.ok && resp.activeModel) {
          lastTabInfo.activeModel = resp.activeModel;
        }
        if (resp && Array.isArray(resp.models) && resp.models.length) {
          lastTabInfo.availableModels = resp.models;
        }
        wsSend({
          type: 'MODELS_LIST',
          requestId: msg.requestId || null,
          switched: !!(resp && resp.switched),
          activeModel: (resp && resp.activeModel) || lastTabInfo.activeModel || '',
          models: (resp && resp.models) || lastTabInfo.availableModels || [],
          error: (resp && resp.error) || ''
        });
      } else if (type === 'SWITCH_THINKING') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_SWITCH_THINKING',
          payload: msg
        });
        if (resp && resp.thinkingLevel !== undefined) {
          lastTabInfo.thinkingLevel = resp.thinkingLevel;
        }
        if (resp && resp.activeModel) {
          lastTabInfo.activeModel = resp.activeModel;
        }
        if (resp && Array.isArray(resp.levels) && resp.levels.length) {
          lastTabInfo.availableThinkingLevels = resp.levels;
        }
        wsSend({
          type: 'THINKING_RESULT',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          switched: !!(resp && resp.switched),
          activeModel: (resp && resp.activeModel) || lastTabInfo.activeModel || '',
          thinkingLevel: (resp && resp.thinkingLevel) || lastTabInfo.thinkingLevel || '',
          levels: (resp && resp.levels) || lastTabInfo.availableThinkingLevels || [],
          error: (resp && resp.error) || ''
        });
      } else if (type === 'SWITCH_CHAT_MODE') {
        let resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_SWITCH_CHAT_MODE',
          payload: msg
        });
        // If we were inside an existing chat (/app/<id>) and New Chat button wasn't visible,
        // navigate the tab directly to https://gemini.google.com/app and retry cleanly!
        if (resp && !resp.ok && resp.needsNavigateToApp) {
          await chrome.tabs.update(tab.id, { url: 'https://gemini.google.com/app' });
          await waitForTabComplete(tab.id, 15000);
          await new Promise(function (r) { setTimeout(r, 1400); });
          const freshTab = await chrome.tabs.get(tab.id);
          resp = await ensureContentScriptAndSend(freshTab, {
            type: 'BRIDGE_SWITCH_CHAT_MODE',
            payload: msg
          });
        }
        if (resp && resp.ok && resp.chatMode) {
          lastTabInfo.chatMode = resp.chatMode;
        }
        wsSend({
          type: 'CHAT_MODE_RESULT',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          chatMode: (resp && resp.chatMode) || lastTabInfo.chatMode || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'LIST_CONVERSATIONS') {
        const resp = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_LIST_CONVERSATIONS' });
        if (resp && Array.isArray(resp.items)) {
          lastConversations = resp.items;
        }
        wsSend({
          type: 'CONVERSATIONS_LIST',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          items: (resp && resp.items) || [],
          currentUrl: (resp && resp.currentUrl) || tab.url || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'OPEN_CONVERSATION') {
        const target = String(msg.target || '').trim();
        let list = lastConversations;
        if (!list.length) {
          const lr = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_LIST_CONVERSATIONS' });
          if (lr && Array.isArray(lr.items)) {
            list = lr.items;
            lastConversations = list;
          }
        }
        let chosen = null;
        if (/^\d+$/.test(target)) {
          const idx = parseInt(target, 10) - 1;
          if (idx >= 0 && idx < list.length) chosen = list[idx];
        } else if (/^https?:\/\/gemini\.google\.com\/(?:u\/\d+\/)?app\/[a-zA-Z0-9_-]{6,}/i.test(target)) {
          const m = target.match(/\/app\/([a-zA-Z0-9_-]{6,})/);
          const cid = m ? m[1] : target;
          const matchInList = list.find(function (c) { return c.id === cid; });
          chosen = matchInList || { id: cid, title: cid, url: target };
        } else if (target) {
          const tl = target.toLowerCase();
          chosen = list.find(function (c) { return c.id.toLowerCase() === tl; })
            || list.find(function (c) { return c.title.toLowerCase().indexOf(tl) !== -1; });
          if (!chosen && /^[a-zA-Z0-9_-]{8,}$/.test(target) && !/^(settings|usage|download)$/i.test(target)) {
            chosen = { id: target, title: target, url: 'https://gemini.google.com/app/' + target };
          }
        }
        if (!chosen) {
          wsSend({
            type: 'CONVERSATION_OPENED',
            requestId: msg.requestId || null,
            ok: false,
            error: 'No matching conversation found for "' + target + '". Run /history first to see numbered chats.'
          });
        } else if (chosen.url) {
          await chrome.tabs.update(tab.id, { url: chosen.url });
          await waitForTabComplete(tab.id, 15000);
          let ctxStats = null;
          for (let attempt = 0; attempt < 8; attempt++) {
            await new Promise(function (r) { setTimeout(r, 450); });
            try {
              const st = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
              if (st && st.contextStats) {
                ctxStats = st.contextStats;
                if (ctxStats.turns > 0) break;
              }
            } catch (e) { /* page still hydrating */ }
          }
          await sendHello();
          wsSend({
            type: 'CONVERSATION_OPENED',
            requestId: msg.requestId || null,
            ok: true,
            item: chosen,
            contextStats: ctxStats
          });
        } else {
          const clickRes = await ensureContentScriptAndSend(tab, {
            type: 'BRIDGE_OPEN_CONVERSATION_CLICK',
            payload: { title: chosen.title }
          });
          let ctxStats = null;
          for (let attempt = 0; attempt < 6; attempt++) {
            await new Promise(function (r) { setTimeout(r, 400); });
            try {
              const st = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
              if (st && st.contextStats) {
                ctxStats = st.contextStats;
                if (ctxStats.turns > 0) break;
              }
            } catch (e) { /* ignore */ }
          }
          await sendHello();
          wsSend({
            type: 'CONVERSATION_OPENED',
            requestId: msg.requestId || null,
            ok: !!(clickRes && clickRes.ok),
            item: Object.assign({}, chosen, { url: (clickRes && clickRes.url) || '' }),
            contextStats: ctxStats,
            error: (clickRes && clickRes.error) || ''
          });
        }
      } else if (type === 'EXTRACT_CONVERSATION') {
        const resp = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_EXTRACT_CONVERSATION' });
        wsSend({
          type: 'CONVERSATION_EXTRACTED',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          url: (resp && resp.url) || tab.url || '',
          conversationId: (resp && resp.conversationId) || '',
          title: (resp && resp.title) || '',
          messages: (resp && resp.messages) || [],
          totalChars: (resp && resp.totalChars) || 0,
          contextStats: (resp && resp.contextStats) || null,
          error: (resp && resp.error) || ''
        });
      } else if (type === 'RENAME_CONVERSATION') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_RENAME_CONVERSATION',
          payload: msg
        });
        wsSend({
          type: 'CONVERSATION_RENAMED',
          requestId: msg.requestId || null,
          tabId: tab.id,
          ok: !!(resp && resp.ok),
          skipped: !!(resp && resp.skipped),
          conversationId: (resp && resp.conversationId) || '',
          title: (resp && resp.title) || '',
          previousTitle: (resp && resp.previousTitle) || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'DELETE_CONVERSATION') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_DELETE_CONVERSATION',
          payload: msg
        });
        wsSend({
          type: 'CONVERSATION_DELETED',
          requestId: msg.requestId || null,
          tabId: tab.id,
          ok: !!(resp && resp.ok),
          conversationId: (resp && resp.conversationId) || '',
          url: (resp && resp.url) || tab.url || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'STOP_TURN') {
        const resp = await ensureContentScriptAndSend(tab, { type: 'BRIDGE_STOP_TURN' });
        wsSend({
          type: 'STOP_TURN_RESULT',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          clickedStop: !!(resp && resp.clickedStop)
        });
      } else if (type === 'INSPECT_DOM') {
        const resp = await ensureContentScriptAndSend(tab, {
          type: 'BRIDGE_INSPECT_DOM',
          payload: msg
        });
        wsSend({
          type: 'DOM_INSPECT_RESULT',
          requestId: msg.requestId || null,
          data: resp || {}
        });
      } else if (msg.requestId) {
        wsSend({
          type: 'COMMAND_ERROR',
          requestId: msg.requestId,
          error: 'Unsupported bridge command: ' + type
        });
      }
    } catch (err) {
      warn('Command dispatch error:', type, err);
      if (msg.turnId) {
        wsSend({
          type: 'TURN_ERROR',
          turnId: msg.turnId,
          code: 'dispatch_error',
          error: String(err && err.message || err)
        });
      } else if (msg.requestId) {
        wsSend({
          type: 'COMMAND_ERROR',
          requestId: msg.requestId,
          error: String(err && err.message || err)
        });
      }
    }
  }

  function stopHeartbeat() {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = 0;
    }
  }

  function startHeartbeat() {
    stopHeartbeat();
    heartbeatTimer = setInterval(function () {
      if (ws && ws.readyState === WebSocket.OPEN) {
        wsSend({ type: 'PING', ts: Date.now() });
      }
    }, HEARTBEAT_MS);
  }

  function scheduleReconnect() {
    if (reconnectTimer) return;
    const delay = backoffMs;
    backoffMs = Math.min(MAX_BACKOFF_MS, Math.round(backoffMs * 1.8));
    reconnectTimer = setTimeout(function () {
      reconnectTimer = 0;
      connect();
    }, delay);
  }

  async function connect() {
    if (connecting) return;
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;

    connecting = true;
    let cfg;
    try {
      cfg = await loadBridgeSettings();
    } catch (e) {
      connecting = false;
      scheduleReconnect();
      return;
    }
    if (!cfg.token) {
      connecting = false;
      // Token not provisioned yet; retry slowly
      scheduleReconnect();
      return;
    }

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
        try {
          msg = JSON.parse(evt.data);
        } catch (e) {
          return;
        }
        handleBridgeCommand(msg);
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

  // Keepalive alarm ensures SW wakes up and reconnects if browser ever suspends it
  function ensureKeepaliveAlarm() {
    try {
      if (chrome.alarms && typeof chrome.alarms.create === 'function') {
        chrome.alarms.create(KEEPALIVE_ALARM, { periodInMinutes: 0.5 });
      }
    } catch (e) { /* ignore */ }
  }

  if (chrome.alarms && chrome.alarms.onAlarm) {
    chrome.alarms.onAlarm.addListener(function (alarm) {
      if (alarm && alarm.name === KEEPALIVE_ALARM) {
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          connect();
        } else {
          wsSend({ type: 'PING', ts: Date.now() });
        }
      }
    });
  }

  // Relay messages from content script (bridge-dom.js) to local bridge WS
  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || typeof msg !== 'object') return;

    if (msg.type === 'BRIDGE_EVENT' && msg.event) {
      const ev = msg.event;
      if (sender && sender.tab) {
        lastTabInfo.tabId = sender.tab.id;
        if (sender.tab.url) lastTabInfo.url = sender.tab.url;
        if (Number.isInteger(sender.tab.id) && ev.tabId == null) {
          ev.tabId = sender.tab.id;
        }
      }
      if (ev.type === 'TAB_READY') {
        if (ev.activeModel) lastTabInfo.activeModel = ev.activeModel;
        if (Array.isArray(ev.availableModels) && ev.availableModels.length) {
          lastTabInfo.availableModels = ev.availableModels;
        }
        sendHello();
      } else {
        wsSend(ev);
      }
      sendResponse({ ok: true, connected: wsConnected });
      return true;
    }

    if (msg.type === 'BRIDGE_FETCH_IMAGE' && msg.url) {
      fetchImageAsBase64(msg.url)
        .then(function (data) {
          sendResponse({ ok: true, data: data });
        })
        .catch(function (err) {
          sendResponse({ ok: false, error: String(err && err.message || err) });
        });
      return true;
    }

    if (msg.type === 'AA_EVENT' && msg.event === 'click') {
      // Push updated Always Allow click stats asynchronously
      setTimeout(function () {
        if (wsConnected) sendHello();
      }, 250);
    }
  });

  chrome.tabs.onUpdated.addListener(function (tabId, changeInfo, tab) {
    if (changeInfo.status === 'complete' && tab && isGeminiAppUrl(tab.url)) {
      lastTabInfo.tabId = tabId;
      lastTabInfo.url = tab.url;
      if (wsConnected) {
        setTimeout(function () { sendHello(); }, 800);
      }
    }
  });

  async function dedupeBlankGeminiTabs() {
    try {
      const tabs = await chrome.tabs.query({
        url: ['https://gemini.google.com/app', 'https://gemini.google.com/app/']
      });
      if (tabs && tabs.length > 1) {
        // Keep the first (or active) /app tab, close extra duplicate blank /app tabs
        const keep = tabs.find(function (t) { return t.active; }) || tabs[0];
        for (const t of tabs) {
          if (t.id !== keep.id) {
            try { await chrome.tabs.remove(t.id); } catch (e) {}
          }
        }
      }
    } catch (e) { /* ignore */ }
  }

  chrome.runtime.onStartup.addListener(function () {
    ensureKeepaliveAlarm();
    connect();
    setTimeout(dedupeBlankGeminiTabs, 2500);
  });

  chrome.runtime.onInstalled.addListener(function () {
    ensureKeepaliveAlarm();
    connect();
  });

  // Immediate cold-start connect
  ensureKeepaliveAlarm();
  connect();

  root.GeminiBridgeWS = {
    connect: connect,
    sendHello: sendHello,
    isConnected: function () { return wsConnected; }
  };
})(typeof globalThis !== 'undefined' ? globalThis : self);
