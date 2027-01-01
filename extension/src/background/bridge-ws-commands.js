/*
 * Gemini Web Local Bridge — Service Worker WebSocket command dispatcher.
 */
(function (root) {
  'use strict';

  const W = root.__GWB_WS__ = root.__GWB_WS__ || {};
  let lastConversations = [];

  async function handleBridgeCommand(msg) {
    if (!msg || typeof msg !== 'object') return;
    const type = msg.type;
    if (type === 'PONG') return;

    if (type === 'GET_STATUS') {
      await W.sendHello({ requestId: msg.requestId || null });
      return;
    }

    if (type === 'FETCH_OFFICIAL_USAGE') {
      try {
        const usage = await W.scrapeOfficialUsage();
        W.wsSend({
          type: 'OFFICIAL_USAGE',
          requestId: msg.requestId || null,
          currentPct: usage.currentPct,
          currentReset: usage.currentReset || '',
          weeklyPct: usage.weeklyPct,
          weeklyReset: usage.weeklyReset || '',
          rawSnippet: usage.rawSnippet || '',
          note: usage.note || '',
          fetchedAt: usage.fetchedAt || new Date().toISOString()
        });
      } catch (err) {
        W.wsSend({
          type: 'OFFICIAL_USAGE',
          requestId: msg.requestId || null,
          error: String(err && err.message || err),
          fetchedAt: new Date().toISOString()
        });
      }
      return;
    }

    if (type === 'SET_PERMISSION_MODE') {
      const mode = String(msg.mode || 'ask').toLowerCase();
      try {
        if (root.AAConfig && typeof root.AAConfig.load === 'function' && typeof root.AAConfig.save === 'function') {
          const aaCfg = await root.AAConfig.load();
          aaCfg.enabled = (mode === 'auto');
          await root.AAConfig.save(aaCfg);
        }
      } catch (e) { W.warn('Failed updating AAConfig for permission mode:', e); }
      const t = await W.findGeminiTab(false);
      if (t && t.id) {
        try { await W.ensureContentScriptAndSend(t, { type: 'BRIDGE_SET_PERMISSION_MODE', payload: { mode: mode } }); } catch (e) {}
      }
      W.wsSend({ type: 'PERMISSION_MODE_RESULT', requestId: msg.requestId || null, ok: true, mode: mode });
      return;
    }

    if (type === 'RESOLVE_APPROVAL') {
      const action = String(msg.action || '').toLowerCase();
      const t = await W.findGeminiTab(false);
      let resp = { ok: false, error: 'No active Gemini tab.' };
      if (t && t.id) {
        try {
          resp = await W.ensureContentScriptAndSend(t, { type: 'BRIDGE_RESOLVE_APPROVAL', payload: { action: action } });
        } catch (e) {
          resp = { ok: false, error: String(e && e.message || e) };
        }
      }
      W.wsSend({
        type: 'APPROVAL_RESULT',
        requestId: msg.requestId || null,
        ok: !!(resp && resp.ok),
        action: action,
        clickedLabel: (resp && resp.clickedLabel) || '',
        error: (resp && resp.error) || ''
      });
      return;
    }

    if (type === 'DOWNLOAD_FILE') {
      try {
        const res = await W.downloadFileViaExtension(msg);
        W.wsSend(Object.assign({ type: 'DOWNLOAD_FILE_RESULT', requestId: msg.requestId || null }, res || { ok: false, error: 'Download failed' }));
      } catch (err) {
        W.wsSend({ type: 'DOWNLOAD_FILE_RESULT', requestId: msg.requestId || null, ok: false, error: String(err && err.message || err) });
      }
      return;
    }

    if (type === 'RELOAD_EXTENSION') {
      W.wsSend({ type: 'RELOAD_ACK', requestId: msg.requestId || null, ok: true });
      if (chrome.runtime && typeof chrome.runtime.reload === 'function') {
        setTimeout(function () { chrome.runtime.reload(); }, 150);
      }
      return;
    }

    const allowCreate = !msg.requireExistingTab && (type === 'NEW_CHAT' || type === 'SEND_PROMPT' || type === 'LIST_MODELS');
    let tab = null;
    if (Number.isInteger(msg.targetTabId) && msg.targetTabId > 0) {
      try {
        const pinned = await chrome.tabs.get(msg.targetTabId);
        if (pinned && pinned.id && /^https:\/\/gemini\.google\.com\//i.test(pinned.url || '')) tab = pinned;
      } catch (e) {}
      if (!tab && msg.strictTargetTab) {
        if (msg.turnId) {
          W.wsSend({ type: 'TURN_ERROR', turnId: msg.turnId, code: 'pinned_tab_lost', dispatchPhase: 'preflight_rejected', error: 'Pinned Gemini tab is no longer available; refusing to fall back to another tab.' });
        } else if (msg.requestId) {
          W.wsSend({ type: 'COMMAND_ERROR', requestId: msg.requestId, code: 'pinned_tab_lost', error: 'Pinned Gemini tab is no longer available; refusing to fall back to another tab.' });
        }
        return;
      }
    }
    if (!tab) tab = await W.findGeminiTab(allowCreate);
    if (!tab || !tab.id) {
      if (msg.turnId) {
        W.wsSend({ type: 'TURN_ERROR', turnId: msg.turnId, code: 'no_tab', dispatchPhase: 'preflight_rejected', error: 'No https://gemini.google.com tab found in Chrome profile.' });
      } else if (msg.requestId) {
        W.wsSend({ type: 'COMMAND_ERROR', requestId: msg.requestId, code: 'no_tab', error: 'No https://gemini.google.com tab found.' });
      }
      return;
    }

    const info = W.lastTabInfo;
    try {
      const needActivate = ['SEND_PROMPT', 'LIST_MODELS', 'SWITCH_MODEL', 'SWITCH_THINKING', 'SWITCH_CHAT_MODE', 'INSPECT_DOM', 'UPLOAD_ONLY', 'NEW_CHAT', 'RENAME_CONVERSATION', 'DELETE_CONVERSATION'];
      if (!tab.active && needActivate.indexOf(type) !== -1) {
        try {
          await chrome.tabs.update(tab.id, { active: true });
          await new Promise(function (r) { setTimeout(r, 250); });
        } catch (e) {}
      }

      if (type === 'SEND_PROMPT') {
        await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_SEND_PROMPT', payload: msg });
      } else if (type === 'UPLOAD_ONLY') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_UPLOAD_ONLY', payload: msg });
        W.wsSend({ type: 'UPLOAD_RESULT', requestId: msg.requestId || null, ok: !!(resp && resp.ok), error: (resp && resp.error) || '' });
      } else if (type === 'NEW_CHAT') {
        const isLandingUrl = function (u) {
          return /^https:\/\/gemini\.google\.com\/(?:u\/\d+\/)?app\/?(?:[?#]|$)/i.test(String(u || ''));
        };
        let resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_NEW_CHAT', payload: msg });
        if (!resp || !resp.ok || !isLandingUrl(resp.url)) {
          resp = { ok: false, url: (resp && resp.url) || tab.url || '', error: (resp && resp.error) || 'Not on /app landing page.' };
          try {
            await chrome.tabs.update(tab.id, { url: 'https://gemini.google.com/app' });
            await W.waitForTabComplete(tab.id, 20000);
            const deadline = Date.now() + 20000;
            while (Date.now() < deadline) {
              const current = await chrome.tabs.get(tab.id);
              if (isLandingUrl(current.url)) {
                try {
                  const status = await W.ensureContentScriptAndSend(current, { type: 'BRIDGE_DOM_STATUS' });
                  if (status && status.editorReady && status.userTurns === 0 && isLandingUrl(status.url || current.url)) {
                    resp = { ok: true, url: status.url || current.url };
                    break;
                  }
                } catch (e) {}
              }
              await new Promise(function (r) { setTimeout(r, 400); });
            }
          } catch (e) {}
        }
        let newActiveModel = '';
        let newThinkingLevel = '';
        let newChatMode = '';
        let finalUrl = (resp && resp.url) || tab.url || '';
        if (resp && resp.ok) {
          try {
            const stNow = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
            if (stNow && stNow.ok) {
              if (stNow.url) finalUrl = stNow.url;
              if (stNow.activeModel) { newActiveModel = stNow.activeModel; info.activeModel = stNow.activeModel; }
              if (stNow.thinkingLevel !== undefined) { newThinkingLevel = stNow.thinkingLevel; info.thinkingLevel = stNow.thinkingLevel; }
              if (stNow.chatMode) { newChatMode = stNow.chatMode; info.chatMode = stNow.chatMode; }
            }
          } catch (e) {}
        }
        const okFinal = !!(resp && resp.ok && isLandingUrl(finalUrl));
        W.wsSend({
          type: 'NEW_CHAT_DONE', requestId: msg.requestId || null, tabId: tab.id, ok: okFinal,
          url: finalUrl,
          activeModel: newActiveModel, thinkingLevel: newThinkingLevel, chatMode: newChatMode,
          error: okFinal ? '' : ((resp && resp.error) || ('NEW_CHAT did not land on /app (' + finalUrl + ')'))
        });
      } else if (type === 'LIST_MODELS') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_LIST_MODELS', payload: msg });
        if (resp && resp.ok) {
          info.activeModel = resp.activeModel || info.activeModel;
          if (resp.thinkingLevel !== undefined) info.thinkingLevel = resp.thinkingLevel;
          info.availableModels = resp.models || [];
        }
        W.wsSend({ type: 'MODELS_LIST', requestId: msg.requestId || null, url: tab.url || '', activeModel: (resp && resp.activeModel) || info.activeModel || '', thinkingLevel: (resp && resp.thinkingLevel !== undefined) ? resp.thinkingLevel : (info.thinkingLevel || ''), models: (resp && resp.models) || [], error: (resp && resp.error) || '' });
      } else if (type === 'SWITCH_MODEL') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_SWITCH_MODEL', payload: msg });
        if (resp && resp.ok && resp.activeModel) info.activeModel = resp.activeModel;
        if (resp && resp.thinkingLevel !== undefined) info.thinkingLevel = resp.thinkingLevel;
        if (resp && Array.isArray(resp.models) && resp.models.length) info.availableModels = resp.models;
        W.wsSend({ type: 'MODELS_LIST', requestId: msg.requestId || null, switched: !!(resp && resp.switched), activeModel: (resp && resp.activeModel) || info.activeModel || '', thinkingLevel: (resp && resp.thinkingLevel !== undefined) ? resp.thinkingLevel : (info.thinkingLevel || ''), models: (resp && resp.models) || info.availableModels || [], error: (resp && resp.error) || '' });
      } else if (type === 'SWITCH_THINKING') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_SWITCH_THINKING', payload: msg });
        if (resp && resp.thinkingLevel !== undefined) info.thinkingLevel = resp.thinkingLevel;
        if (resp && resp.activeModel) info.activeModel = resp.activeModel;
        if (resp && Array.isArray(resp.levels) && resp.levels.length) info.availableThinkingLevels = resp.levels;
        W.wsSend({
          type: 'THINKING_RESULT', requestId: msg.requestId || null, ok: !!(resp && resp.ok), switched: !!(resp && resp.switched),
          activeModel: (resp && resp.activeModel) || info.activeModel || '',
          thinkingLevel: (resp && resp.thinkingLevel) || info.thinkingLevel || '',
          levels: (resp && resp.levels) || info.availableThinkingLevels || [],
          error: (resp && resp.error) || ''
        });
      } else if (type === 'SWITCH_CHAT_MODE') {
        let resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_SWITCH_CHAT_MODE', payload: msg });
        if (resp && !resp.ok && resp.needsNavigateToApp) {
          await chrome.tabs.update(tab.id, { url: 'https://gemini.google.com/app' });
          await W.waitForTabComplete(tab.id, 15000);
          await new Promise(function (r) { setTimeout(r, 1400); });
          const freshTab = await chrome.tabs.get(tab.id);
          resp = await W.ensureContentScriptAndSend(freshTab, { type: 'BRIDGE_SWITCH_CHAT_MODE', payload: msg });
        }
        if (resp && resp.ok && resp.chatMode) info.chatMode = resp.chatMode;
        W.wsSend({ type: 'CHAT_MODE_RESULT', requestId: msg.requestId || null, ok: !!(resp && resp.ok), chatMode: (resp && resp.chatMode) || info.chatMode || '', error: (resp && resp.error) || '' });
      } else if (type === 'LIST_CONVERSATIONS') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_LIST_CONVERSATIONS' });
        if (resp && Array.isArray(resp.items)) lastConversations = resp.items;
        W.wsSend({ type: 'CONVERSATIONS_LIST', requestId: msg.requestId || null, ok: !!(resp && resp.ok), items: (resp && resp.items) || [], currentUrl: (resp && resp.currentUrl) || tab.url || '', error: (resp && resp.error) || '' });
      } else if (type === 'OPEN_CONVERSATION') {
        await handleOpenConversation(tab, msg);
      } else if (type === 'EXTRACT_CONVERSATION') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_EXTRACT_CONVERSATION' });
        W.wsSend({
          type: 'CONVERSATION_EXTRACTED', requestId: msg.requestId || null, ok: !!(resp && resp.ok),
          url: (resp && resp.url) || tab.url || '', conversationId: (resp && resp.conversationId) || '',
          title: (resp && resp.title) || '', messages: (resp && resp.messages) || [],
          totalChars: (resp && resp.totalChars) || 0, contextStats: (resp && resp.contextStats) || null,
          error: (resp && resp.error) || ''
        });
      } else if (type === 'RENAME_CONVERSATION') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_RENAME_CONVERSATION', payload: msg });
        W.wsSend({
          type: 'CONVERSATION_RENAMED', requestId: msg.requestId || null, tabId: tab.id, ok: !!(resp && resp.ok),
          skipped: !!(resp && resp.skipped), conversationId: (resp && resp.conversationId) || '',
          title: (resp && resp.title) || '', previousTitle: (resp && resp.previousTitle) || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'DELETE_CONVERSATION') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_DELETE_CONVERSATION', payload: msg });
        W.wsSend({
          type: 'CONVERSATION_DELETED', requestId: msg.requestId || null, tabId: tab.id, ok: !!(resp && resp.ok),
          conversationId: (resp && resp.conversationId) || '', url: (resp && resp.url) || tab.url || '',
          error: (resp && resp.error) || ''
        });
      } else if (type === 'STOP_TURN') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_STOP_TURN' });
        W.wsSend({
          type: 'STOP_TURN_RESULT',
          requestId: msg.requestId || null,
          ok: !!(resp && resp.ok),
          clickedStop: !!(resp && resp.clickedStop),
          deniedApproval: !!(resp && resp.deniedApproval)
        });
      } else if (type === 'INSPECT_DOM') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_INSPECT_DOM', payload: msg });
        W.wsSend({ type: 'DOM_INSPECT_RESULT', requestId: msg.requestId || null, data: resp || {} });
      } else if (type === 'PROBE_MCP_CHIP') {
        const resp = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_PROBE_MCP_CHIP', payload: msg });
        W.wsSend(Object.assign({ type: 'MCP_PROBE_RESULT', requestId: msg.requestId || null }, resp || { ok: false, available: false }));
      } else if (msg.requestId) {
        W.wsSend({ type: 'COMMAND_ERROR', requestId: msg.requestId, error: 'Unsupported bridge command: ' + type });
      }
    } catch (err) {
      W.warn('Command dispatch error:', type, err);
      if (msg.turnId) {
        W.wsSend({ type: 'TURN_ERROR', turnId: msg.turnId, code: 'dispatch_error', error: String(err && err.message || err) });
      } else if (msg.requestId) {
        W.wsSend({ type: 'COMMAND_ERROR', requestId: msg.requestId, error: String(err && err.message || err) });
      }
    }
  }

  async function handleOpenConversation(tab, msg) {
    const target = String(msg.target || '').trim();
    let list = lastConversations;
    if (!list.length) {
      const lr = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_LIST_CONVERSATIONS' });
      if (lr && Array.isArray(lr.items)) { list = lr.items; lastConversations = list; }
    }
    let chosen = null;
    if (/^\d+$/.test(target)) {
      const idx = parseInt(target, 10) - 1;
      if (idx >= 0 && idx < list.length) chosen = list[idx];
    } else if (/^https?:\/\/gemini\.google\.com\/(?:u\/\d+\/)?app\/[a-zA-Z0-9_-]{6,}/i.test(target)) {
      const m = target.match(/\/app\/([a-zA-Z0-9_-]{6,})/);
      const cid = m ? m[1] : target;
      chosen = list.find(function (c) { return c.id === cid; }) || { id: cid, title: cid, url: target };
    } else if (target) {
      const tl = target.toLowerCase();
      chosen = list.find(function (c) { return c.id.toLowerCase() === tl; })
        || list.find(function (c) { return c.title.toLowerCase().indexOf(tl) !== -1; });
      if (!chosen && /^[a-zA-Z0-9_-]{8,}$/.test(target) && !/^(settings|usage|download)$/i.test(target)) {
        chosen = { id: target, title: target, url: 'https://gemini.google.com/app/' + target };
      }
    }
    if (!chosen) {
      W.wsSend({ type: 'CONVERSATION_OPENED', requestId: msg.requestId || null, ok: false, error: 'No matching conversation found for "' + target + '". Run /history first to see numbered chats.' });
      return;
    }
    if (chosen.url) {
      await chrome.tabs.update(tab.id, { url: chosen.url });
      await W.waitForTabComplete(tab.id, 15000);
      let ctxStats = null;
      for (let attempt = 0; attempt < 8; attempt++) {
        await new Promise(function (r) { setTimeout(r, 450); });
        try {
          const st = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
          if (st && st.contextStats) { ctxStats = st.contextStats; if (ctxStats.turns > 0) break; }
        } catch (e) {}
      }
      await W.sendHello();
      W.wsSend({ type: 'CONVERSATION_OPENED', requestId: msg.requestId || null, ok: true, item: chosen, contextStats: ctxStats });
      return;
    }
    const clickRes = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_OPEN_CONVERSATION_CLICK', payload: { title: chosen.title } });
    let ctxStats = null;
    for (let attempt = 0; attempt < 6; attempt++) {
      await new Promise(function (r) { setTimeout(r, 400); });
      try {
        const st = await W.ensureContentScriptAndSend(tab, { type: 'BRIDGE_DOM_STATUS' });
        if (st && st.contextStats) { ctxStats = st.contextStats; if (ctxStats.turns > 0) break; }
      } catch (e) {}
    }
    await W.sendHello();
    W.wsSend({
      type: 'CONVERSATION_OPENED', requestId: msg.requestId || null, ok: !!(clickRes && clickRes.ok),
      item: Object.assign({}, chosen, { url: (clickRes && clickRes.url) || '' }),
      contextStats: ctxStats, error: (clickRes && clickRes.error) || ''
    });
  }

  W.handleBridgeCommand = handleBridgeCommand;
})(typeof globalThis !== 'undefined' ? globalThis : self);
