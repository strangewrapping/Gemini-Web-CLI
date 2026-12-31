(function () {
  'use strict';

  const I18N = window.GWB_I18N || { zh: {}, en: {} };

  let lang = localStorage.getItem('gwb_lang') || 'zh';
  if (!I18N[lang]) lang = 'zh';
  let theme = localStorage.getItem('gwb_theme') || 'dark';
  let langLocalOverrideUntil = 0;
  let themeLocalOverrideUntil = 0;
  let mcpOpen = localStorage.getItem('gwb_mcp_open') !== '0';
  let currentState = null;
  let toastTimer = 0;
  let browserHidden = true;
  let windowPinned = false;
  let pinInitialized = false;

  const $ = (id) => document.getElementById(id);
  const tr = (key) => (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;

  function formatCompactTokens(n) {
    const num = Number(n) || 0;
    if (num >= 1000000) return (num / 1000000).toFixed(1).replace(/\.0$/, '') + 'M';
    if (num >= 1000) return (num / 1000).toFixed(1).replace(/\.0$/, '') + 'K';
    return String(num);
  }

  function formatLocalTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
    }
    return String(iso).slice(11, 19);
  }

  function renderLedgerRow(el, label, stats) {
    const turns = stats.turns || 0;
    const tools = stats.tool_cards || 0;
    const rawTok = stats.est_tokens || 0;
    el.innerHTML = '';
    const k = document.createElement('span');
    k.className = 'ledger-key';
    k.textContent = label;

    const m = document.createElement('span');
    m.className = 'ledger-metrics';
    m.title = `${rawTok.toLocaleString()} tokens`;

    const mk = (txt, cls) => {
      const s = document.createElement('span');
      if (cls) s.className = cls;
      s.textContent = txt;
      return s;
    };
    m.append(
      mk(`${turns} ${tr('turnsUnit')}`),
      mk('·', 'ledger-sep'),
      mk(`${tools} ${tr('toolUnit')}`),
      mk('·', 'ledger-sep'),
      mk(`~${formatCompactTokens(rawTok)} tok`),
    );
    el.append(k, m);
  }

  function applyTheme(next) {
    theme = next === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('gwb_theme', theme);
  }

  function applyMcpCollapse(open) {
    mcpOpen = !!open;
    $('mcpCard').classList.toggle('open', mcpOpen);
    $('mcpToggleHeader').setAttribute('aria-expanded', mcpOpen ? 'true' : 'false');
    localStorage.setItem('gwb_mcp_open', mcpOpen ? '1' : '0');
  }

  function modeLabel(mode) {
    if (mode === 'manual') return tr('modeManual');
    return tr('modeSmart');
  }

  function renderMcpHealth(st) {
    const mcpCfg = (st.config && st.config.mcp_prefix) || {};
    const enabled = mcpCfg.enabled !== false;
    const rawMode = (mcpCfg.mode || 'smart').toLowerCase();
    const uiMode = rawMode === 'manual' ? 'manual' : 'smart';
    const live = st.mcp || {};
    const stName = !enabled ? 'disabled' : String(live.state || 'none').toLowerCase();
    const webSt = String(live.web_chip_state || 'unknown').toLowerCase();

    const badge = $('mcpModeSummary');
    let pillTxt = tr('mcpStateNone');
    let pillCls = 'status-pill';
    if (stName === 'disabled') { pillTxt = tr('mcpStateDisabled'); pillCls = 'status-pill'; }
    else if (stName === 'warm') { pillTxt = tr('mcpStateWarm'); pillCls = 'status-pill ok'; }
    else if (stName === 'cold') {
      pillTxt = webSt === 'present' ? tr('mcpStateReady') : tr('mcpStateUnchecked');
      pillCls = webSt === 'present' ? 'status-pill ok' : 'status-pill warn';
    } else if (stName === 'web_missing') { pillTxt = tr('mcpStateMissing'); pillCls = 'status-pill err'; }
    else if (stName === 'auth_expired') { pillTxt = tr('mcpStateReauth'); pillCls = 'status-pill err'; }
    else if (stName === 'offline') { pillTxt = tr('mcpStateOffline'); pillCls = 'status-pill err'; }
    badge.textContent = pillTxt;
    badge.className = pillCls;

    const chkEnabled = $('cfgMcpEnabled');
    if (chkEnabled) chkEnabled.checked = enabled;
    const checksBox = $('mcpChecksBox');
    if (checksBox) checksBox.classList.toggle('is-disabled', !enabled);

    const checks = live.checks || {};
    const paintRow = (dotId, txtId, chk) => {
      const dEl = $(dotId);
      const tEl = $(txtId);
      if (!dEl || !tEl) return;
      const c = chk || {};
      const cs = String(c.state || 'unknown');
      dEl.className = 'mcp-dot ' + (c.ok ? 'ok' : (cs === 'unknown' || cs === 'mismatch' || cs === 'none' ? 'warn' : 'err'));
      const txt = c.detail || cs;
      tEl.textContent = txt;
      tEl.title = txt;
    };
    paintRow('mcpDotLocal', 'mcpTxtLocal', checks.local);
    paintRow('mcpDotTunnel', 'mcpTxtTunnel', checks.tunnel_auth);
    paintRow('mcpDotWeb', 'mcpTxtWeb', checks.web_chip);

    const tsEl = $('mcpCheckedAt');
    if (tsEl) {
      const checkedAt = Number(live.web_chip_checked_at || 0);
      tsEl.textContent = checkedAt > 0 ? (tr('lastCheck') + formatLocalTime(new Date(checkedAt * 1000).toISOString())) : '';
    }

    document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === uiMode);
    });
    const hintEl = $('mcpModeHint');
    if (hintEl) {
      hintEl.textContent = !enabled ? tr('modeOffHint') : (uiMode === 'manual' ? tr('modeManualHint') : tr('modeSmartHint'));
    }
    if (document.activeElement !== $('cfgAppName')) $('cfgAppName').value = mcpCfg.app_name || 'Local Shell Mcp';
    if (document.activeElement !== $('cfgChipQuery')) $('cfgChipQuery').value = mcpCfg.chip_query || 'Local';
    $('cfgTriggerChip').checked = mcpCfg.trigger_chip !== false;
    $('cfgExtraScope').value = mcpCfg.extra_prefix_scope || 'first_turn';
    if (document.activeElement !== $('cfgExtraPrefix')) $('cfgExtraPrefix').value = mcpCfg.extra_prefix || '';
  }

  function applyPinState(pinned) {
    windowPinned = !!pinned;
    const btn = $('btnPinWindow');
    if (btn) {
      btn.classList.toggle('active', windowPinned);
      btn.setAttribute('aria-pressed', windowPinned ? 'true' : 'false');
      btn.setAttribute('title', windowPinned ? tr('tipUnpinWindow') : tr('tipPinWindow'));
    }
  }

  function applyStaticI18n() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    document.title = tr('title');
    $('btnLangToggle').textContent = tr('langBtn');
    $('txtToggleBrowser').textContent = browserHidden ? tr('btnShowBrowser') : tr('btnHideBrowser');
    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = tr(k);
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', tr(k));
    });
    document.querySelectorAll('[data-i18n-title]').forEach((el) => {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', tr(k));
    });
    applyPinState(windowPinned);
  }

  function showToast(msg, isError) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.toggle('is-error', !!isError);
    t.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add('hidden'), 2600);
  }

  async function api(path, opts) {
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.error || ('HTTP ' + res.status));
    return data;
  }

  const mediaPanel = window.GWB_createMediaPanel({ $, api, tr, showToast, formatLocalTime });
  const loadMedia = mediaPanel.loadMedia;

  function renderQuotaBlock(pctVal, resetTxt, pctEl, barEl, subEl, emptySub, fetchedAt) {
    if (pctVal != null) {
      pctEl.textContent = pctVal + '%';
      pctEl.classList.remove('is-empty');
      barEl.style.width = Math.min(100, pctVal) + '%';
      barEl.className = 'meter-fill ' + (pctVal >= 90 ? 'hard' : pctVal >= 70 ? 'soft' : '');
      const txt = resetTxt || (fetchedAt ? tr('syncedAt') + formatLocalTime(fetchedAt) : '');
      subEl.textContent = txt || emptySub;
      subEl.title = subEl.textContent;
    } else {
      pctEl.textContent = '—';
      pctEl.classList.add('is-empty');
      barEl.style.width = '0%';
      barEl.className = 'meter-fill';
      const txt = fetchedAt ? tr('lastCheck') + formatLocalTime(fetchedAt) : emptySub;
      subEl.textContent = txt;
      subEl.title = txt;
    }
  }

  function renderState(st) {
    if (!st) return;
    currentState = st;

    const nowMs = Date.now();
    if (
      nowMs > langLocalOverrideUntil &&
      st.config && st.config.ui && st.config.ui.language &&
      I18N[st.config.ui.language] && st.config.ui.language !== lang
    ) {
      lang = st.config.ui.language;
      localStorage.setItem('gwb_lang', lang);
      applyStaticI18n();
      loadMedia();
    }
    if (
      nowMs > themeLocalOverrideUntil &&
      st.config && st.config.ui && st.config.ui.theme &&
      (st.config.ui.theme === 'dark' || st.config.ui.theme === 'light') &&
      st.config.ui.theme !== theme
    ) {
      applyTheme(st.config.ui.theme);
    }

    const ext = st.extension;
    const connected = !!st.extension_connected;
    const pageUnhealthy = !!(connected && ext && ext.page_healthy === false);
    $('wsDot').classList.toggle('online', connected && !pageUnhealthy);
    const wsBadge = $('wsBadge');
    if (pageUnhealthy) {
      const issue = ext.page_issue || 'unhealthy';
      wsBadge.textContent = issue === 'signed_out' ? tr('wsSignedOut') : tr('wsIssue');
      wsBadge.title = issue;
      wsBadge.className = 'status-pill err';
    } else {
      wsBadge.textContent = connected ? tr('wsConnected') : tr('wsOffline');
      wsBadge.title = '';
      wsBadge.className = 'status-pill ' + (connected ? 'ok' : 'err');
    }

    const aa = (ext && ext.aa_stats) || {};
    $('aaBadge').textContent = `AA ${aa.todayClicks || 0}/${aa.totalClicks || 0}`;
    if (typeof st.browser_hidden === 'boolean') {
      browserHidden = st.browser_hidden;
      $('txtToggleBrowser').textContent = browserHidden ? tr('btnShowBrowser') : tr('btnHideBrowser');
      $('btnToggleBrowser').classList.toggle('active', browserHidden);
    }
    const tabUrlText = (ext && ext.url) ? ext.url : tr('noTab');
    $('tabUrl').textContent = tabUrlText;
    $('tabUrl').title = tabUrlText;

    controlsApi.renderExtOutdatedBanner(st);
    if (!pinInitialized) {
      pinInitialized = true;
      const wantPin = !!(st.config && st.config.ui && st.config.ui.companion_pinned);
      api('/api/companion/pin', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: wantPin ? 'pin' : 'status' }),
      }).then((res) => { if (res && res.ok) applyPinState(!!res.pinned); }).catch(() => {});
    }

    const profCfg = (st.config && st.config.profiles) || { active: 'default', items: {} };
    const sel = $('profileSelect');
    const items = profCfg.items || {};
    const activeId = profCfg.active || 'default';
    if (document.activeElement !== sel) {
      sel.innerHTML = '';
      Object.keys(items).forEach((pid) => {
        const opt = document.createElement('option');
        opt.value = pid;
        const label = items[pid].label;
        opt.textContent = label && label !== pid ? `${label} (${pid})` : pid;
        if (pid === activeId) opt.selected = true;
        sel.appendChild(opt);
      });
    }

    const modelSel = $('modelSelect');
    const activeModel = ((ext && ext.active_model) || '').trim();
    const cleanModels = ((ext && ext.available_models) || []).filter((m) => {
      const s = String(m || '').trim();
      return s && !/^(?:thinking\s*level\b|思考等级|思考深度|思考级别)/i.test(s);
    });
    const matchesActiveModel = (entry, active) => {
      if (!entry || !active) return false;
      const e = String(entry).trim().toLowerCase();
      const a = String(active).trim().toLowerCase();
      if (e === a) return true;
      return e.split('—').map((p) => p.trim()).some((p) => p === a || p.replace(/\s*\(locked\)$/, '') === a);
    };
    const formatModelDisplay = (m) => {
      let s = String(m || '').trim();
      if (!s) return '';
      if (lang === 'en') {
        s = s
          .replace(/^自动\s*—\s*根据需求调整回答$/, 'Auto — Adapts to your needs')
          .replace(/^日常帮助\s*—\s*/, 'Everyday help — ')
          .replace(/^更深入的分析\s*—\s*/, 'Deeper analysis — ')
          .replace(/^代码和复杂工作\s*—\s*/, 'Code & complex work — ');
      }
      if (s.includes('—')) {
        const parts = s.split('—').map((p) => p.trim());
        const tail = parts[parts.length - 1];
        if (tail && !/^gemini/i.test(tail) && /^[a-z0-9.\- ]+$/i.test(tail) && !/^adapts\b/i.test(tail)) {
          parts[parts.length - 1] = 'Gemini ' + tail;
          return parts.join(' — ');
        }
        return parts.join(' — ');
      }
      if (/^gemini/i.test(s)) return s;
      if (/^(?:自动|auto)$/i.test(s)) return 'Gemini Auto';
      return 'Gemini ' + s;
    };
    const list = cleanModels.length ? cleanModels.slice() : (activeModel ? [activeModel] : []);
    if (activeModel && !list.some((m) => matchesActiveModel(m, activeModel))) list.unshift(activeModel);
    if (document.activeElement !== modelSel) {
      modelSel.innerHTML = '';
      if (!list.length) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = connected ? tr('optClickRefresh') : tr('optOffline');
        modelSel.appendChild(opt);
      } else {
        list.forEach((m) => {
          const opt = document.createElement('option');
          opt.value = m;
          opt.textContent = formatModelDisplay(m);
          if (matchesActiveModel(m, activeModel)) opt.selected = true;
          modelSel.appendChild(opt);
        });
      }
    }

    const liveMode = ((ext && ext.chat_mode) || (st.config && st.config.gemini_mode) || 'chat').toLowerCase();
    const isTaskMode = liveMode === 'task';
    document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.chatmode === liveMode);
    });

    const normalizeThinkKey = (raw) => {
      const head = String(raw || '').split('—')[0].trim().toLowerCase();
      if (head === 'low' || head === '低') return 'low';
      if (head === 'medium' || head === 'med' || head === '中') return 'medium';
      if (head === 'high' || head === '高') return 'high';
      if (head === 'auto' || head === '自动') return 'auto';
      return head;
    };
    const rawThink = isTaskMode ? '' : ((ext && ext.thinking_level) || (st.config && st.config.thinking_level) || '');
    const liveThink = normalizeThinkKey(rawThink);
    const thinkPill = $('thinkCurrent');
    if (!isTaskMode && !['low', 'medium', 'high'].includes(liveThink) && rawThink) {
      thinkPill.textContent = String(rawThink).split('—')[0].trim();
      thinkPill.classList.remove('hidden');
    } else {
      thinkPill.classList.add('hidden');
    }
    const thinkSeg = $('thinkingSegmented');
    if (thinkSeg) {
      thinkSeg.classList.toggle('is-disabled', isTaskMode);
      thinkSeg.title = isTaskMode ? tr('tipThinkTaskDisabled') : '';
    }
    document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => {
      b.disabled = isTaskMode;
      b.classList.toggle('active', !isTaskMode && b.dataset.think === liveThink);
    });

    const sess = st.session || {};
    const estTok = sess.est_total_tokens || 0;
    const hardTok = sess.hard_warn_tokens || 250000;
    let pct = sess.context_pct != null ? Number(sess.context_pct) : Math.min(100, Math.round((estTok / hardTok) * 100));
    if ((sess.turn_count || 0) > 0 && pct === 0) pct = 1;
    $('contextSummary').textContent = `${sess.turn_count || 0} ${tr('turnsUnit')} · ~${formatCompactTokens(estTok)} / ${formatCompactTokens(hardTok)}`;
    const bar = $('contextBar');
    bar.style.width = pct + '%';
    bar.className = 'meter-fill ' + (sess.guard_level === 'hard' ? 'hard' : sess.guard_level === 'soft' ? 'soft' : '');
    $('toolCardStat').textContent = `${tr('toolCards')}${lang === 'zh' ? '：' : ': '}${sess.tool_card_count || 0}`;

    const handoffEl = $('handoffBadge');
    if (sess.has_pending_handoff) {
      handoffEl.textContent = tr('handoffQueued');
      handoffEl.classList.remove('hidden');
    } else {
      handoffEl.classList.add('hidden');
    }

    const usage = st.usage || {};
    const off = usage.official || {};
    const notice = usage.quota_notice;
    const noticeEl = $('quotaNotice');
    if (notice && notice.message) {
      noticeEl.textContent = tr('quotaNoticePrefix') + notice.message;
      noticeEl.classList.remove('hidden');
    } else {
      noticeEl.classList.add('hidden');
    }
    renderQuotaBlock(off.currentPct, off.currentReset, $('offCurPct'), $('offCurBar'), $('offCurReset'), tr('notSynced'), off.fetchedAt);
    renderQuotaBlock(off.weeklyPct, off.weeklyReset, $('offWkPct'), $('offWkBar'), $('offWkReset'), tr('clickSync'), off.fetchedAt);

    const statusNoteEl = $('usageStatusNote');
    const statusMsg = (off.currentPct == null && off.weeklyPct == null) ? (off.error || off.note || '') : (off.error || '');
    if (statusMsg) {
      statusNoteEl.textContent = statusMsg;
      statusNoteEl.classList.remove('hidden');
    } else {
      statusNoteEl.classList.add('hidden');
    }

    const r5 = usage.rolling_5h || { turns: 0, tool_cards: 0, est_tokens: 0, by_model: {} };
    const td = usage.today || { turns: 0, tool_cards: 0, est_tokens: 0, by_model: {} };
    renderLedgerRow($('ledger5h'), tr('ledger5hLabel'), r5);
    renderLedgerRow($('ledgerToday'), tr('ledgerTodayLabel'), td);

    const breakdownEl = $('ledgerBreakdown');
    const entries = Object.entries(td.by_model || {});
    if (entries.length) {
      breakdownEl.innerHTML = '';
      entries.forEach(([m, s]) => {
        const chip = document.createElement('span');
        chip.className = 'ledger-chip';
        chip.textContent = `${m} · ${s.turns} ${tr('turnsUnit')}`;
        breakdownEl.appendChild(chip);
      });
      breakdownEl.classList.remove('hidden');
    } else {
      breakdownEl.classList.add('hidden');
    }

    renderMcpHealth(st);

    const mediaCfg = (st.config && st.config.media) || {};
    $('cfgAutoOpenMedia').checked = !!mediaCfg.auto_open_image;
    const cgCfg = (st.config && st.config.context_guard) || {};
    const thrPct = Math.max(30, Math.min(95, Number(cgCfg.auto_handoff_threshold_pct != null ? cgCfg.auto_handoff_threshold_pct : 60)));
    const retainPct = Math.max(0, Math.min(40, Number(cgCfg.retain_recent_pct != null ? cgCfg.retain_recent_pct : 15)));
    $('cfgAutoHandoff').checked = cgCfg.auto_handoff !== false;
    if (document.activeElement !== $('cfgHandoffThreshold')) {
      $('cfgHandoffThreshold').value = String(thrPct);
      $('valHandoffThreshold').textContent = thrPct + '%';
    }
    if (document.activeElement !== $('cfgRetainRecent')) {
      $('cfgRetainRecent').value = String(retainPct);
      $('valRetainRecent').textContent = retainPct + '%';
    }
    const marker = $('contextThresholdMarker');
    if (marker) {
      marker.style.left = thrPct + '%';
      const trigTok = Math.round(hardTok * (thrPct / 100));
      marker.title = `${tr('lblHandoffThreshold')}: ${thrPct}% (~${formatCompactTokens(trigTok)} / ${formatCompactTokens(hardTok)})`;
    }
    document.querySelectorAll('#contextWindowSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.window) === Number(hardTok));
    });
    $('cfgArchiveOld').checked = cgCfg.archive_old_chat !== false;
    $('cfgDeleteOld').checked = !!cgCfg.delete_old_chat_after_handoff;
    $('cfgAutoResume').checked = cgCfg.auto_resume_last_chat !== false;
    $('mediaCount').textContent = st.media_count || 0;
  }

  const controlsApi = window.GWB_bindControls({
    $, api, tr, showToast, renderState, loadMedia, modeLabel,
    applyTheme, applyMcpCollapse, applyStaticI18n, applyPinState,
    getState: () => ({ lang, theme, mcpOpen, currentState, browserHidden, windowPinned }),
    setState: (patch) => {
      if ('lang' in patch) lang = patch.lang;
      if ('theme' in patch) theme = patch.theme;
      if ('mcpOpen' in patch) mcpOpen = patch.mcpOpen;
      if ('browserHidden' in patch) browserHidden = patch.browserHidden;
      if ('langLocalOverrideUntil' in patch) langLocalOverrideUntil = patch.langLocalOverrideUntil;
      if ('themeLocalOverrideUntil' in patch) themeLocalOverrideUntil = patch.themeLocalOverrideUntil;
    },
  });

  function connectCompanionWS() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws/companion`);
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'STATE') renderState(msg.state);
        else if (msg.type === 'MEDIA_ADDED') loadMedia();
      } catch (e) {}
    };
    ws.onclose = () => setTimeout(connectCompanionWS, 2000);
  }

  applyTheme(theme);
  applyMcpCollapse(mcpOpen);
  applyStaticI18n();
  api('/api/state').then(renderState).catch(() => {});
  loadMedia();
  connectCompanionWS();
})();
