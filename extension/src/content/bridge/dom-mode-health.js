/*
 * Gemini Web Local Bridge — Chat/Task mode switcher, page health checks, and DOM inspection.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function findChatModeButtons() {
    const out = { chat: null, task: null };
    const candidates = document.querySelectorAll(
      'button, a, label, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], [tabindex="0"], span, div'
    );
    for (const el of candidates) {
      if (!D.isVisible(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 20 || r.width > 220 || r.height < 16 || r.height > 76) continue;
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
    return out;
  }

  function getActiveChatMode() {
    const btns = findChatModeButtons();
    if (!btns.chat && !btns.task) return '';
    const isActiveBtn = function (el) {
      if (!el) return false;
      if (el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-pressed') === 'true' || el.getAttribute('aria-checked') === 'true') {
        return true;
      }
      return /(selected|active|checked|mdc-tab--active)/.test(String(el.className || '').toLowerCase());
    };
    if (isActiveBtn(btns.task)) return 'Task';
    if (isActiveBtn(btns.chat)) return 'Chat';
    if (btns.chat && btns.task) {
      const bgChat = window.getComputedStyle(btns.chat).backgroundColor;
      const bgTask = window.getComputedStyle(btns.task).backgroundColor;
      if (bgTask !== bgChat && bgChat === 'rgba(0, 0, 0, 0)') return 'Task';
    }
    return 'Chat';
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
    return { ok: true, chatMode: want === 'task' ? 'Task' : 'Chat' };
  }

  function detectPageHealthIssues() {
    try {
      const host = (location && location.hostname ? String(location.hostname) : '').toLowerCase();
      if (host && host !== 'gemini.google.com') {
        return { healthy: false, reason: 'auth_redirect', detail: location.href || host };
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
    } catch (_e) {
      return { healthy: true, reason: '', detail: '' };
    }
    return { healthy: true, reason: '', detail: '' };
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
      spinning: D.hasActiveToolOrThinkingSpinner(D.getResponseContainers().slice(-1)[0] || null)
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
    detectPageHealthIssues: detectPageHealthIssues,
    inspectDom: inspectDom
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
