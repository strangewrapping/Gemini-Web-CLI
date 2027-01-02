/*
 * Gemini Web Local Bridge — Turn execution orchestration (preflight, mode switch, submit, finalize).
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  async function runTurn(payload) {
    const turnId = payload.turnId;
    const text = payload.text || '';
    const images = Array.isArray(payload.images) ? payload.images : [];
    const prefixConfig = payload.prefixConfig || null;
    const settleMs = Number(payload.settleMs) || 1000;
    const timeoutMs = (Number(payload.turnTimeoutS) || 600) * 1000;
    const minCapturePx = Number(payload.minCapturePx) || 128;

    if (D.state.activeTurn) {
      D.state.activeTurn.cancel('Turn cancelled by newer request');
    }

    // If a previous Task turn is still stopping or showing "要取消生成回答吗？", clean it up before starting!
    const hasResidualCancelModal = !!(D.findCancelGenerationDialog && D.findCancelGenerationDialog());
    const hasResidualStopBtn = !!(D.isStopButtonVisible && D.isStopButtonVisible());
    if ((hasResidualCancelModal || hasResidualStopBtn) && typeof D.stopTurnWithApprovalCleanup === 'function') {
      try {
        await D.stopTurnWithApprovalCleanup();
      } catch (e) {}
    }

    const turnState = {
      turnId: turnId,
      cancelled: false,
      terminalEmitted: false,
      promptSubmitted: false,
      editor: null,
      cleanup: null,
      emitError: function (code, error) {
        if (this.terminalEmitted) return;
        this.terminalEmitted = true;
        D.sendBridgeEvent({
          type: 'TURN_ERROR',
          turnId: this.turnId,
          code: code || 'turn_error',
          dispatchPhase: this.promptSubmitted ? 'failed_after_submit' : 'preflight_rejected',
          error: String(error || 'Unknown error')
        });
      },
      cancel: function (reason) {
        if (this.cancelled) return;
        this.cancelled = true;
        if (!this.promptSubmitted && this.editor) {
          try { D.clearEditor(this.editor); } catch (e) {}
        }
        if (this.cleanup) {
          try { this.cleanup(); } catch (e) {}
        }
        this.emitError('interrupted', reason || 'Interrupted by user');
      }
    };
    D.state.activeTurn = turnState;

    try {
      if (payload.newChat) {
        await D.openNewChat();
        if (turnState.cancelled) return;
        await D.sleep(500);
        if (turnState.cancelled) return;
      }

      if (D.dismissImageLightboxIfOpen && D.dismissImageLightboxIfOpen()) {
        await D.sleep(250);
        if (turnState.cancelled) return;
      }
      if (D.dismissOpenOverlays && D.dismissOpenOverlays()) {
        await D.sleep(100);
        if (turnState.cancelled) return;
      }

      let editor = D.findEditor();
      if (!editor) {
        if (!turnState.cancelled) {
          turnState.emitError('no_editor', 'Could not find Gemini composer editor on page. Ensure you are signed into https://gemini.google.com/app.');
        }
        return;
      }
      turnState.editor = editor;
      if (turnState.cancelled) return;

      if (payload.guardedMcp) {
        if (D.normText(editor.innerText || '')) {
          turnState.emitError('composer_dirty', 'Gemini composer contains an unsent user draft; refusing to overwrite on guarded turn.');
          return;
        }
        const composerRoot = editor.closest('form, .input-area-container, rich-textarea, [class*="input-area"]') || editor.parentElement;
        if (payload.disallowAttachments && composerRoot) {
          const att = composerRoot.querySelector('img[src^="blob:"], img[src^="data:"], video[src^="blob:"], video[src^="data:"], [data-test-id*="attachment"], .file-preview, .attachment-chip');
          if (att) {
            turnState.emitError('composer_dirty', 'Gemini composer contains pre-existing attachments on text-only guarded turn.');
            return;
          }
        }
        if (!(prefixConfig && prefixConfig.apply)) {
          const chip = editor.querySelector('[contenteditable="false"], .mention-chip, [data-test-id*="extension-chip"]');
          if (chip) {
            turnState.emitError('composer_dirty', 'Gemini composer contains a leftover tool chip on non-MCP guarded turn.');
            return;
          }
        }
      }

      const existingResponses = D.getResponseContainers();
      const beforeRespCount = existingResponses.length;
      const lastBeforeResp = beforeRespCount ? existingResponses[beforeRespCount - 1] : null;
      const preExistingResponses = new WeakSet();
      for (const oldResp of existingResponses) {
        if (oldResp) preExistingResponses.add(oldResp);
      }
      const existingUserNodes = D.getUserQueryContainers ? D.getUserQueryContainers() : [];
      const existingUserTurns = existingUserNodes.length;
      const preExistingUserQueries = new WeakSet();
      for (const oldUser of existingUserNodes) {
        if (oldUser) preExistingUserQueries.add(oldUser);
      }
      const preExistingThoughts = new WeakSet();
      if (typeof document !== 'undefined' && document.querySelectorAll) {
        for (const oldThought of document.querySelectorAll('model-thoughts')) {
          preExistingThoughts.add(oldThought);
        }
      }
      const preExistingToolCards = new WeakSet();
      if (typeof document !== 'undefined' && document.querySelectorAll) {
        for (const oldCard of document.querySelectorAll('remy-confirmation-card-v2, tool-call-card')) {
          preExistingToolCards.add(oldCard);
        }
      }

      const isFreshLanding = /^\/(?:u\/\d+\/)?app\/?$/.test((location && location.pathname) || '');
      let turnChatMode = (D.getActiveChatMode && D.getActiveChatMode()) || '';
      if (isFreshLanding && existingUserTurns === 0 && payload.preferredMode && payload.preferredMode !== 'keep') {
        const want = String(payload.preferredMode).toLowerCase();
        if ((want === 'task' || want === 'chat') && turnChatMode.toLowerCase() !== want) {
          const modeBtns = D.findChatModeButtons();
          const modeEl = want === 'task' ? modeBtns.task : modeBtns.chat;
          if (modeEl && !turnState.cancelled) {
            const previousEditor = editor;
            D.dispatchRealClick(modeEl);
            await D.sleep(220);
            const rebindDeadline = Date.now() + 3500;
            const isUsableEditor = function (el) { return !!(el && (!el.getAttribute || el.getAttribute('aria-disabled') !== 'true')); };
            let freshEditor = null;
            while (Date.now() < rebindDeadline && !turnState.cancelled) {
              const switchErr = D.detectComposerOrPageError(null);
              if (switchErr) { turnState.emitError(switchErr.code, switchErr.error); return; }
              const candidate = D.findEditor();
              if (isUsableEditor(candidate) && (candidate !== previousEditor || D.getActiveChatMode().toLowerCase() === want)) {
                freshEditor = candidate;
                break;
              }
              await D.sleep(150);
            }
            if (turnState.cancelled) return;
            if (!freshEditor) {
              const fallbackCandidate = D.findEditor();
              if (isUsableEditor(fallbackCandidate)) freshEditor = fallbackCandidate;
            }
            if (!freshEditor) {
              const switchErr = D.detectComposerOrPageError(null);
              turnState.emitError(
                switchErr ? switchErr.code : 'no_editor',
                switchErr ? switchErr.error : ('Gemini composer disappeared after switching to ' + want + ' mode. Refresh the page and try again.')
              );
              return;
            }
            editor = freshEditor;
            turnState.editor = editor;
            turnChatMode = (D.getActiveChatMode && D.getActiveChatMode()) || (want === 'task' ? 'Task' : 'Chat');
            D.sendBridgeEvent({ type: 'CHAT_MODE_CHANGED', turnId: turnId, chatMode: turnChatMode });
          }
        }
      }
      if (!turnChatMode && D.getActiveChatMode) turnChatMode = D.getActiveChatMode() || '';
      if (turnState.cancelled) return;

      if (images.length) {
        const attachedOk = await D.attachImages(editor, images, turnId, turnState);
        if (turnState.cancelled) return;
        if (!attachedOk) {
          turnState.emitError('attachment_failed', 'Failed to attach media file(s) to Gemini composer (upload did not complete before timeout).');
          return;
        }
      }

      if (turnState.cancelled) return;
      D.clearEditor(editor);
      if (prefixConfig && prefixConfig.apply) {
        const chipRes = await D.injectMcpChipPrefix(editor, prefixConfig, turnId);
        if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
        if (chipRes && chipRes.mode === 'missing') {
          turnState.emitError('mcp_web_missing', chipRes.error || 'Requested MCP extension not found in Gemini @ mention menu.');
          return;
        }
        if (prefixConfig.extra_prefix && (prefixConfig.extra_prefix_scope === 'always' || existingUserTurns === 0)) {
          await D.insertTextAtCursor(editor, prefixConfig.extra_prefix + '\n');
        }
      }

      const cleanEditorText = function (el) {
        return String((el && el.innerText) || '').replace(/[\u200b-\u200d\ufeff]/g, '').trim();
      };
      const isEditorCleared = function (el) {
        if (!el) return false;
        if (el.classList && typeof el.classList.contains === 'function' && el.classList.contains('ql-blank')) return true;
        if (typeof el.className === 'string' && /\bql-blank\b/.test(el.className)) return true;
        return !cleanEditorText(el);
      };
      const hasFreshNode = function (nodes, preSet) {
        if (!nodes) return false;
        for (const n of nodes) {
          if (n && !preSet.has(n)) return true;
        }
        return false;
      };

      if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
      if (text) await D.insertTextAtCursor(editor, text);
      if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
      if (text && !cleanEditorText(editor)) {
        turnState.emitError('input_failed', 'Could not enter the prompt into the Gemini composer.');
        return;
      }

      await D.sleep(60);
      if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
      D.sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'sending' });

      const turnHasVideo = images.some(function (im) { return String((im && im.mimeType) || '').toLowerCase().startsWith('video/'); });
      const preSubmitConvId = D.extractConversationIdFromUrl((typeof location !== 'undefined' && location.href) || '');
      const hadNonEmptyPrompt = !!String(text || '').trim();
      const hadSpinnerBefore = !!(D.hasActiveToolOrThinkingSpinner && D.hasActiveToolOrThinkingSpinner(document));
      const beforeThoughtCount = (typeof document !== 'undefined' && document.querySelectorAll) ? document.querySelectorAll('model-thoughts').length : 0;
      const isHeavySubmit = String(text || '').length > 3000 || !!(prefixConfig && prefixConfig.apply) || images.length > 0;
      const explicitAckMs = Number(payload.submitAckTimeoutMs) || 0;
      const submitAckTimeoutMs = Math.max(2000, explicitAckMs || (isHeavySubmit ? 35000 : 15000));
      const maxSubmitAckMs = explicitAckMs ? submitAckTimeoutMs : (isHeavySubmit ? 60000 : 25000);
      let sent = false;
      const sendDeadline = Date.now() + (turnHasVideo ? 35000 : (images.length > 0 ? 15000 : 5000));
      while (Date.now() < sendDeadline) {
        if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
        if (images.length > 0 && D.hasUploadSpinner && D.hasUploadSpinner(editor)) { await D.sleep(250); continue; }
        const sendBtn = D.findSendButton();
        if (sendBtn) {
          if (turnState.cancelled) { try { D.clearEditor(editor); } catch (e) {} return; }
          turnState.promptSubmitted = true;
          D.dispatchRealClick(sendBtn);
          sent = true;
          break;
        }
        await D.sleep(150);
      }
      if (turnState.cancelled) {
        if (!turnState.promptSubmitted) { try { D.clearEditor(editor); } catch (e) {} }
        return;
      }

      const isSubmitAccepted = function (clearPolls) {
        if (D.isStopButtonVisible()) return true;
        const curResps = D.getResponseContainers();
        if (curResps.length > beforeRespCount || hasFreshNode(curResps, preExistingResponses)) {
          return true;
        }
        const curUsers = D.getUserQueryContainers ? D.getUserQueryContainers() : [];
        if (curUsers.length > existingUserTurns || hasFreshNode(curUsers, preExistingUserQueries)) {
          return true;
        }
        if (typeof document !== 'undefined' && document.querySelectorAll) {
          const curThoughts = document.querySelectorAll('model-thoughts');
          if (curThoughts.length > beforeThoughtCount || hasFreshNode(curThoughts, preExistingThoughts)) {
            return true;
          }
        }
        if (!hadSpinnerBefore && D.hasActiveToolOrThinkingSpinner && D.hasActiveToolOrThinkingSpinner(document)) {
          return true;
        }
        const curConvId = D.extractConversationIdFromUrl((typeof location !== 'undefined' && location.href) || '');
        if (curConvId && curConvId !== preSubmitConvId) return true;
        if (hadNonEmptyPrompt && clearPolls >= 2) {
          const h = typeof D.detectPageHealthIssues === 'function' ? D.detectPageHealthIssues() : { healthy: true };
          if (h.healthy) return true;
        }
        return false;
      };

      if (!sent) {
        turnState.promptSubmitted = true;
        editor.focus();
        editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
        const enterDeadline = Date.now() + Math.min(submitAckTimeoutMs, 6000);
        let clearPolls = 0;
        while (Date.now() < enterDeadline && !turnState.cancelled) {
          await D.sleep(250);
          const edNow = D.findEditor() || editor;
          clearPolls = (hadNonEmptyPrompt && edNow && isEditorCleared(edNow)) ? (clearPolls + 1) : 0;
          if (isSubmitAccepted(clearPolls)) break;
        }
        if (turnState.cancelled) return;
        if (!isSubmitAccepted(clearPolls)) {
          turnState.emitError('send_failed', 'Could not submit prompt (Send button stayed disabled — please restore the Gemini browser window from minimized/hidden state).');
          return;
        }
      } else {
        const submitStartedAt = Date.now();
        let ackDeadline = submitStartedAt + submitAckTimeoutMs;
        const hardAckDeadline = submitStartedAt + maxSubmitAckMs;
        let clearPolls = 0;
        while (Date.now() < ackDeadline && !turnState.cancelled) {
          const edNow = D.findEditor() || editor;
          const clearedNow = !!(hadNonEmptyPrompt && edNow && isEditorCleared(edNow));
          clearPolls = clearedNow ? (clearPolls + 1) : 0;
          if (isSubmitAccepted(clearPolls)) break;
          const submitErr = D.detectComposerOrPageError(null);
          if (submitErr) {
            turnState.emitError(submitErr.code, submitErr.error);
            return;
          }
          const sendBtnNow = D.findSendButton();
          const uploadingNow = !!(D.hasUploadSpinner && D.hasUploadSpinner(edNow));
          const inFlight = !sendBtnNow || uploadingNow || clearedNow;
          if (inFlight && ackDeadline < hardAckDeadline && (ackDeadline - Date.now()) < 3000) {
            ackDeadline = Math.min(hardAckDeadline, Date.now() + 8000);
          }
          await D.sleep(250);
        }
        if (turnState.cancelled) return;
        if (!isSubmitAccepted(clearPolls)) {
          turnState.emitError('send_failed', 'Gemini did not accept the submitted prompt. Check the page and try again.');
          return;
        }
      }

      if (turnState.cancelled) return;
      if (payload.permissionMode && /^(readonly|ask|auto)$/i.test(String(payload.permissionMode))) {
        D.state.currentPermissionMode = String(payload.permissionMode).toLowerCase();
      }

      const rawFailFast = payload.rollbackFailFastMs;
      const rollbackFailFastMs = (rawFailFast === 0 || rawFailFast === false) ? 0 : Math.max(100, Number(rawFailFast) || 20000);
      const streamRes = await D.streamTurnResponse({
        turnId: turnId,
        turnState: turnState,
        beforeRespCount: beforeRespCount,
        lastBeforeResp: lastBeforeResp,
        preExistingResponses: preExistingResponses,
        existingUserTurns: existingUserTurns,
        preExistingUserQueries: preExistingUserQueries,
        preExistingToolCards: preExistingToolCards,
        settleMs: settleMs,
        timeoutMs: timeoutMs,
        rollbackFailFastMs: rollbackFailFastMs
      });

      if (turnState.cancelled) return;
      const targetResp = streamRes.targetResp;
      let lastText = streamRes.lastText;

      const outputImages = await D.captureResponseImages(targetResp, minCapturePx);
      if (outputImages.length) {
        D.sendBridgeEvent({ type: 'OUTPUT_IMAGES', turnId: turnId, images: outputImages });
      }
      if (typeof D.captureResponseFiles === 'function') {
        const outputFiles = D.captureResponseFiles(targetResp);
        if (outputFiles.length) {
          D.sendBridgeEvent({ type: 'OUTPUT_FILES', turnId: turnId, files: outputFiles });
        }
      }

      if (targetResp && !turnState.cancelled) {
        const freshMd = D.extractResponseMarkdown(targetResp);
        if (freshMd && freshMd !== lastText) {
          const extraDelta = D.computeMarkdownDelta(lastText, freshMd);
          if (extraDelta) D.sendBridgeEvent({ type: 'STREAM_DELTA', turnId: turnId, delta: extraDelta, fullText: freshMd });
          lastText = freshMd;
        } else if (!lastText) {
          lastText = freshMd || D.normText(targetResp.innerText || '');
        }
      }
      if (turnState.cancelled) return;
      turnState.terminalEmitted = true;
      D.sendBridgeEvent({
        type: 'TURN_DONE',
        turnId: turnId,
        finalText: lastText,
        toolCards: streamRes.toolCardCount,
        sourceChipsCount: D.countSourceChips(targetResp),
        url: location.href,
        activeModel: D.getActiveModelLabel(),
        chatMode: turnChatMode || (D.getActiveChatMode && D.getActiveChatMode()) || ''
      });
    } catch (err) {
      if (!turnState.cancelled) {
        turnState.emitError((err && err.code) || 'turn_error', String(err && err.message || err));
      }
    } finally {
      if (D.state.activeTurn === turnState) D.state.activeTurn = null;
    }
  }

  D.runTurn = runTurn;
})(typeof globalThis !== 'undefined' ? globalThis : window);
