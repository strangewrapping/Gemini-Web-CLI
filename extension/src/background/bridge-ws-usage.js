/*
 * Gemini Web Local Bridge — Service Worker image fetcher and official usage-limits scraper.
 */
(function (root) {
  'use strict';

  const W = root.__GWB_WS__ = root.__GWB_WS__ || {};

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

  async function scrapeOfficialUsage() {
    const activeTab = await W.findGeminiTab(false);
    if (activeTab && activeTab.id) {
      try {
        const quick = await W.sendTabMessage(activeTab.id, { type: 'BRIDGE_SCRAPE_USAGE_INLINE' });
        if (quick && quick.ok && quick.found) return quick.usage;
      } catch (e) { /* ignore */ }
    }

    let tempTab = null;
    try {
      tempTab = await chrome.tabs.create({ url: 'https://gemini.google.com/app', active: false });
      await W.waitForTabComplete(tempTab.id, 18000);
      await new Promise(function (r) { setTimeout(r, 1800); });

      const results = await chrome.scripting.executeScript({
        target: { tabId: tempTab.id },
        func: async function () {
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

          let openedSettings = false;
          for (let w = 0; w < 8 && !openedSettings; w++) {
            openedSettings = clickSettingsButton();
            if (!openedSettings && w === 2) clickByText([/Main\s+menu/i, /Expand\s+menu/i, /主菜单/, /展开菜单/], document, true);
            if (!openedSettings) await sleep(600);
          }
          await sleep(1000);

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
          await sleep(1600);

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
    } finally {
      if (tempTab && tempTab.id) {
        try { await chrome.tabs.remove(tempTab.id); } catch (e) { /* ignore */ }
      }
    }
  }

  W.fetchImageAsBase64 = fetchImageAsBase64;
  W.scrapeOfficialUsage = scrapeOfficialUsage;
})(typeof globalThis !== 'undefined' ? globalThis : self);
