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
      while (Date.now() <= stopDeadline) {
        if (clickStopButtonNow()) {
          clickedStop = true;
          await D.sleep(220);
          // Click once more if a second Stop button or trailing card appeared
          if (getVisibleConfirmationCards(document).length) {
            const extra = resolveConfirmationCard('deny');
            if (extra && extra.ok) deniedCount += 1;
            await D.sleep(220);
          }
          clickStopButtonNow();
          break;
        }
        await D.sleep(100);
      }

      return {
        ok: true,
        deniedApproval: deniedCount > 0,
        deniedCount: deniedCount,
        clickedStop: clickedStop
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
    hasCardConfirmButtons: hasCardConfirmButtons,
    isCardPendingApproval: isCardPendingApproval,
    resolveConfirmationCard: resolveConfirmationCard,
    stopTurnWithApprovalCleanup: stopTurnWithApprovalCleanup
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
