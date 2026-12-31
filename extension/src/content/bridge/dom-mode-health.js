/*
 * Gemini Web Local Bridge — Chat/Task mode switcher, page health checks, and DOM inspection.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};
  const PAGE_BOOT_TS = Date.now();
  let seenSidebarConvOnce = false;
  let lastHealthSig = '';

  function findChatModeButtons() {
    const out = { chat: null, task: null };
    const excludedContainer = 'nav, aside, bard-sidenav, [role="navigation"], model-response, user-query, message-content, .response-container, [data-model-response-turn-id]';
    const candidates = document.querySelectorAll(
      'button, a, label, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], [tabindex="0"], span, div'
    );
    const scan = function (allowHiddenRect) {
      for (const el of candidates) {
        if (allowHiddenRect) {
          if (!D.isCssVisible(el)) continue;
        } else if (!D.isVisible(el)) {
          continue;
        }
        if (el.closest && el.closest(excludedContainer)) continue;
        const anchor = el.tagName === 'A' ? el : (el.closest ? el.closest('a[href]') : null);
        if (anchor) {
          const href = String(anchor.getAttribute('href') || '');
          if (/\/(?:u\/\d+\/)?app\/[a-zA-Z0-9_-]{6,}/i.test(href)) continue;
        }
        const r = el.getBoundingClientRect ? el.getBoundingClientRect() : { width: 0, height: 0 };
        const isZeroRect = r.width === 0 && r.height === 0;
        if (allowHiddenRect) {
          if (!isZeroRect && (r.width < 20 || r.width > 220 || r.height < 16 || r.height > 76)) continue;
          if (el.children && el.children.length > 4) continue;
        } else if (r.width < 20 || r.width > 220 || r.height < 16 || r.height > 76) {
          continue;
        }
        const clone = el.cloneNode(true);
        if (clone.querySelectorAll) {
          clone.querySelectorAll('mat-icon, svg, .mat-icon').forEach(function (n) { n.remove(); });
        }
        const rawTxt = D.normText(clone.textContent).toLowerCase();
        if (rawTxt !== 'chat' && rawTxt !== 'task' && rawTxt !== '对话' && rawTxt !== '聊天' && rawTxt !== '任务') {
          continue;
        }
        const clickTarget = el.closest('button, a, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], label') || el;
        if ((rawTxt === 'chat' || rawTxt === '对话' || rawTxt === '聊天') && !out.chat) {
          out.chat = clickTarget;
        } else if ((rawTxt === 'task' || rawTxt === '任务') && !out.task) {
          out.task = clickTarget;
        }
        if (out.chat && out.task) break;
      }
    };
    scan(false);
    if (!out.chat || !out.task) scan(true);
    return out;
  }

  function getActiveChatMode() {
    const btns = findChatModeButtons();
    if (!btns.chat && !btns.task) return '';
    const hasActiveSignal = function (node) {
      if (!node || !node.getAttribute) return false;
      if (node.getAttribute('aria-selected') === 'true' ||
          node.getAttribute('aria-pressed') === 'true' ||
          node.getAttribute('aria-checked') === 'true' ||
          node.getAttribute('aria-current') === 'true' ||
          node.getAttribute('aria-current') === 'page' ||
          node.getAttribute('data-selected') === 'true' ||
          node.getAttribute('data-active') === 'true') {
        return true;
      }
      return /(selected|active|checked|mdc-tab--active|mat-button-toggle-checked)/.test(String(node.className || '').toLowerCase());
    };
    const isActiveBtn = function (el) {
      if (!el) return false;
      if (hasActiveSignal(el)) return true;
      const host = el.closest ? el.closest('mat-button-toggle, [role="tab"], [role="radio"], button') : null;
      if (host && host !== el && hasActiveSignal(host)) return true;
      if (el.querySelectorAll) {
        for (const child of el.querySelectorAll('button, [role="tab"], [role="radio"]')) {
          if (hasActiveSignal(child)) return true;
        }
      }
      return false;
    };
    if (isActiveBtn(btns.task)) return 'Task';
    if (isActiveBtn(btns.chat)) return 'Chat';
    if (btns.chat && btns.task) {
      const bgChat = window.getComputedStyle(btns.chat).backgroundColor;
      const bgTask = window.getComputedStyle(btns.task).backgroundColor;
      if (bgTask !== bgChat) {
        if (bgChat === 'rgba(0, 0, 0, 0)') return 'Task';
        if (bgTask === 'rgba(0, 0, 0, 0)') return 'Chat';
      }
    }
    return '';
  }

  async function switchChatMode(target) {
    const want = String(target || '').toLowerCase();
    let btns = findChatModeButtons();
    let el = want === 'task' ? btns.task : btns.chat;
    if (!el && location.pathname !== '/app') {
      await D.openNewChat(true);
    }
    if (!el) {
      const deadline = Date.now() + 4000;
      while (Date.now() < deadline) {
        await D.sleep(200);
        btns = findChatModeButtons();
        el = want === 'task' ? btns.task : btns.chat;
        if (el) break;
      }
    }
    if (!el) {
      return {
        ok: false,
        needsNavigateToApp: location.pathname !== '/app',
        chatMode: getActiveChatMode(),
        error: 'Chat/Task toggle button not found on page.'
      };
    }
    D.dispatchRealClick(el);
    await D.sleep(350);
    return { ok: true, chatMode: getActiveChatMode() || (want === 'task' ? 'Task' : 'Chat') };
  }

  function inspectSidebarHealth(opts) {
    try {
      const now = (opts && typeof opts.now === 'number') ? opts.now : Date.now();
      const graceMs = (opts && typeof opts.graceMs === 'number') ? opts.graceMs : 8000;
      if (now - PAGE_BOOT_TS < graceMs) return { healthy: true, reason: '', detail: '' };
      if (D.state && D.state.activeTurn && !D.state.activeTurn.cancelled) return { healthy: true, reason: '', detail: '' };

      const sidenav = document.querySelector('bard-sidenav, side-navigation-v2, nav[aria-label], aside');
      if (!sidenav || !D.isCssVisible(sidenav)) return { healthy: true, reason: '', detail: '' };
      const ariaExp = sidenav.getAttribute && sidenav.getAttribute('aria-expanded');
      if (ariaExp === 'false') return { healthy: true, reason: '', detail: '' };
      const cls = String(sidenav.className || '').toLowerCase();
      if (/(?:collapsed|closed|mini-nav|rail-only)/.test(cls)) return { healthy: true, reason: '', detail: '' };

      const convItems = sidenav.querySelectorAll('a[href*="/app/"], [data-test-id="conversation"], .conversation, .conversation-item');
      let visibleConvs = 0;
      for (const c of convItems) {
        if (D.isCssVisible(c)) visibleConvs += 1;
      }
      if (visibleConvs > 0) {
        seenSidebarConvOnce = true;
        return { healthy: true, reason: '', detail: '' };
      }

      // Skip while sidebar is actively loading or when the Recent/Chats section itself is collapsed
      for (const sp of sidenav.querySelectorAll('mat-progress-spinner, mat-progress-bar, [role="progressbar"], .shimmer, [aria-busy="true"]')) {
        if (D.isCssVisible(sp)) return { healthy: true, reason: '', detail: '' };
      }
      for (const secToggle of sidenav.querySelectorAll('button[aria-expanded="false"], [role="button"][aria-expanded="false"]')) {
        const lbl = D.normText(secToggle.textContent || secToggle.getAttribute('aria-label') || '');
        if (/(?:recent|chats|conversations|最近|对话|全部|历史)/i.test(lbl)) {
          return { healthy: true, reason: '', detail: '' };
        }
      }

      const navTxt = D.normText(sidenav.innerText || sidenav.textContent || '');
      if (/(?:couldn't load|failed to load|unable to load|network error|try again|加载失败|无法加载|网络错误|请重试)/i.test(navTxt)) {
        return { healthy: false, reason: 'sidebar_disconnected', detail: navTxt.slice(0, 120) };
      }
      if (seenSidebarConvOnce && D.findEditor && D.findEditor()) {
        return { healthy: false, reason: 'sidebar_disconnected', detail: 'Sidebar conversation list became empty while composer remained mounted.' };
      }
    } catch (_e) {
      return { healthy: true, reason: '', detail: '' };
    }
    return { healthy: true, reason: '', detail: '' };
  }

  function detectPageHealthIssues(opts) {
    try {
      const host = (location && location.hostname ? String(location.hostname) : '').toLowerCase();
      if (host && host !== 'gemini.google.com') {
        return { healthy: false, reason: 'auth_redirect', detail: location.href || host };
      }
      const pathname = (location && location.pathname ? String(location.pathname) : '');
      if (host === 'gemini.google.com' && pathname && !/^\/(?:u\/\d+\/)?(?:app|gem)(?:\/|$)/i.test(pathname)) {
        return { healthy: false, reason: 'not_on_app_page', detail: location.href || pathname };
      }
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        return { healthy: false, reason: 'browser_offline', detail: 'navigator.onLine is false' };
      }
      const authLinks = document.querySelectorAll(
        'a[href*="accounts.google.com/ServiceLogin"], a[href*="accounts.google.com/v3/signin"]'
      );
      for (const a of authLinks) {
        if (!D.isReallyVisible(a)) continue;
        if (a.closest('model-response, user-query, message-content, .cdk-overlay-container, [role="dialog"]')) continue;
        const r = a.getBoundingClientRect();
        if (r.width < 40 || r.height < 16) continue;
        return { healthy: false, reason: 'signed_out', detail: D.normText(a.innerText || a.textContent).slice(0, 80) || 'ServiceLogin link visible' };
      }
      const signedOutRe = /^(?:sign in to save your activity|登录即可保存活动记录)$/i;
      for (const nav of document.querySelectorAll('nav, aside, bard-sidenav, [role="navigation"]')) {
        for (const el of nav.querySelectorAll('a, button, span, div')) {
          if (el.children.length > 1) continue;
          const raw = el.textContent;
          if (!raw || raw.length > 80) continue;
          const txt = D.normText(raw);
          if (!txt || txt.length > 48 || !signedOutRe.test(txt)) continue;
          if (el.closest('model-response, user-query, message-content, .response-container, .cdk-overlay-container, [role="dialog"]')) continue;
          if (D.isReallyVisible(el)) return { healthy: false, reason: 'signed_out', detail: txt };
        }
      }
      const errRe = /(?:network error|something went wrong|unable to connect|you(?:'re| are) offline|session expired|sign in again|couldn't load|failed to load|网络错误|出了点问题|无法连接|已离线|会话已过期|请重新登录|登录已过期|网络连接已断开|连接中断)/i;
      const excludedErrAncestor = 'model-response, user-query, message-content, .response-container, [data-model-response-turn-id], [data-message-author-role], .cdk-overlay-container, [role="dialog"], [role="listbox"], [role="menu"]';
      const scanPageLevelErrors = function (selector) {
        for (const el of document.querySelectorAll(selector)) {
          if (!D.isReallyVisible(el)) continue;
          if (el.closest(excludedErrAncestor)) continue;
          const txt = D.normText(el.innerText || el.textContent).slice(0, 200);
          if (txt && errRe.test(txt)) return { healthy: false, reason: 'page_error', detail: txt.slice(0, 120) };
        }
        return null;
      };
      const explicitHit = scanPageLevelErrors('message-error, .error-container, [data-test-id="error-message"], .error-message, .rate-limit-banner, .quota-banner');
      if (explicitHit) return explicitHit;
      const alertHit = scanPageLevelErrors('[role="alert"], [role="alertdialog"], .mat-mdc-snack-bar-label, .mat-mdc-snack-bar-container, snack-bar-container');
      if (alertHit) return alertHit;
      const sideHealth = inspectSidebarHealth(opts);
      if (sideHealth && !sideHealth.healthy) return sideHealth;
    } catch (_e) {
      return { healthy: true, reason: '', detail: '' };
    }
    return { healthy: true, reason: '', detail: '' };
  }

  function checkAndPushHealthChange() {
    if (/#gwb_usage_monitor\b/i.test(String((typeof location !== 'undefined' && location.href) || '')) || root.__GWB_USAGE_MONITOR_TAB__) {
      return;
    }
    const h = detectPageHealthIssues();
    const sig = (h.healthy ? '1' : '0') + '|' + (h.reason || '') + '|' + (h.detail || '').slice(0, 60);
    if (!lastHealthSig) {
      lastHealthSig = sig;
      return;
    }
    if (sig !== lastHealthSig) {
      lastHealthSig = sig;
      if (typeof D.sendBridgeEvent === 'function') {
        D.sendBridgeEvent({
          type: 'HEALTH_CHANGED',
          url: (typeof location !== 'undefined' && location.href) || '',
          editorReady: !!(D.findEditor && D.findEditor()),
          pageHealthy: !!h.healthy,
          pageIssue: h.reason || '',
          pageIssueDetail: h.detail || ''
        });
      }
    }
  }

  if (typeof setInterval === 'function' && typeof document !== 'undefined') {
    const _ht = setInterval(checkAndPushHealthChange, 15000);
    if (_ht && typeof _ht.unref === 'function') _ht.unref();
  }

  async function inspectDom(action) {
    const ed = D.findEditor();
    const picker = D.findModelPickerButton();
    const modeBtns = findChatModeButtons();
    const health = detectPageHealthIssues();
    const info = {
      url: location.href,
      editorFound: !!ed,
      pageHealthy: health.healthy,
      pageIssue: health.reason,
      pageIssueDetail: health.detail,
      editorTag: ed ? (ed.tagName + '.' + ed.className) : null,
      modelPickerText: D.getActiveModelLabel(),
      modelPickerTag: picker ? (picker.tagName + '.' + picker.className) : null,
      chatMode: getActiveChatMode(),
      hasChatBtn: !!modeBtns.chat,
      hasTaskBtn: !!modeBtns.task,
      responseCount: D.getResponseContainers().length,
      userTurnCount: D.countExistingUserTurns(),
      stopVisible: D.isStopButtonVisible(),
      activeCards: D.getVisibleConfirmationCards().length,
      spinning: D.hasActiveToolOrThinkingSpinner(D.getResponseContainers().slice(-1)[0] || null),
      recentClicks: (root.__GWB_CLICK_LOG__ || []).slice(-15)
    };
    if (action === 'response') {
      const resps = D.getResponseContainers();
      const last = resps.length ? resps[resps.length - 1] : null;
      info.extractedThought = last ? D.extractThinkingText(last).slice(0, 600) : '';
      info.extractedMarkdown = last ? D.extractResponseMarkdown(last).slice(0, 600) : '';
      info.lastRespTags = last
        ? Array.from(last.querySelectorAll('*'))
            .map(function (el) { return el.tagName.toLowerCase(); })
            .filter(function (t, i, a) { return t.indexOf('-') !== -1 && a.indexOf(t) === i; })
            .slice(0, 40)
        : [];
    }
    if (action === 'mode_probe') {
      const seen = [];
      for (const el of document.querySelectorAll('button, a, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], [tabindex="0"]')) {
        if (!D.isVisible(el)) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 16 || r.height < 16 || r.width > 320 || r.height > 90) continue;
        const txt = D.normText(el.innerText || el.textContent).slice(0, 60);
        const aria = D.normText(el.getAttribute('aria-label') || el.getAttribute('mattooltip') || '').slice(0, 60);
        if (!txt && !aria) continue;
        seen.push({ tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '', txt: txt, aria: aria, w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left), y: Math.round(r.top) });
        if (seen.length >= 60) break;
      }
      info.visibleButtons = seen;
    }
    if (action === 'composer' && ed) {
      const area = (ed.closest && (ed.closest('input-container') || ed.closest('input-area-v2, .input-area-container, form'))) || ed.parentElement;
      const customTags = area
        ? Array.from(area.querySelectorAll('*'))
            .map(function (el) { return el.tagName.toLowerCase(); })
            .filter(function (t, i, a) { return t.indexOf('-') !== -1 && a.indexOf(t) === i; })
            .slice(0, 40)
        : [];
      const imgs = area
        ? Array.from(area.querySelectorAll('img')).slice(0, 12).map(function (im) {
            return {
              srcHead: String(im.currentSrc || im.src || '').slice(0, 48),
              cls: String(im.className || '').slice(0, 60),
              parent: im.parentElement ? im.parentElement.tagName.toLowerCase() + '.' + String(im.parentElement.className || '').slice(0, 40) : '',
              vis: D.isVisible(im),
              cssVis: D.isCssVisible(im)
            };
          })
        : [];
      const btns = area
        ? Array.from(area.querySelectorAll('button')).slice(0, 20).map(function (b) {
            return { aria: String(b.getAttribute('aria-label') || '').slice(0, 60), cls: String(b.className || '').slice(0, 40), cssVis: D.isCssVisible(b) };
          })
        : [];
      info.composerRoot = area ? (area.tagName.toLowerCase() + '.' + String(area.className || '').slice(0, 60)) : '';
      info.composerCustomTags = customTags;
      info.composerImgs = imgs;
      info.composerBtns = btns;
      info.composerFileInputs = document.querySelectorAll('input[type="file"]').length;
    }
    if (action === 'models' && picker) {
      D.dispatchRealClick(picker);
      await D.sleep(500);
      const overlay = document.querySelector('.cdk-overlay-container');
      info.overlayHtmlSnippet = overlay ? overlay.innerHTML.slice(0, 2500) : '';
      info.overlayText = overlay ? D.normText(overlay.innerText).slice(0, 600) : '';
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
    }
    return info;
  }

  Object.assign(D, {
    findChatModeButtons: findChatModeButtons,
    getActiveChatMode: getActiveChatMode,
    switchChatMode: switchChatMode,
    inspectSidebarHealth: inspectSidebarHealth,
    detectPageHealthIssues: detectPageHealthIssues,
    inspectDom: inspectDom
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
