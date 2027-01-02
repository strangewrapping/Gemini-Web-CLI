/*
 * Gemini Web Local Bridge — Live response streaming observer, tool-event tracker, and turn-done detector.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  async function streamTurnResponse(ctx) {
    const turnId = ctx.turnId;
    const turnState = ctx.turnState;
    const beforeRespCount = ctx.beforeRespCount;
    const lastBeforeResp = ctx.lastBeforeResp;
    const preExistingResponses = (ctx.preExistingResponses instanceof WeakSet) ? ctx.preExistingResponses : null;
    const preExistingUserQueries = (ctx.preExistingUserQueries instanceof WeakSet) ? ctx.preExistingUserQueries : null;
    const isFreshResponseNode = function (node) {
      if (!node) return false;
      if (preExistingResponses) return !preExistingResponses.has(node);
      return node !== lastBeforeResp;
    };
    const hasFreshUserQuery = function () {
      const curUsers = D.getUserQueryContainers ? D.getUserQueryContainers() : [];
      if (curUsers.length > existingUserTurns) return true;
      if (preExistingUserQueries) {
        for (const u of curUsers) {
          if (u && !preExistingUserQueries.has(u)) return true;
        }
      }
      return false;
    };
    const existingUserTurns = ctx.existingUserTurns;
    const settleMs = ctx.settleMs;
    const timeoutMs = ctx.timeoutMs;
    const rollbackFailFastMs = ctx.rollbackFailFastMs;

    const startedAt = Date.now();
    const maxTotalMs = timeoutMs >= 30000 ? Math.max(timeoutMs * 6, 3600000) : Math.max(timeoutMs * 6, 500);
    let approvalWaitStart = 0;
    let pausedApprovalMs = 0;
    let idleNoTurnSince = 0;
    let idleNoTurnPolls = 0;
    let targetResp = null;
    let lastText = '';
    let lastRawMd = '';
    let lastThought = '';
    let lastChangeAt = Date.now();
    let lastProgressAt = Date.now();
    let seenActivity = false;
    let lastStage = 'sending';
    let lastStageDetail = '';
    const seenToolCards = (ctx.preExistingToolCards instanceof WeakSet) ? ctx.preExistingToolCards : new WeakSet();
    const reportedCards = new Map();
    const expandedThoughtBtns = new WeakSet();
    const clickedConfirmCounts = new WeakMap();
    let lastConfirmClickAt = 0;
    let lastFooterScrollAt = 0;
    let toolCardCount = 0;
    let toolSeq = 0;

    const emitStage = function (stage, detail) {
      const d = detail || '';
      if (stage === lastStage && d === lastStageDetail) return;
      lastStage = stage;
      lastStageDetail = d;
      D.sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: stage, detail: d });
    };

    const finalText = await new Promise(function (resolve, reject) {
      let finished = false;
      let pollTimer = 0;
      let observer = null;

      function finish(err, textOut) {
        if (finished) return;
        finished = true;
        if (pollTimer) clearInterval(pollTimer);
        if (observer) observer.disconnect();
        if (err) reject(err);
        else resolve(textOut);
      }

      turnState.cleanup = function () { finish(new Error('Turn cancelled')); };
      if (turnState.cancelled) { finish(new Error('Turn cancelled')); return; }

      function checkProgress() {
        if (finished || turnState.cancelled) return;

        if (D.dismissImageLightboxIfOpen && D.dismissImageLightboxIfOpen()) {
          lastChangeAt = Date.now();
          return;
        }

        const currentResps = D.getResponseContainers();
        const newestResp = currentResps.length ? currentResps[currentResps.length - 1] : null;
        if (!targetResp || !targetResp.isConnected) {
          if (newestResp && isFreshResponseNode(newestResp)) {
            targetResp = newestResp;
            seenActivity = true;
          }
        } else if (newestResp && newestResp !== targetResp && isFreshResponseNode(newestResp)) {
          targetResp = newestResp;
          seenActivity = true;
        }

        const confCards = document.querySelectorAll('remy-confirmation-card-v2, tool-call-card, button[data-testid="confirmation-primary-button-0"]');
        for (const rawCard of confCards) {
          const c = (rawCard.matches && rawCard.matches('button'))
            ? (rawCard.closest('remy-confirmation-card-v2, tool-call-card') || rawCard)
            : rawCard;
          if (seenToolCards.has(c)) continue;
          const inCurrentResp = !!(targetResp && targetResp.contains(c));
          const ownerResp = c.closest ? c.closest('model-response, [data-model-response-turn-id]') : null;
          const isStaleHistoryCard = !!(ownerResp && (!targetResp || ownerResp !== targetResp));
          if (!isStaleHistoryCard && (inCurrentResp || (!ownerResp && D.isCssVisible(c)))) {
            seenToolCards.add(c);
            toolCardCount++;
          }
        }

        const stopVisible = D.isStopButtonVisible();
        let activeCards = D.getVisibleConfirmationCards(targetResp || document);
        if (!activeCards.length && targetResp) activeCards = D.getVisibleConfirmationCards(document);
        if (activeCards.length > 0) {
          if (!approvalWaitStart) approvalWaitStart = Date.now();
          lastConfirmClickAt = Date.now();
          lastChangeAt = Date.now();
          lastProgressAt = Date.now();
        } else if (approvalWaitStart > 0) {
          pausedApprovalMs += (Date.now() - approvalWaitStart);
          approvalWaitStart = 0;
          lastProgressAt = Date.now();
        }
        const nowMs = Date.now();
        const activeElapsed = nowMs - startedAt - pausedApprovalMs - (approvalWaitStart ? (nowMs - approvalWaitStart) : 0);
        const stallElapsed = nowMs - lastProgressAt;
        if (activeCards.length === 0 && stallElapsed > timeoutMs) {
          finish(Object.assign(new Error('Turn stalled with no progress for ' + Math.round(timeoutMs / 1000) + 's'), { code: 'timeout' }));
          return;
        }
        if (activeCards.length === 0 && activeElapsed > maxTotalMs) {
          finish(Object.assign(new Error('Turn exceeded max duration of ' + Math.round(maxTotalMs / 1000) + 's'), { code: 'timeout' }));
          return;
        }
        if (targetResp) {
          for (const discBtn of targetResp.querySelectorAll('button[data-testid="confirmation-body-disclosure"][aria-expanded="false"]')) {
            if (D.isCssVisible(discBtn) && !discBtn.disabled && !expandedThoughtBtns.has(discBtn)) {
              expandedThoughtBtns.add(discBtn);
              D.dispatchRealClick(discBtn);
            }
          }
        }

        const toolCardNodes = targetResp ? Array.from(targetResp.querySelectorAll('remy-confirmation-card-v2, tool-call-card')) : [];
        for (const ac of activeCards) {
          if (!toolCardNodes.some(function (n) { return n === ac || (n.contains && n.contains(ac)) || (ac.contains && ac.contains(n)); })) {
            toolCardNodes.push(ac);
          }
        }
        const currentCardSet = new Set(toolCardNodes);
        const permMode = D.state.currentPermissionMode;

        for (const cardEl of toolCardNodes) {
          const info = D.extractToolCardInfo(cardEl);
          const isPendingConfirm = D.isCardPendingApproval(cardEl, activeCards);
          const rawCardText = D.normText(cardEl.innerText || cardEl.textContent || '');
          const looksDone = !isPendingConfirm && /(?:已完成|completed|finished|done)/i.test(rawCardText);
          let nextStatus = looksDone ? 'done' : 'running';
          if (isPendingConfirm) {
            nextStatus = permMode === 'ask' ? 'pending_approval' : (permMode === 'readonly' ? 'blocked_readonly' : 'running');
          }
          const prevRec = reportedCards.get(cardEl);
          if (!prevRec) {
            toolSeq += 1;
            const rec = { id: 'tool_' + toolSeq, status: nextStatus, toolName: info.toolName, detail: info.detail, appName: info.appName };
            reportedCards.set(cardEl, rec);
            lastProgressAt = Date.now();
            D.sendBridgeEvent({ type: 'TOOL_EVENT', turnId: turnId, toolId: rec.id, appName: rec.appName, toolName: rec.toolName, detail: rec.detail, status: rec.status });
          } else if (prevRec.status !== nextStatus || (info.detail && info.detail.length > prevRec.detail.length + 4)) {
            prevRec.status = nextStatus;
            if (info.toolName && info.toolName !== 'MCP Tool') prevRec.toolName = info.toolName;
            if (info.detail) prevRec.detail = info.detail;
            lastProgressAt = Date.now();
            D.sendBridgeEvent({ type: 'TOOL_EVENT', turnId: turnId, toolId: prevRec.id, appName: prevRec.appName, toolName: prevRec.toolName, detail: prevRec.detail, status: prevRec.status });
          }
        }

        reportedCards.forEach(function (rec, cardEl) {
          if (rec.status !== 'done' && (!cardEl.isConnected || (!currentCardSet.has(cardEl) && activeCards.length === 0))) {
            rec.status = 'done';
            D.sendBridgeEvent({ type: 'TOOL_EVENT', turnId: turnId, toolId: rec.id, appName: rec.appName, toolName: rec.toolName, detail: rec.detail, status: 'done' });
          }
        });

        if (permMode === 'auto' && targetResp && activeCards.length > 0) {
          for (const pb of targetResp.querySelectorAll('button[data-testid="confirmation-primary-button-0"]')) {
            if (!D.isCssVisible(pb) || pb.disabled || pb.getAttribute('aria-disabled') === 'true') continue;
            const prevInfo = clickedConfirmCounts.get(pb) || { count: 0, lastAt: 0 };
            if (prevInfo.count >= 2 || (prevInfo.count >= 1 && Date.now() - prevInfo.lastAt < 3500)) continue;
            const label = D.normText(pb.innerText || pb.textContent || pb.getAttribute('aria-label') || '');
            if (/^(always allow|始终允许|总是允许|永久允许)$/i.test(label)) {
              clickedConfirmCounts.set(pb, { count: prevInfo.count + 1, lastAt: Date.now() });
              lastConfirmClickAt = Date.now();
              lastChangeAt = Date.now();
              D.dispatchRealClick(pb);
            }
          }
        }

        const spinning = D.hasActiveToolOrThinkingSpinner(targetResp);
        if (stopVisible || activeCards.length > 0 || spinning) seenActivity = true;
        if (stopVisible) lastChangeAt = Date.now();

        if (activeCards.length > 0 || (spinning && targetResp && targetResp.querySelector('tool-call-card, remy-confirmation-card-v2'))) {
          emitStage('tool_call', 'Gemini Web is invoking an MCP tool...');
        } else if (stopVisible && !lastText) {
          emitStage('thinking');
        }

        const pageErr = D.detectComposerOrPageError(targetResp);
        if (pageErr && !stopVisible && !activeCards.length) {
          finish(Object.assign(new Error(pageErr.error), { code: pageErr.code }));
          return;
        }

        if (targetResp && stopVisible) D.autoExpandThoughtsIfCollapsed(targetResp, expandedThoughtBtns);

        const hasActionBar = !!(targetResp && D.hasResponseFinishedActionBar && D.hasResponseFinishedActionBar(targetResp));
        let hasRunningToolCard = false;
        reportedCards.forEach(function (rec, cardEl) {
          if (cardEl && cardEl.isConnected && (rec.status === 'running' || rec.status === 'pending_approval' || rec.status === 'blocked_readonly')) {
            hasRunningToolCard = true;
          }
        });

        if (targetResp) {
          const thought = D.extractThinkingText(targetResp);
          if (thought && thought !== lastThought) {
            let tDelta = '';
            if (thought.startsWith(lastThought)) {
              tDelta = thought.slice(lastThought.length);
            } else {
              let p = 0;
              const maxP = Math.min(lastThought.length, thought.length);
              while (p < maxP && lastThought.charCodeAt(p) === thought.charCodeAt(p)) p++;
              tDelta = thought.slice(p);
              if (lastThought && tDelta && !tDelta.startsWith('\n')) tDelta = '\n' + tDelta;
            }
            lastThought = thought;
            lastChangeAt = Date.now();
            lastProgressAt = Date.now();
            if (tDelta) D.sendBridgeEvent({ type: 'THOUGHT_DELTA', turnId: turnId, delta: tDelta, fullThought: thought });
          }

          const rawMd = D.extractResponseMarkdown(targetResp);
          if (rawMd && rawMd !== lastRawMd) {
            lastRawMd = rawMd;
            lastChangeAt = Date.now();
            lastProgressAt = Date.now();
          }
          let md = rawMd;
          const keepFenceOpen = !!(stopVisible || spinning || activeCards.length > 0 || hasRunningToolCard || !hasActionBar);
          if (keepFenceOpen && md) {
            const trailFence = md.match(/\n(`{3,})$/);
            if (trailFence) {
              md = md.slice(0, -trailFence[0].length);
            } else if ((stopVisible || spinning) && /(?:^|\n)\|[^\n]*\|$/.test(md)) {
              const lines = md.split('\n');
              const lastLine = lines[lines.length - 1];
              if (/^\|(?:\s*:?-{2,}:?\s*\|)+$/.test(lastLine.trim())) {
                lines.pop();
                if (lines.length && /^\|[^\n]*\|$/.test(lines[lines.length - 1].trim())) lines.pop();
              } else {
                lines.pop();
              }
              md = lines.join('\n').replace(/\n+$/, '');
            }
          }
          if (md && md !== lastText) {
            const delta = D.computeMarkdownDelta(lastText, md);
            lastText = md;
            lastChangeAt = Date.now();
            if (md) emitStage('generating');
            if (delta) D.sendBridgeEvent({ type: 'STREAM_DELTA', turnId: turnId, delta: delta, fullText: md });
          }
        }

        const idleMs = Date.now() - lastChangeAt;
        const elapsed = Date.now() - startedAt;
        const sinceConfirmMs = lastConfirmClickAt ? (Date.now() - lastConfirmClickAt) : 999999;
        const spinnerBlocksDone = spinning && idleMs < 120000;
        const isConfirmPromptOnly = !!(
          lastText && lastText.length < 480 &&
          (/let gemini use\s+\*\*/i.test(lastText) ||
            /要允许\s*gemini\s*使用/i.test(lastText) ||
            /^\s*思考完毕[\s\S]*?(?:gemini\s*(?:说|said)|已完成)\s*[:：]?\s*$/i.test(lastText))
        );
        const trimmedText = String(lastText || '').trim();
        const trimmedRaw = String(lastRawMd || lastText || '').trim();
        const isCodeOnlyExecution = !!(
          trimmedRaw && /^(`{3,})[a-z0-9_+-]*\n[\s\S]*?\n\1$/i.test(trimmedRaw)
        );
        const hasThoughtOrCodeUi = !!(
          (lastThought && lastThought !== trimmedText) ||
          (targetResp && targetResp.querySelector && targetResp.querySelector('model-thoughts, thinking-overlay, thought-chip'))
        );
        const endsWithViewImageMarker = !!(
          trimmedText &&
          /(?:^|\n)\s*(?:[-*+]\s+)?\[\[\s*VIEW_IMAGE\s*:\s*[^\n\]]+?\s*\]\]\s*$/i.test(trimmedText)
        );
        const effectiveSettleMs = (hasActionBar || endsWithViewImageMarker)
          ? settleMs
          : (isCodeOnlyExecution && hasThoughtOrCodeUi
            ? Math.max(settleMs, 60000)
            : (hasThoughtOrCodeUi ? Math.max(settleMs, trimmedText.length >= 20 ? 4500 : 12000) : settleMs));
        const confirmCooldownMs = endsWithViewImageMarker ? 1000 : 6000;
        const hasResponseContent = !!((lastText && !isConfirmPromptOnly) || (targetResp && targetResp.querySelector('img')));

        if (
          targetResp && !stopVisible && activeCards.length === 0 && !hasActionBar && hasResponseContent &&
          idleMs >= 1500 && (Date.now() - lastFooterScrollAt) >= 2000 &&
          typeof D.scrollResponseFooterIntoView === 'function'
        ) {
          lastFooterScrollAt = Date.now();
          D.scrollResponseFooterIntoView(targetResp);
        }

        if (!stopVisible && activeCards.length === 0 && !hasRunningToolCard && !spinnerBlocksDone &&
            sinceConfirmMs >= confirmCooldownMs && (seenActivity || elapsed > 4000) && hasResponseContent && idleMs >= effectiveSettleMs) {
          finish(null, lastText);
        } else if (
          rollbackFailFastMs > 0 && !stopVisible && !spinning && activeCards.length === 0 &&
          !targetResp && !hasResponseContent &&
          !hasFreshUserQuery() && !currentResps.some(isFreshResponseNode)
        ) {
          idleNoTurnPolls += 1;
          if (!idleNoTurnSince) {
            idleNoTurnSince = Date.now();
          } else if (idleNoTurnPolls >= 3 && Date.now() - idleNoTurnSince >= rollbackFailFastMs) {
            const rollbackErr = D.detectComposerOrPageError(null);
            finish(rollbackErr
              ? Object.assign(new Error(rollbackErr.error), { code: rollbackErr.code })
              : Object.assign(new Error('Gemini did not start a response (submission was rolled back or rejected).'), { code: 'send_failed' }));
            return;
          }
        } else {
          idleNoTurnSince = 0;
          idleNoTurnPolls = 0;
          if (!stopVisible && !spinning && activeCards.length === 0 && seenActivity && !hasResponseContent && elapsed > 45000 && idleMs >= 15000) {
            const fallbackTxt = targetResp ? D.normText(targetResp.innerText || '') : '';
            if (fallbackTxt && !/^gemini\s*(?:说|said)\s*[:：]?$/i.test(fallbackTxt) &&
                !/let gemini use\s+/i.test(fallbackTxt) && !/要允许\s*gemini\s*使用/i.test(fallbackTxt)) {
              finish(null, fallbackTxt);
            }
          }
        }
      }

      observer = new MutationObserver(function () { checkProgress(); });
      if (document.body) observer.observe(document.body, { childList: true, subtree: true, characterData: true });
      pollTimer = setInterval(checkProgress, 50);
    });

    return { targetResp: targetResp, lastText: finalText || lastText, toolCardCount: toolCardCount };
  }

  D.streamTurnResponse = streamTurnResponse;
})(typeof globalThis !== 'undefined' ? globalThis : window);
