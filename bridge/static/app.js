(function () {
  'use strict';

  const I18N = {
    zh: {
      title: 'Gemini 桥接',
      langBtn: 'EN',
      btnHideBrowser: '隐藏网页',
      btnShowBrowser: '显示网页',
      tipToggleBrowser: '隐藏/显示 Gemini 浏览器窗口',
      tipTheme: '切换深浅色主题',
      toastBrowserHidden: '已将 Gemini 浏览器隐藏到后台',
      toastBrowserShown: '已恢复显示 Gemini 浏览器窗口',
      wsConnected: '已连接',
      wsOffline: '未连接',
      wsSignedOut: '未登录',
      wsIssue: '页面异常',
      aaTitle: 'Always Allow 自动确认次数（今日 / 累计）',
      noTab: '未检测到已连接的 Gemini 标签页',
      secAccountModel: '控制中心',
      hintInstantApply: '选择即生效',
      lblProfile: '账号',
      tipAddProfile: '新增账号目录',
      addProfileTitle: '新建账号目录',
      phProfileId: '账号 ID（如 alt1, pro2）',
      phProfileLabel: '显示名称',
      phMcpApp: 'MCP 应用名 (Local Shell Mcp)',
      phChipQuery: '气泡词',
      btnCancel: '取消',
      btnCreate: '创建',
      lblModel: '模型',
      lblThink: '思考',
      thinkLow: '低',
      thinkMed: '中',
      thinkHigh: '高',
      toastThinkSwitched: '已切换思考深度为 ',
      tipRefreshModels: '刷新网页端可用模型',
      optClickRefresh: '(点击 ↻ 加载模型)',
      optOffline: '(扩展未连接)',
      lblWebMode: '模式',
      chatModeChat: 'Chat 对话',
      chatModeTask: 'Task 任务',
      secContext: '会话上下文',
      turnsUnit: '轮',
      toolUnit: '工具',
      toolCards: '工具卡片',
      chkAutoHandoff: '达阈值自动滚存',
      lblHandoffThreshold: '自动滚存阈值',
      lblRetainRecent: '原文留存比例',
      chkArchiveOld: '本地归档旧会话',
      tipArchiveOld: '交接时将旧会话完整原文保存到 handoffs/ 目录',
      chkDeleteOld: '交接后删旧网页',
      tipDeleteOld: '交接成功切到新会话后，自动删除 Gemini 网页端旧会话',
      chkAutoResume: '启动续接上次会话',
      tipAutoResume: '每次启动默认续接上次会话而不是新开空白对话',
      handoffQueued: '已暂存交接包（下轮自动带入新会话）',
      btnHandoff: '压缩滚存 (/compact)',
      btnRollingOver: '正在滚存...',
      btnNewChat: '清空新对话 (/clear)',
      secUsage: '配额与账本',
      btnRefreshUsage: '同步官方额度',
      btnSyncing: '同步中...',
      lblCurUsage: '当前窗口',
      lblWkUsage: '每周限额',
      notSynced: '尚未同步',
      clickSync: '点击右上角同步',
      syncedAt: '同步于 ',
      lastCheck: '检测于 ',
      quotaNoticePrefix: '限额提示：',
      ledger5hLabel: '近 5 小时',
      ledgerTodayLabel: '今日累计',
      secMcp: 'MCP 自动前缀',
      hintAutoSave: '自动保存',
      hintSaving: '保存中...',
      hintSaved: '已保存',
      hintSaveErr: '保存失败',
      modeAlways: '始终附加',
      modeFirstTurn: '仅首轮',
      modeManual: '手动 (/mcp)',
      phAppName: '已绑定应用名（如 Local Shell Mcp）',
      chkTriggerChip: '触发真实 @Chip 弹窗',
      lblExtraPrefixAdv: '高级：额外自定义前缀（可选）',
      optExtraFirst: '仅新对话首轮附带',
      optExtraAlways: '每轮都附带',
      phExtraPrefix: '可选附加指令前缀...',
      secMediaHub: '输入文件暂存区',
      btnOpenMediaDir: '目录',
      tipOpenMediaDir: '在文件资源管理器中打开暂存目录',
      btnClearStaging: '清空',
      tipClearStaging: '清空全部已暂存文件',
      toastOpenedMediaDir: '已打开暂存目录 media\\',
      toastClearedStaging: '已清空暂存区',
      toastDeletedStaged: '已移除暂存文件',
      btnInjectItem: '注入',
      chkInjectGemini: '自动注入',
      tipInjectGemini: '上传后自动注入 Gemini 网页输入框',
      chkAutoOpen: '自动打开',
      tipAutoOpen: '收到新生成图片时自动打开',
      dropTitle: '拖入图片 / PDF / 文档、点击选择，或 Ctrl+V 粘贴',
      dropSub: '暂存于 media\\，支持复制 @img / @attach 引用或一键注入网页',
      uploading: '正在暂存 ',
      savedFile: '已暂存',
      injectedOk: '已注入 Gemini',
      toastInjected: '已注入 Gemini 并复制引用指令',
      toastSavedCopy: '已暂存并复制引用指令',
      mediaEmpty: '暂存区为空（终端 Alt+V / 拖入文件也会同步显示在此）',
      copied: '已复制 ',
      copiedUrl: '已复制 file:/// 链接',
      toastCreatedProfile: '已创建账号目录 ',
      toastSwitchedProfile: '已切换至账号 ',
      toastLaunchedBrowser: ' 并拉起浏览器',
      toastModelsRefreshed: '已刷新模型列表',
      toastModelSwitched: '已切换模型为 ',
      toastModeSwitched: '已切换网页模式为 ',
      toastUsageRefreshed: '已同步官方额度',
      toastNewChat: '已开启新对话并清零计数',
      toastHandoffDone: '滚存交接完成，新对话已就绪',
      toastNeedProfileId: '请输入账号 ID（字母/数字/-/_）',
      toastSelectModel: '请先选择一个模型',
      updateAvailable: (latest, cur) => `发现新版本 v${latest}（当前 v${cur}）· 在 CLI 输入 /update 升级`,
      updateReleaseNotes: '查看更新日志',
      extOutdated: (ver, minVer) => `扩展版本 (${ver}) 低于要求 (v${minVer})`,
      btnReloadExt: '↻ 一键刷新扩展',
      btnReloadingExt: '刷新中...',
      toastExtReloaded: (v) => `扩展已热重载 (v${v})`,
      toastExtReloadFailed: '扩展热重载失败，请在 chrome://extensions 手动刷新',
    },
    en: {
      title: 'Gemini Bridge',
      langBtn: '中文',
      btnHideBrowser: 'Hide Web',
      btnShowBrowser: 'Show Web',
      tipToggleBrowser: 'Hide/Show Gemini browser window',
      tipTheme: 'Toggle Light / Dark theme',
      toastBrowserHidden: 'Gemini browser hidden in background',
      toastBrowserShown: 'Gemini browser window restored',
      wsConnected: 'Online',
      wsOffline: 'Offline',
      wsSignedOut: 'Signed out',
      wsIssue: 'Issue',
      aaTitle: 'Always Allow auto-confirm clicks (today / total)',
      noTab: 'No active gemini.google.com tab connected',
      secAccountModel: 'Control Center',
      hintInstantApply: 'Instant apply',
      lblProfile: 'Profile',
      tipAddProfile: 'Add account profile',
      addProfileTitle: 'New Profile',
      phProfileId: 'Profile ID (e.g. alt1, pro2)',
      phProfileLabel: 'Display label',
      phMcpApp: 'MCP App Name (Local Shell Mcp)',
      phChipQuery: 'Chip query',
      btnCancel: 'Cancel',
      btnCreate: 'Create',
      lblModel: 'Model',
      lblThink: 'Think',
      thinkLow: 'Low',
      thinkMed: 'Med',
      thinkHigh: 'High',
      toastThinkSwitched: 'Thinking level set to ',
      tipRefreshModels: 'Read available models from Gemini Web',
      optClickRefresh: '(Click ↻ to load models)',
      optOffline: '(Extension offline)',
      lblWebMode: 'Mode',
      chatModeChat: 'Chat',
      chatModeTask: 'Task (Agent)',
      secContext: 'Session Context',
      turnsUnit: 'turns',
      toolUnit: 'tools',
      toolCards: 'Tool cards',
      chkAutoHandoff: 'Auto-handoff',
      lblHandoffThreshold: 'Trigger at',
      lblRetainRecent: 'Keep recent',
      chkArchiveOld: 'Archive locally',
      tipArchiveOld: 'Save full old chat transcript under handoffs/',
      chkDeleteOld: 'Delete old web chat',
      tipDeleteOld: 'Delete old Gemini Web conversation after handoff',
      chkAutoResume: 'Resume last chat',
      tipAutoResume: 'Auto-resume previous conversation on startup',
      handoffQueued: 'Handoff brief queued for next turn',
      btnHandoff: 'Compact (/compact)',
      btnRollingOver: 'Compacting...',
      btnNewChat: 'New Chat (/clear)',
      secUsage: 'Usage & Ledger',
      btnRefreshUsage: 'Sync Official',
      btnSyncing: 'Syncing...',
      lblCurUsage: 'Current',
      lblWkUsage: 'Weekly',
      notSynced: 'Not synced',
      clickSync: 'Click Sync Official',
      syncedAt: 'Synced ',
      lastCheck: 'Checked ',
      quotaNoticePrefix: 'Quota notice: ',
      ledger5hLabel: '5h Local',
      ledgerTodayLabel: 'Today',
      secMcp: 'MCP Prefix',
      hintAutoSave: 'Auto-saved',
      hintSaving: 'Saving...',
      hintSaved: 'Saved',
      hintSaveErr: 'Save error',
      modeAlways: 'Always',
      modeFirstTurn: 'First Turn',
      modeManual: 'Manual',
      phAppName: 'Connected App Name (e.g. Local Shell Mcp)',
      chkTriggerChip: 'Trigger real @Chip popover',
      lblExtraPrefixAdv: 'Advanced: Extra Custom Prefix',
      optExtraFirst: 'First turn of new chat only',
      optExtraAlways: 'Every turn',
      phExtraPrefix: 'Optional extra instruction prefix...',
      secMediaHub: 'File Staging',
      btnOpenMediaDir: 'Folder',
      tipOpenMediaDir: 'Open local staging folder in file explorer',
      btnClearStaging: 'Clear',
      tipClearStaging: 'Clear all staged files',
      toastOpenedMediaDir: 'Opened staging folder',
      toastClearedStaging: 'Cleared file staging tray',
      toastDeletedStaged: 'Removed staged file',
      btnInjectItem: 'Inject',
      chkInjectGemini: 'Auto-inject',
      tipInjectGemini: 'Inject uploaded file into Gemini composer',
      chkAutoOpen: 'Auto-open',
      tipAutoOpen: 'Auto-open newly received images',
      dropTitle: 'Drop image / PDF / doc, click to pick, or Ctrl+V',
      dropSub: 'Staged in media\\ · copy @img / @attach or inject into Gemini',
      uploading: 'Staging ',
      savedFile: 'Staged',
      injectedOk: 'Injected into Gemini',
      toastInjected: 'Injected into Gemini & copied reference',
      toastSavedCopy: 'Staged & copied reference directive',
      mediaEmpty: 'Staging tray empty (files pasted in terminal also appear here)',
      copied: 'Copied ',
      copiedUrl: 'Copied file:/// link',
      toastCreatedProfile: 'Created profile ',
      toastSwitchedProfile: 'Switched to profile ',
      toastLaunchedBrowser: ' & launched browser',
      toastModelsRefreshed: 'Models refreshed',
      toastModelSwitched: 'Switched model to ',
      toastModeSwitched: 'Switched mode to ',
      toastUsageRefreshed: 'Official usage synced',
      toastNewChat: 'Opened new Gemini chat',
      toastHandoffDone: 'Handoff complete! Fresh chat ready.',
      toastNeedProfileId: 'Enter a profile ID (letters/numbers/-/_)',
      toastSelectModel: 'Select a model first',
      updateAvailable: (latest, cur) => `New version v${latest} available (current v${cur}) · run /update in CLI`,
      updateReleaseNotes: 'Release notes',
      extOutdated: (ver, minVer) => `Extension (${ver}) is older than v${minVer}`,
      btnReloadExt: '↻ Reload Extension',
      btnReloadingExt: 'Reloading...',
      toastExtReloaded: (v) => `Extension reloaded (${v})`,
      toastExtReloadFailed: 'Reload failed; please reload in chrome://extensions',
    },
  };

  let lang = localStorage.getItem('gwb_lang') || 'zh';
  if (!I18N[lang]) lang = 'zh';
  let theme = localStorage.getItem('gwb_theme') || 'dark';
  let langLocalOverrideUntil = 0;
  let themeLocalOverrideUntil = 0;
  let mcpOpen = localStorage.getItem('gwb_mcp_open') === '1';
  let currentState = null;
  let configDebounce = 0;
  let toastTimer = 0;
  let browserHidden = true;
  let latestUpdateInfo = null;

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
    const tokText = `~${formatCompactTokens(rawTok)} tok`;
    el.innerHTML = '';
    const k = document.createElement('span');
    k.className = 'ledger-key';
    k.textContent = label;

    const m = document.createElement('span');
    m.className = 'ledger-metrics';
    m.title = `${rawTok.toLocaleString()} tokens`;

    const s1 = document.createElement('span');
    s1.textContent = `${turns} ${tr('turnsUnit')}`;
    const sep1 = document.createElement('span');
    sep1.className = 'ledger-sep';
    sep1.textContent = '·';
    const s2 = document.createElement('span');
    s2.textContent = `${tools} ${tr('toolUnit')}`;
    const sep2 = document.createElement('span');
    sep2.className = 'ledger-sep';
    sep2.textContent = '·';
    const s3 = document.createElement('span');
    s3.textContent = tokText;

    m.append(s1, sep1, s2, sep2, s3);
    el.append(k, m);
  }

  function applyTheme(next) {
    theme = next === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('gwb_theme', theme);
  }

  function applyMcpCollapse(open) {
    mcpOpen = !!open;
    const card = $('mcpCard');
    const trigger = $('mcpToggleHeader');
    card.classList.toggle('open', mcpOpen);
    trigger.setAttribute('aria-expanded', mcpOpen ? 'true' : 'false');
    localStorage.setItem('gwb_mcp_open', mcpOpen ? '1' : '0');
  }

  function modeLabel(mode) {
    if (mode === 'first_turn') return tr('modeFirstTurn');
    if (mode === 'manual') return tr('modeManual');
    return tr('modeAlways');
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
    if (!res.ok) {
      throw new Error(data.detail || data.error || ('HTTP ' + res.status));
    }
    return data;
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

    // Header status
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

    renderUpdateBanners(st.update, st);

    // Profiles dropdown (only rebuild when not focused to avoid disrupting user)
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

    // Models dropdown (filter out non-model entries like "思考等级" and match short activeModel to "描述 — Name")
    const modelSel = $('modelSelect');
    const activeModel = ((ext && ext.active_model) || '').trim();
    const rawModels = (ext && ext.available_models) || [];
    const cleanModels = rawModels.filter((m) => {
      const s = String(m || '').trim();
      return s && !/^(?:thinking\s*level\b|思考等级|思考深度|思考级别)/i.test(s);
    });
    const matchesActiveModel = (entry, active) => {
      if (!entry || !active) return false;
      const e = String(entry).trim().toLowerCase();
      const a = String(active).trim().toLowerCase();
      if (e === a) return true;
      const parts = e.split('—').map((p) => p.trim());
      return parts.some((p) => p === a || p.replace(/\s*\(locked\)$/, '') === a);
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
    if (activeModel && !list.some((m) => matchesActiveModel(m, activeModel))) {
      list.unshift(activeModel);
    }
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

    // Thinking level segmented capsule (normalize Chinese/English labels like "低 — 快速、高效" -> "low")
    const normalizeThinkKey = (raw) => {
      const head = String(raw || '').split('—')[0].trim().toLowerCase();
      if (head === 'low' || head === '低') return 'low';
      if (head === 'medium' || head === 'med' || head === '中') return 'medium';
      if (head === 'high' || head === '高') return 'high';
      if (head === 'auto' || head === '自动') return 'auto';
      return head;
    };
    const rawThink = (ext && ext.thinking_level) || (st.config && st.config.thinking_level) || '';
    const liveThink = normalizeThinkKey(rawThink);
    const matchedThink = ['low', 'medium', 'high'].includes(liveThink);
    const thinkPill = $('thinkCurrent');
    if (!matchedThink && rawThink) {
      thinkPill.textContent = String(rawThink).split('—')[0].trim();
      thinkPill.classList.remove('hidden');
    } else {
      thinkPill.classList.add('hidden');
    }
    document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.think === liveThink);
    });

    // Chat / Task mode segmented capsule
    const liveMode = ((ext && ext.chat_mode) || (st.config && st.config.gemini_mode) || 'chat').toLowerCase();
    document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.chatmode === liveMode);
    });

    // Context meter
    const sess = st.session || {};
    const estTok = sess.est_total_tokens || 0;
    const hardTok = sess.hard_warn_tokens || 250000;
    let pct = sess.context_pct != null ? Number(sess.context_pct) : Math.min(100, Math.round((estTok / hardTok) * 100));
    if ((sess.turn_count || 0) > 0 && pct === 0) pct = 1;
    $('contextSummary').textContent = `${sess.turn_count || 0} ${tr('turnsUnit')} · ~${formatCompactTokens(estTok)} / ${formatCompactTokens(hardTok)}`;
    const bar = $('contextBar');
    bar.style.width = pct + '%';
    bar.className = 'meter-fill ' + (sess.guard_level === 'hard' ? 'hard' : sess.guard_level === 'soft' ? 'soft' : '');
    const colon = lang === 'zh' ? '：' : ': ';
    $('toolCardStat').textContent = `${tr('toolCards')}${colon}${sess.tool_card_count || 0}`;

    const handoffEl = $('handoffBadge');
    if (sess.has_pending_handoff) {
      handoffEl.textContent = tr('handoffQueued');
      handoffEl.classList.remove('hidden');
    } else {
      handoffEl.classList.add('hidden');
    }

    // Official Usage + Local Ledger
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

    const curPctEl = $('offCurPct');
    const curBarEl = $('offCurBar');
    const curSub = $('offCurReset');
    if (off.currentPct != null) {
      curPctEl.textContent = off.currentPct + '%';
      curPctEl.classList.remove('is-empty');
      curBarEl.style.width = Math.min(100, off.currentPct) + '%';
      curBarEl.className = 'meter-fill ' + (off.currentPct >= 90 ? 'hard' : off.currentPct >= 70 ? 'soft' : '');
      const txt = off.currentReset || (off.fetchedAt ? tr('syncedAt') + formatLocalTime(off.fetchedAt) : '');
      curSub.textContent = txt || tr('notSynced');
      curSub.title = txt;
    } else {
      curPctEl.textContent = '—';
      curPctEl.classList.add('is-empty');
      curBarEl.style.width = '0%';
      curBarEl.className = 'meter-fill';
      const txt = off.fetchedAt ? tr('lastCheck') + formatLocalTime(off.fetchedAt) : tr('notSynced');
      curSub.textContent = txt;
      curSub.title = txt;
    }

    const wkPctEl = $('offWkPct');
    const wkBarEl = $('offWkBar');
    const wkSub = $('offWkReset');
    if (off.weeklyPct != null) {
      wkPctEl.textContent = off.weeklyPct + '%';
      wkPctEl.classList.remove('is-empty');
      wkBarEl.style.width = Math.min(100, off.weeklyPct) + '%';
      wkBarEl.className = 'meter-fill ' + (off.weeklyPct >= 90 ? 'hard' : off.weeklyPct >= 70 ? 'soft' : '');
      const txt = off.weeklyReset || (off.fetchedAt ? tr('syncedAt') + formatLocalTime(off.fetchedAt) : '');
      wkSub.textContent = txt || tr('clickSync');
      wkSub.title = txt;
    } else {
      wkPctEl.textContent = '—';
      wkPctEl.classList.add('is-empty');
      wkBarEl.style.width = '0%';
      wkBarEl.className = 'meter-fill';
      const txt = off.fetchedAt ? tr('lastCheck') + formatLocalTime(off.fetchedAt) : tr('clickSync');
      wkSub.textContent = txt;
      wkSub.title = txt;
    }

    // Full-width note/error banner when official usage has a note or error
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

    // MCP Prefix controls
    const mcp = (st.config && st.config.mcp_prefix) || {};
    const mode = mcp.mode || 'always';
    $('mcpModeSummary').textContent = modeLabel(mode);
    document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === mode);
    });
    if (document.activeElement !== $('cfgAppName')) $('cfgAppName').value = mcp.app_name || 'Local Shell Mcp';
    if (document.activeElement !== $('cfgChipQuery')) $('cfgChipQuery').value = mcp.chip_query || 'Local';
    $('cfgTriggerChip').checked = mcp.trigger_chip !== false;
    $('cfgExtraScope').value = mcp.extra_prefix_scope || 'first_turn';
    if (document.activeElement !== $('cfgExtraPrefix')) $('cfgExtraPrefix').value = mcp.extra_prefix || '';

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
      marker.title = `${tr('lblHandoffThreshold')}: ${thrPct}%`;
    }
    $('cfgArchiveOld').checked = cgCfg.archive_old_chat !== false;
    $('cfgDeleteOld').checked = !!cgCfg.delete_old_chat_after_handoff;
    $('cfgAutoResume').checked = cgCfg.auto_resume_last_chat !== false;
    $('mediaCount').textContent = st.media_count || 0;
  }

  function scheduleSaveConfig() {
    clearTimeout(configDebounce);
    $('saveHint').textContent = tr('hintSaving');
    configDebounce = setTimeout(async () => {
      const activeSeg = document.querySelector('#modeSegmented .seg-btn.active');
      const mode = activeSeg ? activeSeg.dataset.mode : 'always';
      const appName = $('cfgAppName').value.trim() || 'Local Shell Mcp';
      const chipQuery = $('cfgChipQuery').value.trim() || 'Local';
      $('mcpModeSummary').textContent = modeLabel(mode);
      try {
        const updated = await api('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ui: { language: lang },
            mcp_prefix: {
              mode: mode,
              app_name: appName,
              chip_query: chipQuery,
              trigger_chip: $('cfgTriggerChip').checked,
              fallback_plain_prefix: '@' + appName + ' ',
              extra_prefix: $('cfgExtraPrefix').value,
              extra_prefix_scope: $('cfgExtraScope').value,
            },
            media: {
              auto_open_image: $('cfgAutoOpenMedia').checked,
            },
            context_guard: {
              auto_handoff: $('cfgAutoHandoff').checked,
              auto_handoff_threshold_pct: Number($('cfgHandoffThreshold').value) || 60,
              retain_recent_pct: Number($('cfgRetainRecent').value),
              archive_old_chat: $('cfgArchiveOld').checked,
              delete_old_chat_after_handoff: $('cfgDeleteOld').checked,
              auto_resume_last_chat: $('cfgAutoResume').checked,
            },
          }),
        });
        renderState(updated);
        $('saveHint').textContent = tr('hintSaved');
      } catch (err) {
        $('saveHint').textContent = tr('hintSaveErr');
        showToast(err.message, true);
      }
    }, 300);
  }

  async function loadMedia() {
    try {
      const data = await api('/api/media');
      renderMedia(data.items || []);
    } catch (e) { /* ignore */ }
  }

  function formatFileSize(bytes) {
    const n = Number(bytes) || 0;
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    if (n >= 1024) return Math.max(1, Math.round(n / 1024)) + ' KB';
    return n + ' B';
  }

  function fileExtBadge(filename, mime) {
    const m = String(mime || '').toLowerCase();
    const ext = (String(filename || '').split('.').pop() || '').toUpperCase();
    if (m === 'application/pdf' || ext === 'PDF') return { text: 'PDF', cls: 'badge-pdf' };
    if (['DOC', 'DOCX', 'RTF'].includes(ext)) return { text: 'DOC', cls: 'badge-doc' };
    if (['XLS', 'XLSX', 'CSV'].includes(ext)) return { text: ext === 'CSV' ? 'CSV' : 'XLS', cls: 'badge-xls' };
    if (['PPT', 'PPTX'].includes(ext)) return { text: 'PPT', cls: 'badge-ppt' };
    if (m.startsWith('video/') || ['MP4', 'WEBM'].includes(ext)) return { text: 'VID', cls: 'badge-vid' };
    return { text: (ext || 'FILE').slice(0, 4), cls: 'badge-txt' };
  }

  function renderMedia(items) {
    $('mediaCount').textContent = items.length;
    const list = $('mediaGrid');
    if (!items.length) {
      list.innerHTML = `<div class="empty-state">${tr('mediaEmpty')}</div>`;
      return;
    }
    list.innerHTML = '';
    items.slice(0, 24).forEach((item) => {
      const row = document.createElement('div');
      row.className = 'staged-row';
      const mime = String(item.mime_type || '').toLowerCase();
      const isImage = mime.startsWith('image/') || item.kind === 'image';
      const isVideo = mime.startsWith('video/') || item.kind === 'video';

      if (isImage) {
        const thumb = document.createElement('img');
        thumb.className = 'staged-thumb';
        thumb.src = item.http_url;
        thumb.alt = item.alt || item.filename;
        thumb.title = item.path;
        thumb.onclick = () => api('/api/media/open', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: item.filename }),
        }).catch(() => window.open(item.http_url, '_blank'));
        row.appendChild(thumb);
      } else {
        const bInfo = fileExtBadge(item.alt || item.filename, mime);
        const badge = document.createElement('div');
        badge.className = 'staged-badge ' + bInfo.cls;
        badge.textContent = bInfo.text;
        badge.title = item.path;
        badge.onclick = () => api('/api/media/open', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: item.filename }),
        }).catch(() => {});
        row.appendChild(badge);
      }

      const info = document.createElement('div');
      info.className = 'staged-info';
      const nameEl = document.createElement('div');
      nameEl.className = 'staged-name';
      nameEl.textContent = item.alt || item.filename;
      nameEl.title = item.path;
      const metaEl = document.createElement('div');
      metaEl.className = 'staged-meta';
      metaEl.textContent = `${formatFileSize(item.size_bytes)} · ${formatLocalTime(item.created_at)}`;
      info.append(nameEl, metaEl);
      row.appendChild(info);

      const acts = document.createElement('div');
      acts.className = 'staged-actions';

      const tagPrefix = isImage ? '@img' : (isVideo ? '@video' : '@attach');
      const btnRef = document.createElement('button');
      btnRef.className = 'btn btn-ghost staged-btn';
      btnRef.textContent = '@';
      btnRef.title = tagPrefix;
      btnRef.onclick = () => {
        const d = item.path.includes(' ') ? `${tagPrefix}:"${item.path}"` : `${tagPrefix}:${item.path}`;
        navigator.clipboard.writeText(d).then(() => showToast(tr('copied') + d));
      };

      const btnInj = document.createElement('button');
      btnInj.className = 'btn btn-ghost staged-btn';
      btnInj.textContent = tr('btnInjectItem');
      btnInj.onclick = async () => {
        btnInj.disabled = true;
        try {
          const r = await api('/api/media/inject', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: item.filename }),
          });
          showToast(r.ok ? tr('injectedOk') : (r.error || 'Inject failed'), !r.ok);
        } catch (err) {
          showToast(err.message, true);
        } finally {
          btnInj.disabled = false;
        }
      };

      const btnDel = document.createElement('button');
      btnDel.className = 'btn btn-ghost staged-btn staged-del';
      btnDel.textContent = '×';
      btnDel.title = 'Remove';
      btnDel.onclick = async () => {
        try {
          await api('/api/media/' + encodeURIComponent(item.filename), { method: 'DELETE' });
          showToast(tr('toastDeletedStaged'));
          loadMedia();
        } catch (err) {
          showToast(err.message, true);
        }
      };

      acts.append(btnRef, btnInj, btnDel);
      row.appendChild(acts);
      list.appendChild(row);
    });
  }

  async function uploadFile(file) {
    if (!file) return;
    const fb = $('uploadFeedback');
    fb.textContent = tr('uploading') + (file.name || 'image') + '...';
    fb.classList.remove('hidden');

    const fd = new FormData();
    fd.append('file', file, file.name || 'pasted.png');
    fd.append('inject', $('chkInjectComposer').checked ? 'true' : 'false');

    try {
      const res = await api('/api/media/upload', { method: 'POST', body: fd });
      const dir = res.img_directive || '';
      fb.innerHTML = `${tr('savedFile')} <code>${res.item.filename}</code>` +
        (res.injected ? ` · <strong>${tr('injectedOk')}</strong>` : (res.inject_error ? ` · (${res.inject_error})` : '')) +
        (dir ? `<br/><code>${dir}</code>` : '');
      if (dir && navigator.clipboard) {
        navigator.clipboard.writeText(dir).catch(() => {});
      }
      showToast(res.injected ? tr('toastInjected') : tr('toastSavedCopy'));
      loadMedia();
    } catch (err) {
      fb.textContent = err.message;
      showToast(err.message, true);
    }
  }

  // Theme toggle (syncs with terminal TUI via /api/config)
  $('btnThemeToggle').onclick = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    themeLocalOverrideUntil = Date.now() + 2500;
    applyTheme(next);
    if (currentState) {
      currentState.config = currentState.config || {};
      currentState.config.ui = currentState.config.ui || {};
      currentState.config.ui.theme = next;
    }
    api('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui: { theme: next } }),
    })
      .then((updated) => {
        themeLocalOverrideUntil = 0;
        renderState(updated);
      })
      .catch(() => {
        themeLocalOverrideUntil = 0;
      });
  };

  // Open local staging folder & clear staging tray
  const btnOpenMediaDir = $('btnOpenMediaDir');
  if (btnOpenMediaDir) {
    btnOpenMediaDir.onclick = async () => {
      try {
        const res = await api('/api/media/open-folder', { method: 'POST' });
        if (res.ok) showToast(tr('toastOpenedMediaDir'));
        else showToast(res.error || 'Failed to open folder', true);
      } catch (err) {
        showToast(err.message, true);
      }
    };
  }

  const btnClearStaging = $('btnClearStaging');
  if (btnClearStaging) {
    btnClearStaging.onclick = async () => {
      try {
        await api('/api/media/clear', { method: 'POST' });
        showToast(tr('toastClearedStaging'));
        loadMedia();
      } catch (err) {
        showToast(err.message, true);
      }
    };
  }

  // MCP collapsible drawer
  $('mcpToggleHeader').onclick = () => applyMcpCollapse(!mcpOpen);

  // Hide / Show Gemini browser window
  $('btnToggleBrowser').onclick = async () => {
    const action = browserHidden ? 'show' : 'hide';
    try {
      const res = await api('/api/browser/visibility', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      });
      if (res.ok) {
        browserHidden = !!res.hidden;
        $('txtToggleBrowser').textContent = browserHidden ? tr('btnShowBrowser') : tr('btnHideBrowser');
        $('btnToggleBrowser').classList.toggle('active', browserHidden);
        showToast(browserHidden ? tr('toastBrowserHidden') : tr('toastBrowserShown'));
      } else {
        showToast(res.error || 'No browser window found', true);
      }
    } catch (err) {
      showToast(err.message, true);
    }
  };

  // Language switcher (syncs with terminal TUI via /api/config)
  $('btnLangToggle').onclick = () => {
    const nextLang = lang === 'zh' ? 'en' : 'zh';
    lang = nextLang;
    langLocalOverrideUntil = Date.now() + 2500;
    localStorage.setItem('gwb_lang', nextLang);
    if (currentState) {
      currentState.config = currentState.config || {};
      currentState.config.ui = currentState.config.ui || {};
      currentState.config.ui.language = nextLang;
    }
    applyStaticI18n();
    if (currentState) renderState(currentState);
    loadMedia();
    api('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui: { language: nextLang } }),
    })
      .then((updated) => {
        langLocalOverrideUntil = 0;
        renderState(updated);
      })
      .catch(() => {
        langLocalOverrideUntil = 0;
      });
  };

  // Instant Profile switch on select change
  $('profileSelect').onchange = async () => {
    const sel = $('profileSelect');
    const id = sel.value;
    if (!id) return;
    sel.classList.add('is-busy');
    try {
      const res = await api('/api/profiles/switch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id, launch: true }),
      });
      sel.blur();
      renderState(res.state);
      showToast(tr('toastSwitchedProfile') + id + (res.launched ? tr('toastLaunchedBrowser') : ''));
    } catch (err) {
      showToast(err.message, true);
    } finally {
      sel.classList.remove('is-busy');
    }
  };

  // Instant Model switch on select change
  $('modelSelect').onchange = async () => {
    const sel = $('modelSelect');
    const target = sel.value;
    if (!target) return showToast(tr('toastSelectModel'), true);
    sel.classList.add('is-busy');
    try {
      const res = await api('/api/models/switch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target: target }),
      });
      sel.blur();
      renderState(res.state);
      showToast(res.ok ? tr('toastModelSwitched') + target : ((res.result && res.result.error) || 'Failed'), !res.ok);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      sel.classList.remove('is-busy');
    }
  };

  // Refresh models
  $('btnRefreshModels').onclick = async () => {
    const btn = $('btnRefreshModels');
    btn.classList.add('spinning');
    btn.disabled = true;
    try {
      const res = await api('/api/models/list', { method: 'POST' });
      renderState(res.state);
      const r = res.result || {};
      if (r.error) {
        showToast(r.error, true);
      } else if (!Array.isArray(r.models) || !r.models.length) {
        showToast(lang === 'zh' ? '未读取到模型列表（请确认 Gemini /app 页面已打开）' : 'No models read (ensure Gemini /app tab is open)', true);
      } else {
        showToast(tr('toastModelsRefreshed'));
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.classList.remove('spinning');
      btn.disabled = false;
    }
  };

  // Thinking level switcher
  document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((btn) => {
    btn.onclick = async () => {
      const target = btn.dataset.think;
      document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => {
        b.classList.toggle('active', b === btn);
      });
      try {
        const res = await api('/api/thinking/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target }),
        });
        renderState(res.state);
        showToast(res.ok ? tr('toastThinkSwitched') + target : ((res.result && res.result.error) || 'Failed'), !res.ok);
      } catch (err) {
        if (currentState) renderState(currentState);
        showToast(err.message, true);
      }
    };
  });

  // Chat / Task mode switcher
  document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((btn) => {
    btn.onclick = async () => {
      const target = btn.dataset.chatmode;
      document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((b) => {
        b.classList.toggle('active', b === btn);
      });
      try {
        const res = await api('/api/mode/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target }),
        });
        renderState(res.state);
        showToast(res.ok ? tr('toastModeSwitched') + target.toUpperCase() : ((res.result && res.result.error) || 'Failed'), !res.ok);
      } catch (err) {
        if (currentState) renderState(currentState);
        showToast(err.message, true);
      }
    };
  });

  // MCP mode segmented control
  document.querySelectorAll('#modeSegmented .seg-btn').forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      scheduleSaveConfig();
    };
  });

  ['cfgAppName', 'cfgChipQuery', 'cfgExtraPrefix'].forEach((id) => {
    $(id).addEventListener('input', scheduleSaveConfig);
  });
  ['cfgTriggerChip', 'cfgExtraScope', 'cfgAutoOpenMedia', 'cfgAutoHandoff', 'cfgArchiveOld', 'cfgDeleteOld', 'cfgAutoResume'].forEach((id) => {
    $(id).addEventListener('change', scheduleSaveConfig);
  });
  $('cfgHandoffThreshold').addEventListener('input', () => {
    const v = $('cfgHandoffThreshold').value;
    $('valHandoffThreshold').textContent = v + '%';
    const marker = $('contextThresholdMarker');
    if (marker) marker.style.left = v + '%';
    scheduleSaveConfig();
  });
  $('cfgRetainRecent').addEventListener('input', () => {
    $('valRetainRecent').textContent = $('cfgRetainRecent').value + '%';
    scheduleSaveConfig();
  });

  // Add profile toggle & create
  $('btnToggleAddProfile').onclick = () => {
    const box = $('addProfileBox');
    const willOpen = box.classList.contains('hidden');
    box.classList.toggle('hidden');
    if (willOpen) $('newProfileId').focus();
  };
  $('btnCancelAddProfile').onclick = () => $('addProfileBox').classList.add('hidden');

  $('btnCreateProfile').onclick = async () => {
    const id = $('newProfileId').value.trim();
    if (!id) return showToast(tr('toastNeedProfileId'), true);
    try {
      const st = await api('/api/profiles/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: id,
          label: $('newProfileLabel').value.trim() || id,
          mcp_app_name: $('newProfileApp').value.trim() || 'Local Shell Mcp',
          chip_query: $('newProfileChip').value.trim() || 'Local',
        }),
      });
      renderState(st);
      $('newProfileId').value = '';
      $('newProfileLabel').value = '';
      $('addProfileBox').classList.add('hidden');
      showToast(tr('toastCreatedProfile') + id);
    } catch (err) {
      showToast(err.message, true);
    }
  };

  $('btnRefreshUsage').onclick = async () => {
    const btn = $('btnRefreshUsage');
    btn.disabled = true;
    btn.textContent = tr('btnSyncing');
    try {
      const res = await api('/api/usage/refresh', { method: 'POST' });
      renderState(res.state);
      showToast(tr('toastUsageRefreshed'));
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = tr('btnRefreshUsage');
    }
  };

  $('btnNewChat').onclick = async () => {
    try {
      const res = await api('/api/session/new', { method: 'POST' });
      renderState(res.state);
      showToast(tr('toastNewChat'));
    } catch (err) {
      showToast(err.message, true);
    }
  };

  $('btnHandoff').onclick = async () => {
    const btn = $('btnHandoff');
    btn.disabled = true;
    btn.textContent = tr('btnRollingOver');
    try {
      const res = await api('/api/session/handoff', { method: 'POST' });
      renderState(res.state);
      showToast(res.ok ? tr('toastHandoffDone') : (res.error || 'Failed'), !res.ok);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = tr('btnHandoff');
    }
  };

  // Drag & Drop + Paste
  const dz = $('dropZone');
  dz.onclick = () => $('fileInput').click();
  dz.onkeydown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      $('fileInput').click();
    }
  };
  $('fileInput').onchange = (e) => {
    if (e.target.files && e.target.files[0]) uploadFile(e.target.files[0]);
    e.target.value = '';
  };
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]);
  });
  window.addEventListener('paste', (e) => {
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const it of items) {
      if (it.type && it.type.startsWith('image/')) {
        const f = it.getAsFile();
        if (f) {
          e.preventDefault();
          uploadFile(f);
          break;
        }
      }
    }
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

  function renderUpdateBanners(upd, st) {
    if (upd) latestUpdateInfo = upd;
    const info = upd || latestUpdateInfo;
    const updEl = $('updateBanner');
    if (updEl) {
      if (info && info.has_update && info.latest_version && !info.disabled) {
        const cur = info.current_version || (st && st.bridge_version) || '';
        const text = typeof tr('updateAvailable') === 'function'
          ? tr('updateAvailable')(info.latest_version, cur)
          : `v${info.latest_version}`;
        updEl.innerHTML = '';
        updEl.appendChild(document.createTextNode(text + ' '));
        if (info.release_url) {
          const a = document.createElement('a');
          a.href = info.release_url;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = tr('updateReleaseNotes');
          updEl.appendChild(a);
        }
        updEl.classList.remove('hidden');
      } else {
        updEl.classList.add('hidden');
      }
    }

    const extEl = $('extOutdatedBanner');
    if (extEl && st) {
      if (st.extension_connected && st.extension_outdated && st.extension) {
        const msg = typeof tr('extOutdated') === 'function'
          ? tr('extOutdated')(st.extension.version || '?', st.min_extension_version || '')
          : 'Extension outdated';
        extEl.innerHTML = '';
        const span = document.createElement('span');
        span.textContent = msg;
        const btn = document.createElement('button');
        btn.className = 'notice-btn';
        btn.textContent = tr('btnReloadExt');
        btn.onclick = async () => {
          btn.disabled = true;
          btn.textContent = tr('btnReloadingExt');
          try {
            const res = await api('/api/extension/reload', { method: 'POST' });
            if (res && res.ok && res.reconnected) {
              showToast(typeof tr('toastExtReloaded') === 'function' ? tr('toastExtReloaded')(res.new_version || '') : 'Reloaded');
              api('/api/state').then(renderState).catch(() => {});
            } else {
              showToast((res && res.error) || tr('toastExtReloadFailed'), true);
              btn.disabled = false;
              btn.textContent = tr('btnReloadExt');
            }
          } catch (e) {
            showToast(tr('toastExtReloadFailed'), true);
            btn.disabled = false;
            btn.textContent = tr('btnReloadExt');
          }
        };
        extEl.appendChild(span);
        extEl.appendChild(btn);
        extEl.classList.remove('hidden');
      } else {
        extEl.classList.add('hidden');
      }
    }
  }

  applyTheme(theme);
  applyMcpCollapse(mcpOpen);
  applyStaticI18n();
  api('/api/state').then(renderState).catch(() => {});
  api('/api/update/check').then((upd) => renderUpdateBanners(upd, currentState)).catch(() => {});
  loadMedia();
  connectCompanionWS();
})();
