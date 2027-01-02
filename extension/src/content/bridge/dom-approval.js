/*
 * Gemini Web Local Bridge — Confirmation card detection, tool metadata parsing, and approval clicks.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function getVisibleConfirmationCards(scopeEl) {
    const rootEl = scopeEl || document;
    const cards = rootEl.querySelectorAll('remy-confirmation-card-v2, gem-banner.remy-confirmation-card-v2');
    const visible = [];
    const seen = new Set();
    for (const c of cards) {
      if (!D.isCssVisible(c)) continue;
      // Avoid counting both <remy-confirmation-card-v2> and its inner <gem-banner.remy-confirmation-card-v2>
      if (visible.some(function (existing) { return existing.contains && existing.contains(c); })) continue;
      // Use isCssVisible (not bounding rect) so hidden/background Chrome windows still detect cards.
      const btns = Array.from(c.querySelectorAll('button')).filter(function (b) {
        return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      if (btns.length >= 2) {
        seen.add(c);
        visible.push(c);
      }
    }
    // React/Neon UI confirmation cards: find the tightest card container holding primary + secondary buttons
    const reactPrimaryBtns = rootEl.querySelectorAll('button[data-testid="confirmation-primary-button-0"]');
    for (const btn of reactPrimaryBtns) {
      if (!D.isCssVisible(btn) || btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
      const respScope = btn.closest('[data-test-id="model-response"], model-response') || rootEl;
      if (!respScope) continue;
      const secBtns = Array.from(respScope.querySelectorAll('button[data-testid^="confirmation-secondary-button-"]')).filter(function (b) {
        return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      if (secBtns.length >= 1) {
        let cardBox = btn.parentElement;
        while (cardBox && cardBox !== respScope && !cardBox.contains(secBtns[0])) {
          cardBox = cardBox.parentElement;
        }
        if (cardBox && cardBox.parentElement && cardBox.parentElement !== respScope &&
            cardBox.parentElement.querySelectorAll('button[data-testid="confirmation-primary-button-0"]').length === 1) {
          cardBox = cardBox.parentElement;
        }
        const targetCard = cardBox || respScope;
        if (!seen.has(targetCard)) {
          seen.add(targetCard);
          visible.push(targetCard);
        }
      }
    }
    // Generic fallback: visible confirmation-style button group ("Allow once" / "允许一次" + "Don't allow" / "不允许")
    if (!visible.length) {
      const allBtns = Array.from(rootEl.querySelectorAll('button')).filter(function (b) {
        return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      const allowRe = /^(?:allow\s*once|always\s*allow|允许一次|仅允许一次|仅此次允许|始终允许|总是允许)$/i;
      const denyRe = /^(?:don'?t\s*allow|deny|decline|不允许|拒绝|不同意)$/i;
      for (const ab of allBtns) {
        const aLbl = D.normText(ab.innerText || ab.textContent || ab.getAttribute('aria-label') || '');
        if (!allowRe.test(aLbl)) continue;
        let box = ab.parentElement;
        for (let depth = 0; depth < 4 && box && box !== document.body; depth++) {
          const sibs = Array.from(box.querySelectorAll('button')).filter(function (b) {
            return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
          });
          const hasDeny = sibs.some(function (b) {
            return denyRe.test(D.normText(b.innerText || b.textContent || b.getAttribute('aria-label') || ''));
          });
          if (hasDeny) {
            if (!seen.has(box)) {
              seen.add(box);
              visible.push(box);
            }
            break;
          }
          box = box.parentElement;
        }
      }
    }
    return visible;
  }

  function extractToolCardInfo(cardEl) {
    if (!cardEl) return { appName: 'Local Shell Mcp', toolName: 'MCP Tool', detail: '' };
    const clone = cardEl.cloneNode(true);
    if (clone.querySelectorAll) {
      clone.querySelectorAll('button, mat-icon, svg').forEach(function (n) { n.remove(); });
    }
    const rawLines = String(clone.innerText || clone.textContent || '')
      .split(/\r?\n/)
      .map(function (s) { return D.normText(s); })
      .filter(Boolean);

    let appName = 'Local Shell Mcp';
    let toolName = '';
    const detailLines = [];
    for (const ln of rawLines) {
      if (/^(?:选择允许\s*Gemini|Choose to allow Gemini|查看权限|View permissions|Always allow|Allow once|Don'?t allow|始终允许|允许一次|不允许)/i.test(ln)) {
        continue;
      }
      const mZh = ln.match(/使用[“"']([^”"']+)[”"']/);
      const mEn = ln.match(/use\s+[“"']?([^”"'?\n]{2,60})[”"']?\??/i);
      if (mZh && !toolName) {
        toolName = D.normText(mZh[1]);
        continue;
      }
      if (mEn && !toolName) {
        toolName = D.normText(mEn[1]);
        continue;
      }
      if (/^local\s*shell\s*mcp$/i.test(ln)) {
        appName = ln;
        continue;
      }
      detailLines.push(ln);
    }

    const codeNodes = cardEl.querySelectorAll('pre, code, [data-testid*="confirmation-body"], .tool-call-args');
    for (const cn of codeNodes) {
      const ct = D.normText(cn.innerText || cn.textContent || '');
      if (ct && detailLines.indexOf(ct) === -1) detailLines.push(ct);
    }

    if (!toolName) {
      toolName = detailLines.length ? detailLines[0].slice(0, 48) : 'MCP Tool';
    }
    const detail = D.normText(detailLines.join(' · ')).slice(0, 140);
    return { appName: appName, toolName: toolName, detail: detail };
  }

  function hasCardConfirmButtons(el) {
    if (!el || !el.querySelectorAll) return false;
    if (el.querySelector('button[data-testid="confirmation-primary-button-0"]:not([disabled])')) return true;
    const btns = Array.from(el.querySelectorAll('button, [role="button"]')).filter(function (b) {
      return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
    });
    const confirmRe = /^(?:allow\s*once|always\s*allow|allow|don'?t\s*allow|deny|decline|允许一次|仅允许一次|仅此次允许|始终允许|总是允许|永久允许|不允许|拒绝|不同意)$/i;
    for (const b of btns) {
      const lbl = D.normText(b.innerText || b.textContent || b.getAttribute('aria-label') || '');
      if (lbl && confirmRe.test(lbl)) return true;
    }
    return false;
  }

  function isCardPendingApproval(cardEl, activeCards) {
    if (!cardEl) return false;
    for (let i = 0; i < activeCards.length; i++) {
      const ac = activeCards[i];
      if (ac === cardEl || (cardEl.contains && cardEl.contains(ac)) || (ac.contains && ac.contains(cardEl))) {
        return true;
      }
    }
    return hasCardConfirmButtons(cardEl);
  }

  function resolveConfirmationCard(action) {
    const act = String(action || '').toLowerCase();
    const cards = getVisibleConfirmationCards(document);
    const scope = cards.length ? cards[cards.length - 1] : document;
    const patterns = {
      allow_once: /^(?:allow\s*once|allow|允许一次|仅允许一次|仅此次允许|允许)$/i,
      always_allow: /^(?:always\s*allow|始终允许|总是允许|永久允许)$/i,
      deny: /^(?:don'?t\s*allow|deny|decline|cancel|不允许|拒绝|不同意|取消)$/i
    };
    const re = patterns[act];
    if (!re) return { ok: false, error: 'Invalid approval action: ' + act };
    const btns = scope.querySelectorAll('button, [role="button"]');
    for (const b of btns) {
      if (!D.isCssVisible(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') continue;
      const lbl = D.normText(b.innerText || b.textContent || b.getAttribute('aria-label') || '');
      if (lbl && re.test(lbl)) {
        D.dispatchRealClick(b);
        return { ok: true, action: act, clickedLabel: lbl };
      }
    }
    return { ok: false, error: 'No matching confirmation button visible on page.' };
  }

  let stopCleanupInFlight = null;

  const CANCEL_DIALOG_TITLE_RE = /(?:取消生成回答|取消產生回答|取消当前回答|取消當前回答|停止生成回答|等待当前回答被取消|cancel\s+(?:generating|response|this\s+response|generation)|stop\s+(?:generating|response|this\s+response))/i;
  const CANCEL_CONFIRM_BTN_RE = /^(?:是\s*[，,]\s*取消|是\s*[，,]\s*停止|确认取消|確認取消|确认停止|確認停止|停止生成|yes\s*,\s*(?:cancel|stop)|yes\s+(?:cancel|stop)|cancel\s+response|stop\s+generating|confirm)$/i;
  const CANCEL_DECLINE_BTN_RE = /^(?:不要|否|继续|繼續|保留|返回|no|keep|continue|stay|never\s*mind)$/i;
  const CANCEL_FALLBACK_CONFIRM_RE = /(?:取消|停止|确认|確認|是|cancel|stop|yes|confirm)/i;

  function findCancelGenerationDialog() {
    if (typeof document === 'undefined' || !document.querySelectorAll) return null;
    const dialogs = document.querySelectorAll(
      '[role="dialog"], [role="alertdialog"], mat-dialog-container, .mdc-dialog__container, .cdk-overlay-pane'
    );
    for (const dlg of dialogs) {
      if (!D.isCssVisible(dlg)) continue;
      const txt = D.normText(dlg.innerText || dlg.textContent || '');
      if (!txt || txt.length > 600 || !CANCEL_DIALOG_TITLE_RE.test(txt)) continue;
      const btns = Array.from(dlg.querySelectorAll('button, [role="button"]')).filter(function (b) {
        return D.isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      if (!btns.length) continue;
      return { dialog: dlg, buttons: btns };
    }
    return null;
  }

  function confirmCancelGenerationDialog() {
    const found = findCancelGenerationDialog();
    if (!found) return false;
    let declineCount = 0;
    const nonDeclineBtns = [];
    for (const btn of found.buttons) {
      const label = D.normText(btn.innerText || btn.textContent || btn.getAttribute('aria-label') || '');
      if (!label) continue;
      if (CANCEL_DECLINE_BTN_RE.test(label)) {
        declineCount += 1;
        continue;
      }
      if (CANCEL_CONFIRM_BTN_RE.test(label)) {
        D.dispatchRealClick(btn);
        return true;
      }
      nonDeclineBtns.push({ btn: btn, label: label });
    }
    if (declineCount >= 1 && nonDeclineBtns.length === 1 && CANCEL_FALLBACK_CONFIRM_RE.test(nonDeclineBtns[0].label)) {
      D.dispatchRealClick(nonDeclineBtns[0].btn);
      return true;
    }
    return false;
  }

  function clickStopButtonNow() {
    const candidates = document.querySelectorAll(
      'button[aria-label*="Stop" i], button[aria-label*="Cancel" i], button[aria-label*="停止"], button[aria-label*="取消"], button.stop, button.send-button, [data-test-id="stop-button"]'
    );
    for (const el of candidates) {
      if (D.isStopButtonElement(el)) {
        D.dispatchRealClick(el);
        return true;
      }
    }
    return false;
  }

  async function stopTurnWithApprovalCleanup() {
    if (D.state && D.state.activeTurn) {
      D.state.activeTurn.cancel('Interrupted by user');
    }
    if (stopCleanupInFlight) {
      return await stopCleanupInFlight;
    }
    stopCleanupInFlight = (async function () {
      let deniedCount = 0;
      let clickedStop = false;
      let confirmedCancelDialog = false;

      // 0) If a leftover Task-mode "Cancel response?" dialog is already open, confirm it immediately.
      if (confirmCancelGenerationDialog()) {
        confirmedCancelDialog = true;
        clickedStop = true;
        await D.sleep(220);
      }

      // 1) If Gemini Web is blocked on one or more permission cards, deny them first
      //    so the page does not stay stuck waiting for approval after aborting.
      for (let attempt = 0; attempt < 3; attempt++) {
        const cards = getVisibleConfirmationCards(document);
        if (!cards.length) break;
        const res = resolveConfirmationCard('deny');
        if (!res || !res.ok) break;
        deniedCount += 1;
        await D.sleep(280);
      }

      // 2) After denying (or directly when no card is shown), wait briefly for the Stop button
      //    to appear (Gemini often starts generating a follow-up right after a denial) and click it.
      const stopWaitMs = deniedCount > 0 ? 1800 : 350;
      const stopDeadline = Date.now() + stopWaitMs;
      let lastStopClickAt = 0;
      while (Date.now() <= stopDeadline) {
        if (confirmCancelGenerationDialog()) {
          confirmedCancelDialog = true;
          clickedStop = true;
          await D.sleep(220);
          break;
        }
        if (clickStopButtonNow()) {
          clickedStop = true;
          lastStopClickAt = Date.now();
          break;
        }
        await D.sleep(100);
      }

      // 3) Task mode shows a confirmation modal ("要取消生成回答吗？" / "Cancel response?") after clicking Stop.
      //    Auto-confirm it ("是，取消" / "Yes, cancel") and wait briefly for the Stop button to clear.
      if (clickedStop || confirmedCancelDialog) {
        let retriedStopClick = false;
        const confirmStartedAt = Date.now();
        const confirmDeadline = confirmStartedAt + 5000;
        while (Date.now() <= confirmDeadline) {
          if (confirmCancelGenerationDialog()) {
            confirmedCancelDialog = true;
            await D.sleep(240);
            continue;
          }
          if (getVisibleConfirmationCards(document).length) {
            const extra = resolveConfirmationCard('deny');
            if (extra && extra.ok) deniedCount += 1;
            await D.sleep(200);
            continue;
          }
          const stopStillVisible = !!(D.isStopButtonVisible && D.isStopButtonVisible());
          // Give Task mode >= 320ms after Stop click to mount the confirmation dialog before concluding done.
          const waitedEnoughAfterClick = confirmedCancelDialog || (Date.now() - confirmStartedAt) >= 320;
          if (!stopStillVisible && !findCancelGenerationDialog() && waitedEnoughAfterClick) {
            break;
          }
          if (
            stopStillVisible &&
            !confirmedCancelDialog &&
            !retriedStopClick &&
            lastStopClickAt > 0 &&
            (Date.now() - lastStopClickAt) >= 650
          ) {
            retriedStopClick = true;
            if (clickStopButtonNow()) lastStopClickAt = Date.now();
          }
          await D.sleep(120);
        }
      }

      return {
        ok: true,
        deniedApproval: deniedCount > 0,
        deniedCount: deniedCount,
        clickedStop: clickedStop,
        confirmedCancelDialog: confirmedCancelDialog,
        stopped: !(D.isStopButtonVisible && D.isStopButtonVisible()) && !findCancelGenerationDialog()
      };
    })();
    try {
      return await stopCleanupInFlight;
    } finally {
      stopCleanupInFlight = null;
    }
  }

  Object.assign(D, {
    getVisibleConfirmationCards: getVisibleConfirmationCards,
    extractToolCardInfo: extractToolCardInfo,
    isCardPendingApproval: isCardPendingApproval,
    resolveConfirmationCard: resolveConfirmationCard,
    findCancelGenerationDialog: findCancelGenerationDialog,
    confirmCancelGenerationDialog: confirmCancelGenerationDialog,
    stopTurnWithApprovalCleanup: stopTurnWithApprovalCleanup
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
