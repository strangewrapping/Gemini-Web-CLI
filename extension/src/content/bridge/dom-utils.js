/*
 * Gemini Web Local Bridge — Core DOM utilities, editor discovery, spinners, and page errors.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};
  D.state = D.state || {
    activeTurn: null,
    lastQuotaBannerText: '',
    currentPermissionMode: 'ask'
  };

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function normText(s) {
    return String(s || '').replace(/\s+/g, ' ').trim();
  }

  function isCssVisible(el) {
    if (!el || !el.isConnected) return false;
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const style = window.getComputedStyle(cur);
      if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0' ||
          cur.hidden || cur.getAttribute('aria-hidden') === 'true') {
        return false;
      }
    }
    return true;
  }

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function isReallyVisible(el) {
    if (!el || !el.isConnected) return false;
    if (!isCssVisible(el)) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function sendBridgeEvent(event) {
    try {
      const p = chrome.runtime.sendMessage({ type: 'BRIDGE_EVENT', event: event });
      if (p && typeof p.catch === 'function') p.catch(function () {});
    } catch (e) { /* ignore */ }
  }

  function _recordClickAudit(el) {
    try {
      const log = root.__GWB_CLICK_LOG__ = root.__GWB_CLICK_LOG__ || [];
      log.push({
        ts: Date.now(),
        tag: (el && el.tagName) ? el.tagName.toLowerCase() : '',
        cls: String((el && el.className) || '').slice(0, 50),
        aria: normText((el && el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('data-testid') || el.getAttribute('data-test-id'))) || '').slice(0, 60),
        txt: normText((el && (el.innerText || el.textContent)) || '').slice(0, 40)
      });
      if (log.length > 25) log.shift();
    } catch (e) {}
  }

  function dispatchRealClick(el) {
    if (!el) return;
    _recordClickAudit(el);
    try {
      const rect = el.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const base = {
        bubbles: true,
        cancelable: true,
        composed: true,
        view: window,
        clientX: cx,
        clientY: cy,
        button: 0,
        buttons: 1
      };
      try { el.dispatchEvent(new PointerEvent('pointerdown', Object.assign({}, base, { pointerType: 'mouse', isPrimary: true }))); } catch (e) {}
      try { el.dispatchEvent(new MouseEvent('mousedown', base)); } catch (e) {}
      try { el.dispatchEvent(new PointerEvent('pointerup', Object.assign({}, base, { pointerType: 'mouse', isPrimary: true, buttons: 0 }))); } catch (e) {}
      try { el.dispatchEvent(new MouseEvent('mouseup', Object.assign({}, base, { buttons: 0 }))); } catch (e) {}
      el.click();
    } catch (e) {
      try { el.click(); } catch (e2) {}
    }
  }

  function findEditor() {
    const selectors = [
      'rich-textarea div.ql-editor[contenteditable="true"]',
      'div.ql-editor[contenteditable="true"]',
      'rich-textarea [contenteditable="true"]',
      'div[role="textbox"][contenteditable="true"]',
      '[contenteditable="true"][aria-label*="prompt" i]',
      '[contenteditable="true"][aria-label*="Ask" i]',
      '[contenteditable="true"][aria-label*="Gemini" i]',
      '[contenteditable="true"][aria-label*="输入" i]'
    ];
    let cssFallback = null;
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const el of list) {
        if (isVisible(el)) return el;
        if (!cssFallback && isCssVisible(el)) cssFallback = el;
      }
    }
    return cssFallback;
  }

  function isStopButtonElement(el) {
    if (!el || !isCssVisible(el)) return false;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') return false;
    const aria = normText(el.getAttribute('aria-label') || el.getAttribute('mattooltip') || '').toLowerCase();
    if (/(^|\b)(stop|cancel)(\s*(response|generating|task))?(\b|$)|停止(生成|回答|任务)?|取消任务/.test(aria)) return true;
    const stopIcons = el.querySelectorAll(
      '.stop-icon, mat-icon[fonticon="stop"], mat-icon[data-mat-icon-name="stop"], mat-icon[fonticon="stop_circle"], mat-icon[data-mat-icon-name="stop_circle"]'
    );
    for (const ic of stopIcons) {
      if (isCssVisible(ic)) return true;
    }
    return false;
  }

  function findSendButton() {
    const selectors = [
      'button.send-button',
      'button[aria-label*="Send message" i]',
      'button[aria-label="Send" i]',
      'button[aria-label*="发送"]',
      'button[mattooltip*="Send" i]',
      'button[data-test-id="send-button"]',
      '.send-button-container button'
    ];
    let cssFallback = null;
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const btn of list) {
        if (isStopButtonElement(btn)) continue;
        if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        if (isVisible(btn)) return btn;
        if (!cssFallback && isCssVisible(btn)) cssFallback = btn;
      }
    }
    return cssFallback;
  }

  function isStopButtonVisible() {
    const candidates = document.querySelectorAll(
      'button[aria-label*="Stop" i], button[aria-label*="Cancel" i], button[aria-label*="停止"], button[aria-label*="取消"], button.stop, .stop-icon, mat-icon[fonticon="stop"], button.send-button, [data-test-id="stop-button"]'
    );
    for (const el of candidates) {
      if (!isCssVisible(el)) continue;
      if (isStopButtonElement(el)) return true;
    }
    return false;
  }

  function _dedupeOutermostNodes(nodes) {
    const arr = Array.from(nodes || []);
    if (arr.length <= 1) return arr;
    return arr.filter(function (el) {
      return !arr.some(function (other) {
        return other !== el && typeof other.contains === 'function' && other.contains(el);
      });
    });
  }

  function getResponseContainers() {
    const primary = Array.from(document.querySelectorAll('model-response, [data-test-id="model-response"]'));
    if (primary.length) return _dedupeOutermostNodes(primary);
    return _dedupeOutermostNodes(document.querySelectorAll('.response-container, message-content, [data-model-response-turn-id]'));
  }

  function getUserQueryContainers() {
    const primary = Array.from(document.querySelectorAll('user-query'));
    if (primary.length) return _dedupeOutermostNodes(primary);
    return _dedupeOutermostNodes(document.querySelectorAll('.user-query-container, [data-test-id="user-query"]'));
  }

  function countExistingUserTurns() {
    return getUserQueryContainers().length;
  }

  function estimateDomContext() {
    const userNodes = getUserQueryContainers();
    const respNodes = getResponseContainers();
    let inChars = 0;
    let outChars = 0;
    for (const u of userNodes) {
      inChars += String(u.innerText || u.textContent || '').trim().length;
    }
    for (const r of respNodes) {
      outChars += String(r.innerText || r.textContent || '').trim().length;
    }
    const toolCards = document.querySelectorAll('tool-call-card, remy-confirmation-card-v2').length;
    const turns = Math.max(userNodes.length, respNodes.length);
    const estInTokens = inChars > 0 ? Math.max(1, Math.round(inChars / 2.2)) : (turns > 0 ? turns * 200 : 0);
    const estOutTokens = outChars > 0 ? Math.max(1, Math.round(outChars / 2.2)) : (turns > 0 ? turns * 600 : 0);
    return {
      turns: turns,
      userTurns: userNodes.length,
      toolCards: toolCards,
      estInTokens: estInTokens,
      estOutTokens: estOutTokens
    };
  }

  function hasResponseFinishedActionBar(container) {
    if (!container || !container.querySelectorAll) return false;
    const sels = [
      'message-actions button',
      'thumb-up-button button',
      'thumb-down-button button',
      'copy-button button',
      '[data-testid="chat-response-action-bar"] button',
      'button[aria-label*="Good response" i]',
      'button[aria-label*="Bad response" i]',
      'button[aria-label*="很棒的回答"]',
      'button[aria-label*="回答有待改进"]',
      'button[aria-label*="复制回复"]',
      'button[aria-label*="Copy response" i]'
    ].join(', ');
    for (const btn of container.querySelectorAll(sels)) {
      if (btn.closest && btn.closest('code-block, pre, model-thoughts')) continue;
      if (isCssVisible(btn)) return true;
    }
    return false;
  }

  function dismissImageLightboxIfOpen() {
    try {
      const overlays = document.querySelectorAll(
        'image-viewer, media-viewer, file-preview-overlay, [class*="image-viewer"], [class*="media-viewer"], [class*="lightbox"], .cdk-overlay-pane [role="dialog"], [role="dialog"]'
      );
      for (const ov of overlays) {
        if (!isCssVisible(ov)) continue;
        if (ov.querySelector('remy-confirmation-card-v2, button[data-testid="confirmation-primary-button-0"]')) continue;
        const hasBigImg = Array.from(ov.querySelectorAll('img')).some(function (im) {
          const s = String(im.currentSrc || im.src || '');
          return !!(s && /^(?:blob:|data:image\/|https:\/\/)/i.test(s) && s.indexOf('favicon') === -1 && s.indexOf('avatar') === -1);
        });
        if (!hasBigImg) continue;
        const backBtn = ov.querySelector(
          'button[aria-label*="Back" i], button[aria-label*="Close" i], button[aria-label*="返回"], button[aria-label*="关闭"], button mat-icon[fonticon="arrow_back"], button mat-icon[data-mat-icon-name="arrow_back"], button mat-icon[fonticon="close"]'
        );
        const clickEl = backBtn ? (backBtn.closest('button') || backBtn) : null;
        if (clickEl && isCssVisible(clickEl)) {
          dispatchRealClick(clickEl);
        } else {
          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
        }
        return true;
      }
      // Fallback: full-screen back-arrow header bar with filename like up_clip_... / .png / .jpg
      const backIcons = document.querySelectorAll(
        'button mat-icon[fonticon="arrow_back"], button mat-icon[data-mat-icon-name="arrow_back"], button[aria-label*="关闭预览"], button[aria-label*="退出全屏"]'
      );
      for (const ic of backIcons) {
        const btn = ic.closest ? ic.closest('button') : ic;
        if (!btn || !isCssVisible(btn)) continue;
        if (btn.closest('nav, aside, bard-sidenav, input-container, model-response, user-query')) continue;
        const headerBox = btn.parentElement && btn.parentElement.parentElement;
        const hTxt = normText((headerBox && headerBox.textContent) || '');
        if (/(?:up_clip_|\.(?:png|jpe?g|webp|gif)\b)/i.test(hTxt)) {
          dispatchRealClick(btn);
          return true;
        }
      }
    } catch (e) {}
    return false;
  }

  function scrollResponseFooterIntoView(container) {
    if (!container) return false;
    let scrolled = false;
    try {
      let cur = container.parentElement;
      while (cur && cur !== document.body && cur !== document.documentElement) {
        const sh = Number(cur.scrollHeight) || 0;
        const ch = Number(cur.clientHeight) || 0;
        const st = Number(cur.scrollTop) || 0;
        if (sh > ch + 20 && st < sh - ch - 4) {
          cur.scrollTop = sh;
          scrolled = true;
        }
        cur = cur.parentElement;
      }
      if (!scrolled && typeof document !== 'undefined' && document.querySelectorAll) {
        for (const sc of document.querySelectorAll('infinite-scroller, [data-test-id="chat-history-container"], .chat-history-scroll-container')) {
          const sh = Number(sc.scrollHeight) || 0;
          const ch = Number(sc.clientHeight) || 0;
          const st = Number(sc.scrollTop) || 0;
          if (sh > ch + 20 && st < sh - ch - 4) {
            sc.scrollTop = sh;
            scrolled = true;
          }
        }
      }
      if (typeof container.scrollIntoView === 'function') {
        try {
          container.scrollIntoView({ block: 'end', behavior: 'instant' });
        } catch (e) {
          container.scrollIntoView(false);
        }
        scrolled = true;
      }
    } catch (e) {}
    return scrolled;
  }

  function hasActiveToolOrThinkingSpinner(container) {
    if (D.getVisibleConfirmationCards && D.getVisibleConfirmationCards().length > 0) return true;
    const rootEl = container || document;
    const spinners = rootEl.querySelectorAll(
      'mat-progress-bar, mat-progress-spinner, [role="progressbar"], .loading-indicator, .tool-loading, .image-loader, .shimmer, [aria-busy="true"], lottie-player, dotlottie-player, [class*="thinking-spinner"], [class*="loading-dots"], [class*="typing-indicator"]'
    );
    for (const sp of spinners) {
      if (!isCssVisible(sp)) continue;
      if (container && !container.contains(sp)) continue;
      return true;
    }
    if (container && !hasResponseFinishedActionBar(container)) {
      const stopNow = isStopButtonVisible();
      const chips = container.querySelectorAll(
        'tool-call-card, .tool-call-status, .thinking-indicator, thinking-overlay, model-thoughts[aria-busy="true"], [class*="thought-status"], [class*="thinking-header"]'
      );
      for (const ch of chips) {
        if (!isCssVisible(ch)) continue;
        const txt = normText(ch.textContent).toLowerCase();
        if (/(?:已完成|completed|finished|done)/i.test(txt)) continue;
        // When Stop button is already gone, completed thought headers often contain words like
        // "checking" / "verifying" / "analyzing" and must NOT freeze completion for 120s.
        if (!stopNow) {
          if (/(?:正在运行|正在调用|思考中|正在分析|running\.\.\.|calling\.\.\.|executing\.\.\.)/.test(txt)) {
            return true;
          }
          continue;
        }
        if (/(running|calling|executing|searching|loading|thinking|analyzing|designing|verifying|checking|assembling|troubleshooting|正在运行|正在调用|思考中|正在分析)/.test(txt)) {
          return true;
        }
      }
    }
    return false;
  }

  function emitQuotaNoticeIfNew(text) {
    const cleaned = normText(text);
    if (!cleaned || cleaned === D.state.lastQuotaBannerText) return;
    D.state.lastQuotaBannerText = cleaned;
    const resetMatch = cleaned.match(/(?:until|after|at|重置时间|恢复时间)\s*([^.。\n]{2,40})/i);
    sendBridgeEvent({
      type: 'QUOTA_NOTICE',
      message: cleaned,
      resetAt: resetMatch ? normText(resetMatch[1]) : ''
    });
  }

  function detectComposerOrPageError(container) {
    const explicitErrNodes = document.querySelectorAll(
      '.error-message, .rate-limit-banner, .quota-banner, message-error'
    );
    const genericAlertNodes = document.querySelectorAll(
      '.mat-mdc-snack-bar-label, .mat-mdc-snack-bar-container, snack-bar-container, [role="alert"], [role="alertdialog"]'
    );
    const excludedAncestor = 'model-response, user-query, message-content, .response-container, [data-model-response-turn-id], [data-message-author-role], [role="dialog"], [role="menu"], [role="listbox"]';
    const candidates = [];
    for (const el of explicitErrNodes) candidates.push({ el: el, explicit: true });
    for (const el of genericAlertNodes) candidates.push({ el: el, explicit: false });
    for (const item of candidates) {
      const el = item.el;
      if (!isVisible(el)) continue;
      if (!item.explicit && el.closest && el.closest(excludedAncestor)) continue;
      const txt = normText(el.textContent);
      if (!txt || txt.length < 3) continue;
      const lower = txt.toLowerCase();
      if (/(context\s*length|conversation.*too\s*long|token\s*limit|对话过长|上下文已满|超出长度)/.test(lower)) {
        return { code: 'context_limit', error: txt };
      }
      if (/(limit\s*reached|reached\s*your\s*limit|try\s*again\s*(at|after|later)|quota|usage\s*limit|达到上限|限额)/.test(lower)) {
        emitQuotaNoticeIfNew(txt);
        return { code: 'quota_limit', error: txt };
      }
      if (/(something\s*went\s*wrong|unable\s*to\s*process|unable\s*to\s*connect|network\s*error|couldn't\s*load|failed\s*to\s*load|出了点问题|出错|无法处理|无法连接|网络错误|加载失败|请求失败|发生错误|已离线)/.test(lower)) {
        return { code: 'upstream_error', error: txt };
      }
    }
    if (container) {
      const errInResp = container.querySelector('message-error, .error-message, .error-container, [data-test-id="error-message"]');
      if (errInResp && isVisible(errInResp)) {
        const txt = normText(errInResp.textContent);
        if (txt) return { code: 'upstream_error', error: txt };
      }
    }
    return null;
  }

  Object.assign(D, {
    sleep: sleep,
    normText: normText,
    isCssVisible: isCssVisible,
    isVisible: isVisible,
    isReallyVisible: isReallyVisible,
    sendBridgeEvent: sendBridgeEvent,
    dispatchRealClick: dispatchRealClick,
    findEditor: findEditor,
    findSendButton: findSendButton,
    isStopButtonElement: isStopButtonElement,
    isStopButtonVisible: isStopButtonVisible,
    getResponseContainers: getResponseContainers,
    getUserQueryContainers: getUserQueryContainers,
    countExistingUserTurns: countExistingUserTurns,
    estimateDomContext: estimateDomContext,
    hasResponseFinishedActionBar: hasResponseFinishedActionBar,
    scrollResponseFooterIntoView: scrollResponseFooterIntoView,
    dismissImageLightboxIfOpen: dismissImageLightboxIfOpen,
    hasActiveToolOrThinkingSpinner: hasActiveToolOrThinkingSpinner,
    detectComposerOrPageError: detectComposerOrPageError
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
