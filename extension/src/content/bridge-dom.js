/*
 * Gemini Web Local Bridge — Content Script Message Dispatcher & Public Facade.
 * Loaded after src/content/bridge/dom-*.js modules (which populate root.__GWB_DOM__).
 */
(function (root) {
  'use strict';

  if (root.__GEMINI_BRIDGE_DOM_BOOTED__) return;
  root.__GEMINI_BRIDGE_DOM_BOOTED__ = true;

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || typeof msg !== 'object') return;

    if (msg.type === 'BRIDGE_DOM_STATUS') {
      const edReady = !!D.findEditor();
      const health = D.detectPageHealthIssues();
      const ctxStats = D.estimateDomContext();
      sendResponse({
        ok: true,
        url: location.href,
        editorReady: edReady,
        pageHealthy: health.healthy,
        pageIssue: health.reason,
        pageIssueDetail: health.detail,
        activeModel: D.getActiveModelLabel(),
        thinkingLevel: D.getActiveThinkingLevel(),
        chatMode: D.getActiveChatMode(),
        userTurns: ctxStats.turns,
        contextStats: ctxStats
      });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_THINKING') {
      D.switchThinkingLevel((msg.payload && msg.payload.target) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_CHAT_MODE') {
      D.switchChatMode((msg.payload && msg.payload.target) || 'chat')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SET_PERMISSION_MODE') {
      const m = String((msg.payload && msg.payload.mode) || 'ask').toLowerCase();
      if (/^(readonly|ask|auto)$/.test(m)) D.state.currentPermissionMode = m;
      sendResponse({ ok: true, mode: D.state.currentPermissionMode });
      return false;
    }

    if (msg.type === 'BRIDGE_RESOLVE_APPROVAL') {
      sendResponse(D.resolveConfirmationCard(String((msg.payload && msg.payload.action) || '')));
      return false;
    }

    if (msg.type === 'BRIDGE_INSPECT_DOM') {
      D.inspectDom((msg.payload && msg.payload.action) || 'summary')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_PROBE_MCP_CHIP') {
      D.probeMcpChipAvailability(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, available: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_STOP_TURN') {
      D.stopTurnWithApprovalCleanup()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, clickedStop: false, deniedApproval: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SEND_PROMPT') {
      sendResponse({ ok: true, accepted: true });
      D.runTurn(msg.payload || {});
      return true;
    }

    if (msg.type === 'BRIDGE_UPLOAD_ONLY') {
      (async function () {
        try {
          const editor = D.findEditor();
          if (!editor) { sendResponse({ ok: false, error: 'Gemini composer editor not found.' }); return; }
          const imgs = (msg.payload && msg.payload.images) || [];
          const attachedOk = await D.attachImages(editor, imgs, 'upload_' + Date.now(), null);
          sendResponse(attachedOk ? { ok: true } : { ok: false, error: 'Failed to attach media file(s) to Gemini composer before timeout.' });
        } catch (e) {
          sendResponse({ ok: false, error: String(e && e.message || e) });
        }
      })();
      return true;
    }

    if (msg.type === 'BRIDGE_EXTRACT_CONVERSATION') {
      try { sendResponse(D.extractConversationTranscript()); }
      catch (e) { sendResponse({ ok: false, messages: [], error: String(e && e.message || e) }); }
      return false;
    }

    if (msg.type === 'BRIDGE_LIST_CONVERSATIONS') {
      D.listConversations()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, items: [], error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_OPEN_CONVERSATION_CLICK') {
      D.openConversationByClick((msg.payload && msg.payload.title) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_RENAME_CONVERSATION') {
      D.renameConversation(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_DELETE_CONVERSATION') {
      D.deleteConversation(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_NEW_CHAT') {
      D.openNewChat()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_LIST_MODELS') {
      D.listModels()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_MODEL') {
      D.switchModel((msg.payload && msg.payload.target) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_READ_BOUND_BLOB') {
      D.readBoundBlobUrl(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SCRAPE_USAGE_INLINE') {
      const txt = document.body ? D.normText(document.body.innerText) : '';
      const curM = txt.match(/(?:Current\s+usage|当前用量)[^0-9%]{0,40}(\d{1,3})\s*%/i);
      const wkM = txt.match(/(?:Weekly\s+limit|每周限额)[^0-9%]{0,40}(\d{1,3})\s*%/i);
      if (curM || wkM) {
        sendResponse({
          ok: true,
          found: true,
          usage: {
            currentPct: curM ? Number(curM[1]) : null,
            currentReset: '',
            weeklyPct: wkM ? Number(wkM[1]) : null,
            weeklyReset: '',
            fetchedAt: new Date().toISOString()
          }
        });
      } else {
        sendResponse({ ok: true, found: false });
      }
      return true;
    }
  });

  setTimeout(function () {
    if (/#gwb_usage_monitor\b/i.test(String(location.href || '')) || root.__GWB_USAGE_MONITOR_TAB__) return;
    D.sendBridgeEvent({
      type: 'TAB_READY',
      url: location.href,
      activeModel: D.getActiveModelLabel(),
      editorReady: !!D.findEditor()
    });
  }, 1500);

  root.GeminiBridgeDOM = {
    findEditor: D.findEditor,
    getActiveModelLabel: D.getActiveModelLabel,
    listModels: D.listModels,
    switchModel: D.switchModel,
    extractResponseMarkdown: D.extractResponseMarkdown,
    extractConversationIdFromUrl: D.extractConversationIdFromUrl,
    renameConversation: D.renameConversation,
    deleteConversation: D.deleteConversation
  };
})(typeof globalThis !== 'undefined' ? globalThis : window);
