/*
 * Gemini Web Local Bridge — Service Worker image fetcher and official usage-limits scraper.
 */
(function (root) {
  'use strict';

  const W = root.__GWB_WS__ = root.__GWB_WS__ || {};
  const USAGE_TAB_HASH = '#gwb_usage_monitor';
  const USAGE_TAB_URL = 'https://gemini.google.com/app' + USAGE_TAB_HASH;
  const USAGE_TAB_SESSION_KEY = 'gwb_usage_monitor_tab_id';

  let usageTabId = null;
  let usageTabLoaded = false;
  let usageTabLoadPromise = null;
  let inflightUsageScrape = null;

  function isUsageMonitorUrl(url) {
    return /#gwb_usage_monitor\b/i.test(String(url || ''));
  }

  function isGeminiConversationUrl(url) {
    const m = /^https:\/\/([^/]+\.)?gemini\.google\.com\/(?:u\/\d+\/)?app\/([a-zA-Z0-9_-]{6,})(?:[/?#]|$)/i.exec(String(url || ''));
    if (!m) return false;
    return !/^(?:settings|usage|download|gems|mystuff)$/i.test(m[2]);
  }

  function isGeminiHostUrl(url) {
    return /^https:\/\/([^/]+\.)?gemini\.google(\.com)?\//i.test(String(url || ''));
  }

  function ensureUsageTabIdLoaded() {
    if (usageTabLoaded) return Promise.resolve(usageTabId);
    if (usageTabLoadPromise) return usageTabLoadPromise;
    usageTabLoadPromise = (async function () {
      try {
        if (chrome.storage && chrome.storage.session) {
          const res = await chrome.storage.session.get([USAGE_TAB_SESSION_KEY]);
          const val = res && res[USAGE_TAB_SESSION_KEY];
          if (Number.isInteger(val) && val > 0 && usageTabId === null) {
            usageTabId = val;
          }
        }
      } catch (e) { /* ignore */ }
      usageTabLoaded = true;
      return usageTabId;
    })();
    return usageTabLoadPromise;
  }

  function setUsageTabId(id) {
    usageTabId = (Number.isInteger(id) && id > 0) ? id : null;
    usageTabLoaded = true;
    try {
      if (chrome.storage && chrome.storage.session) {
        if (usageTabId !== null) {
          chrome.storage.session.set({ [USAGE_TAB_SESSION_KEY]: usageTabId }).catch(function () {});
        } else {
          chrome.storage.session.remove([USAGE_TAB_SESSION_KEY]).catch(function () {});
        }
      }
    } catch (e) { /* ignore */ }
  }

  function isUsageMonitorTab(tabOrId) {
    if (typeof tabOrId === 'number') return usageTabId !== null && tabOrId === usageTabId;
    if (!tabOrId || typeof tabOrId !== 'object') return false;
    if (usageTabId !== null && tabOrId.id === usageTabId) return true;
    return isUsageMonitorUrl(tabOrId.url);
  }

  if (typeof chrome !== 'undefined' && chrome.tabs && chrome.tabs.onRemoved) {
    chrome.tabs.onRemoved.addListener(function (tabId) {
      if (usageTabId !== null && tabId === usageTabId) setUsageTabId(null);
    });
  }
  ensureUsageTabIdLoaded();

  async function ensureUsageMonitorTab() {
    await ensureUsageTabIdLoaded();
    if (usageTabId !== null) {
      try {
        const existing = await chrome.tabs.get(usageTabId);
        if (existing && existing.id && isGeminiHostUrl(existing.url) && !isGeminiConversationUrl(existing.url)) {
          return { tab: existing, created: false };
        }
      } catch (e) { /* tab closed */ }
      setUsageTabId(null);
    }

    try {
      const tabs = await chrome.tabs.query({ url: ['https://gemini.google.com/*', 'https://*.gemini.google.com/*'] });
      const tagged = (tabs || []).filter(function (t) {
        return isUsageMonitorUrl(t.url) && !isGeminiConversationUrl(t.url);
      });
      if (tagged.length) {
        const keep = tagged[0];
        setUsageTabId(keep.id);
        for (let i = 1; i < tagged.length; i++) {
          try { await chrome.tabs.remove(tagged[i].id); } catch (e) { /* ignore */ }
        }
        return { tab: keep, created: false };
      }
    } catch (e) { /* ignore */ }

    const created = await chrome.tabs.create({ url: USAGE_TAB_URL, active: false });
    setUsageTabId(created.id);
    await W.waitForTabComplete(created.id, 18000);
    await new Promise(function (r) { setTimeout(r, 1500); });
    return { tab: created, created: true };
  }

  async function fetchImageAsBase64(url) {
    const resp = await fetch(url, { credentials: 'include' });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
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

  async function runUsageScrapeInTab(tabId, isReuse) {
    const results = await chrome.scripting.executeScript({
      target: { tabId: tabId },
      args: [!!isReuse],
      func: async function (reuseExisting) {
        try { window.__GWB_USAGE_MONITOR_TAB__ = true; } catch (e) {}
        function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
        function norm(s) { return String(s || '').replace(/\s+/g, ' ').trim(); }

        function parseUsageText(text) {
          const cleaned = norm(text);
          if (!cleaned) return null;
          const result = { currentPct: null, currentReset: '', weeklyPct: null, weeklyReset: '', rawSnippet: '' };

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
            return { pct: pctM ? Number(pctM[1]) : null, reset: resetM ? norm(resetM[1]) : '' };
          }

          const curSec = extractSection(
            /(?:Current\s+usage|当前用量|当前使用量|当前使用情况|当前限额|当前窗口|5\s*小时用量|5\s*小时限额|每\s*5\s*小时)/i,
            /(?:Weekly\s+limit|每周限额|每周用量|每周上限|每周使用量|周限额|本周)/i
          );
          const wkSec = extractSection(
            /(?:Weekly\s+limit|每周限额|每周用量|每周上限|每周使用量|周限额|本周)/i,
            /(?:Get\s+\d+x|Upgrade|升级|AI\s+Ultra|管理订阅)/i
          );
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

        function hasVisibleDialog() {
          for (const d of document.querySelectorAll('[role="dialog"], mat-dialog-container')) {
            if (isNodeShown(d)) return true;
          }
          return false;
        }

        function parseUsageFromDialogOrBars() {
          for (const sc of document.querySelectorAll('[role="dialog"], mat-dialog-container, .cdk-overlay-pane')) {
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
          try { el.focus && el.focus(); el.click(); } catch (e) { realClick(el); }
        }

        async function closeVisibleDialogs() {
          for (const d of document.querySelectorAll('[role="dialog"], mat-dialog-container')) {
            if (!isNodeShown(d)) continue;
            const closeBtn = d.querySelector('button[aria-label*="Close" i], button[aria-label*="关闭"], button[mat-dialog-close]');
            if (closeBtn && isNodeShown(closeBtn)) clickItemClean(closeBtn);
          }
          try {
            document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
          } catch (e) {}
          for (let i = 0; i < 6 && hasVisibleDialog(); i++) await sleep(150);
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
              if (((txt && re.test(txt)) || (aria && re.test(aria))) && (txt.length + aria.length) < 120) {
                if (useCleanClick) clickItemClean(el);
                else realClick(el);
                return txt || aria;
              }
            }
          }
          return '';
        }

        function clickSettingsButton() {
          const directSels = [
            '[data-test-id*="settings" i]', 'button[aria-label*="Settings" i]',
            'button[aria-label*="设置"]', 'a[aria-label*="Settings" i]', 'a[aria-label*="设置"]'
          ];
          for (const sel of directSels) {
            for (const el of document.querySelectorAll(sel)) {
              if (isNodeShown(el)) { clickItemClean(el); return true; }
            }
          }
          for (const icon of document.querySelectorAll('mat-icon, .mat-icon')) {
            const fn = String(icon.getAttribute('fonticon') || icon.getAttribute('data-mat-icon-name') || norm(icon.textContent)).toLowerCase();
            if (fn === 'settings' || fn === 'settings_outlined') {
              const btn = icon.closest('button, a, [role="button"]') || icon;
              if (isNodeShown(btn)) { clickItemClean(btn); return true; }
            }
          }
          return !!clickByText([/Settings\s*&?\s*help/i, /^Settings$/i, /设置与帮助/, /设置和帮助/, /^设置$/], document, true);
        }

        if (reuseExisting) {
          if (hasVisibleDialog()) {
            await closeVisibleDialogs();
            await sleep(250);
          } else if (!/^\/(?:u\/\d+\/)?app\/?$/i.test(String(location.pathname || ''))) {
            for (let r = 0; r < 6; r++) {
              const inlineFresh = parseUsageFromDialogOrBars() || parseUsageText(document.body ? document.body.innerText : '');
              if (inlineFresh) return inlineFresh;
              await sleep(400);
            }
          }
        }

        let openedSettings = false;
        for (let w = 0; w < 8 && !openedSettings; w++) {
          openedSettings = clickSettingsButton();
          if (!openedSettings && w === 2) clickByText([/Main\s+menu/i, /Expand\s+menu/i, /主菜单/, /展开菜单/], document, true);
          if (!openedSettings) await sleep(500);
        }
        await sleep(800);

        const seenMenuLabels = [];
        const overlayRoot = document.querySelector('.cdk-overlay-container') || document;
        for (const mi of overlayRoot.querySelectorAll('[role="menuitem"], button, a')) {
          if (!isNodeShown(mi)) continue;
          const clone = mi.cloneNode(true);
          if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
          const lbl = norm(clone.textContent || mi.getAttribute('aria-label') || '');
          if (lbl && lbl.length <= 40 && seenMenuLabels.indexOf(lbl) === -1) seenMenuLabels.push(lbl);
        }

        const immediate = parseUsageFromDialogOrBars() || parseUsageText(document.body ? document.body.innerText : '');
        if (immediate) return immediate;

        const usagePatterns = [
          /^(?:Usage\s+limits|用量限额|用量限制|使用限额|使用限制)$/i,
          /Usage\s+limits|用量限额|用量限制|使用限额|使用限制/i,
          /用量上限|使用量|用量|额度/
        ];
        let clickedUsage = clickByText(usagePatterns, overlayRoot, true) || clickByText(usagePatterns, document, true);
        await sleep(1400);

        for (let attempt = 0; attempt < 12; attempt++) {
          const parsed = parseUsageFromDialogOrBars() || parseUsageText(document.body ? document.body.innerText : '');
          if (parsed) return parsed;
          if (attempt === 3 && !hasVisibleDialog()) {
            clickSettingsButton();
            await sleep(700);
            const retryClick = clickByText(usagePatterns, document.querySelector('.cdk-overlay-container') || document, false);
            if (retryClick) clickedUsage = retryClick;
          }
          await sleep(500);
        }

        let afterSnippet = '';
        for (const d of document.querySelectorAll('[role="dialog"], mat-dialog-container, .cdk-overlay-pane')) {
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
        return { currentPct: null, currentReset: '', weeklyPct: null, weeklyReset: '', rawSnippet: '', note: '未解析到官方用量数值' + diag };
      }
    });

    const out = (results && results[0] && results[0].result) || {};
    out.fetchedAt = new Date().toISOString();
    return out;
  }

  async function _scrapeOfficialUsageImpl() {
    const activeTab = await W.findGeminiTab(false);
    if (activeTab && activeTab.id) {
      try {
        const quick = await W.sendTabMessage(activeTab.id, { type: 'BRIDGE_SCRAPE_USAGE_INLINE' });
        if (quick && quick.ok && quick.found) return quick.usage;
      } catch (e) { /* ignore */ }
    }

    const ensured = await ensureUsageMonitorTab();
    const monTab = ensured.tab;
    const isReuse = !ensured.created;

    if (isReuse && monTab.url && !/^https:\/\/([^/]+\.)?gemini\.google\.com\/(?:u\/\d+\/)?app\/?(?:[?#]|$)/i.test(monTab.url)) {
      try {
        await chrome.tabs.reload(monTab.id);
        await W.waitForTabComplete(monTab.id, 15000);
        await new Promise(function (r) { setTimeout(r, 1000); });
      } catch (e) { /* ignore */ }
    }

    let out = await runUsageScrapeInTab(monTab.id, isReuse);
    if (isReuse && out.currentPct === null && out.weeklyPct === null) {
      try {
        await chrome.tabs.update(monTab.id, { url: USAGE_TAB_URL });
        await W.waitForTabComplete(monTab.id, 18000);
        await new Promise(function (r) { setTimeout(r, 1500); });
        out = await runUsageScrapeInTab(monTab.id, false);
      } catch (e) { /* ignore */ }
    }
    return out;
  }

  function scrapeOfficialUsage() {
    if (inflightUsageScrape) return inflightUsageScrape;
    inflightUsageScrape = _scrapeOfficialUsageImpl().finally(function () {
      inflightUsageScrape = null;
    });
    return inflightUsageScrape;
  }

  W.isUsageMonitorUrl = isUsageMonitorUrl;
  W.isUsageMonitorTab = isUsageMonitorTab;
  W.ensureUsageTabIdLoaded = ensureUsageTabIdLoaded;
  W.getUsageTabId = function () { return usageTabId; };
  W.setUsageTabId = setUsageTabId;
  W.fetchImageAsBase64 = fetchImageAsBase64;
  W.scrapeOfficialUsage = scrapeOfficialUsage;
})(typeof globalThis !== 'undefined' ? globalThis : self);
