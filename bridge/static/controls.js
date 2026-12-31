(function () {
  'use strict';

  window.GWB_bindControls = function (ctx) {
    const { $, api, tr, showToast, renderState, loadMedia, getState, setState, modeLabel } = ctx;
    let configDebounce = 0;

    function scheduleSaveConfig() {
      clearTimeout(configDebounce);
      $('saveHint').textContent = tr('hintSaving');
      configDebounce = setTimeout(async () => {
        const activeSeg = document.querySelector('#modeSegmented .seg-btn.active');
        const mode = activeSeg ? activeSeg.dataset.mode : 'smart';
        const enabled = $('cfgMcpEnabled') ? $('cfgMcpEnabled').checked : true;
        const appName = $('cfgAppName').value.trim() || 'Local Shell Mcp';
        const chipQuery = $('cfgChipQuery').value.trim() || 'Local';
        const activeWinBtn = document.querySelector('#contextWindowSegmented .seg-btn.active');
        const stNow = getState().currentState;
        const curHardTok = (stNow && stNow.session && stNow.session.hard_warn_tokens) || 250000;
        const hardWarnTokens = activeWinBtn ? Number(activeWinBtn.dataset.window) : Number(curHardTok);
        try {
          const updated = await api('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              ui: { language: getState().lang },
              mcp_prefix: {
                enabled, mode, app_name: appName, chip_query: chipQuery,
                trigger_chip: $('cfgTriggerChip').checked,
                fallback_plain_prefix: '@' + appName + ' ',
                extra_prefix: $('cfgExtraPrefix').value,
                extra_prefix_scope: $('cfgExtraScope').value,
              },
              media: { auto_open_image: $('cfgAutoOpenMedia').checked },
              context_guard: {
                hard_warn_tokens: hardWarnTokens,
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

    function renderExtOutdatedBanner(st) {
      const extEl = $('extOutdatedBanner');
      if (!extEl || !st) return;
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
        extEl.append(span, btn);
        extEl.classList.remove('hidden');
      } else {
        extEl.classList.add('hidden');
      }
    }

    $('btnThemeToggle').onclick = () => {
      const next = getState().theme === 'dark' ? 'light' : 'dark';
      setState({ themeLocalOverrideUntil: Date.now() + 2500 });
      ctx.applyTheme(next);
      const cur = getState().currentState;
      if (cur) {
        cur.config = cur.config || {};
        cur.config.ui = cur.config.ui || {};
        cur.config.ui.theme = next;
      }
      api('/api/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ui: { theme: next } }) })
        .then((updated) => { setState({ themeLocalOverrideUntil: 0 }); renderState(updated); })
        .catch(() => { setState({ themeLocalOverrideUntil: 0 }); });
    };

    $('mcpToggleHeader').onclick = () => ctx.applyMcpCollapse(!getState().mcpOpen);

    $('btnToggleBrowser').onclick = async () => {
      try {
        const res = await api('/api/browser/visibility', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: getState().browserHidden ? 'show' : 'hide' }),
        });
        if (res.ok) {
          const hidden = !!res.hidden;
          setState({ browserHidden: hidden });
          $('txtToggleBrowser').textContent = hidden ? tr('btnShowBrowser') : tr('btnHideBrowser');
          $('btnToggleBrowser').classList.toggle('active', hidden);
          showToast(hidden ? tr('toastBrowserHidden') : tr('toastBrowserShown'));
        } else {
          showToast(res.error || 'No browser window found', true);
        }
      } catch (err) { showToast(err.message, true); }
    };

    const btnPin = $('btnPinWindow');
    if (btnPin) {
      btnPin.onclick = async () => {
        btnPin.disabled = true;
        try {
          const res = await api('/api/companion/pin', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'toggle' }),
          });
          if (res.ok) {
            const pinned = !!res.pinned;
            ctx.applyPinState(pinned);
            showToast(pinned ? tr('toastPinned') : tr('toastUnpinned'));
          } else {
            showToast(res.error || 'Failed to pin window', true);
          }
        } catch (err) {
          showToast(err.message, true);
        } finally {
          btnPin.disabled = false;
        }
      };
    }

    $('btnLangToggle').onclick = () => {
      const nextLang = getState().lang === 'zh' ? 'en' : 'zh';
      setState({ lang: nextLang, langLocalOverrideUntil: Date.now() + 2500 });
      localStorage.setItem('gwb_lang', nextLang);
      const cur = getState().currentState;
      if (cur) {
        cur.config = cur.config || {};
        cur.config.ui = cur.config.ui || {};
        cur.config.ui.language = nextLang;
      }
      ctx.applyStaticI18n();
      if (cur) renderState(cur);
      loadMedia();
      api('/api/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ui: { language: nextLang } }) })
        .then((updated) => { setState({ langLocalOverrideUntil: 0 }); renderState(updated); })
        .catch(() => { setState({ langLocalOverrideUntil: 0 }); });
    };

    $('profileSelect').onchange = async () => {
      const sel = $('profileSelect');
      const id = sel.value;
      if (!id) return;
      sel.classList.add('is-busy');
      try {
        const res = await api('/api/profiles/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, launch: true }) });
        sel.blur();
        renderState(res.state);
        showToast(tr('toastSwitchedProfile') + id + (res.launched ? tr('toastLaunchedBrowser') : ''));
      } catch (err) { showToast(err.message, true); } finally { sel.classList.remove('is-busy'); }
    };

    $('modelSelect').onchange = async () => {
      const sel = $('modelSelect');
      const target = sel.value;
      if (!target) return showToast(tr('toastSelectModel'), true);
      sel.classList.add('is-busy');
      try {
        const res = await api('/api/models/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target }) });
        sel.blur();
        renderState(res.state);
        showToast(res.ok ? tr('toastModelSwitched') + target : ((res.result && res.result.error) || 'Failed'), !res.ok);
      } catch (err) { showToast(err.message, true); } finally { sel.classList.remove('is-busy'); }
    };

    $('btnRefreshModels').onclick = async () => {
      const btn = $('btnRefreshModels');
      btn.classList.add('spinning');
      btn.disabled = true;
      try {
        const res = await api('/api/models/list', { method: 'POST' });
        renderState(res.state);
        const r = res.result || {};
        if (r.error) showToast(r.error, true);
        else if (!Array.isArray(r.models) || !r.models.length) {
          showToast(getState().lang === 'zh' ? '未读取到模型列表（请确认 Gemini /app 页面已打开）' : 'No models read (ensure Gemini /app tab is open)', true);
        } else showToast(tr('toastModelsRefreshed'));
      } catch (err) { showToast(err.message, true); } finally { btn.classList.remove('spinning'); btn.disabled = false; }
    };

    document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((btn) => {
      btn.onclick = async () => {
        if (btn.disabled) return;
        const target = btn.dataset.think;
        document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
        try {
          const res = await api('/api/thinking/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target }) });
          renderState(res.state);
          showToast(res.ok ? tr('toastThinkSwitched') + target : ((res.result && res.result.error) || 'Failed'), !res.ok);
        } catch (err) {
          if (getState().currentState) renderState(getState().currentState);
          showToast(err.message, true);
        }
      };
    });

    document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((btn) => {
      btn.onclick = async () => {
        const target = btn.dataset.chatmode;
        document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
        const thinkSeg = $('thinkingSegmented');
        const nextTask = target === 'task';
        if (thinkSeg) {
          thinkSeg.classList.toggle('is-disabled', nextTask);
          thinkSeg.title = nextTask ? tr('tipThinkTaskDisabled') : '';
        }
        document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => {
          b.disabled = nextTask;
          if (nextTask) b.classList.remove('active');
        });
        try {
          const res = await api('/api/mode/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target }) });
          renderState(res.state);
          showToast(res.ok ? tr('toastModeSwitched') + target.toUpperCase() : ((res.result && res.result.error) || 'Failed'), !res.ok);
        } catch (err) {
          if (getState().currentState) renderState(getState().currentState);
          showToast(err.message, true);
        }
      };
    });

    document.querySelectorAll('#modeSegmented .seg-btn').forEach((btn) => {
      btn.onclick = () => {
        document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        scheduleSaveConfig();
      };
    });

    document.querySelectorAll('#contextWindowSegmented .seg-btn').forEach((btn) => {
      btn.onclick = () => {
        document.querySelectorAll('#contextWindowSegmented .seg-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        scheduleSaveConfig();
      };
    });

    ['cfgAppName', 'cfgChipQuery', 'cfgExtraPrefix'].forEach((id) => $(id).addEventListener('input', scheduleSaveConfig));
    ['cfgMcpEnabled', 'cfgTriggerChip', 'cfgExtraScope', 'cfgAutoOpenMedia', 'cfgAutoHandoff', 'cfgArchiveOld', 'cfgDeleteOld', 'cfgAutoResume'].forEach((id) => {
      if ($(id)) $(id).addEventListener('change', scheduleSaveConfig);
    });

    const btnProbeMcp = $('btnProbeMcp');
    if (btnProbeMcp) {
      btnProbeMcp.onclick = async () => {
        btnProbeMcp.disabled = true;
        btnProbeMcp.textContent = tr('btnProbingMcp');
        try {
          const res = await api('/api/mcp/probe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
          if (res.state) renderState(res.state);
          const p = res.probe || {};
          if (p.skipped) showToast(tr('toastMcpProbeSkipped'), true);
          else if (p.available) showToast(tr('toastMcpProbeOk'));
          else showToast(tr('toastMcpProbeMissing'), true);
        } catch (err) {
          showToast(err.message, true);
        } finally {
          btnProbeMcp.disabled = false;
          btnProbeMcp.textContent = tr('btnProbeMcp');
        }
      };
    }

    const btnRestartMcp = $('btnRestartMcp');
    if (btnRestartMcp) {
      btnRestartMcp.onclick = async () => {
        btnRestartMcp.disabled = true;
        btnRestartMcp.textContent = tr('btnRestartingMcp');
        try {
          const res = await api('/api/mcp/restart', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
          if (res.state) renderState(res.state);
          showToast(tr('toastMcpRestarted'));
        } catch (err) {
          showToast(err.message, true);
        } finally {
          btnRestartMcp.disabled = false;
          btnRestartMcp.textContent = tr('btnRestartMcp');
        }
      };
    }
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
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            id, label: $('newProfileLabel').value.trim() || id,
            mcp_app_name: $('newProfileApp').value.trim() || 'Local Shell Mcp',
            chip_query: $('newProfileChip').value.trim() || 'Local',
          }),
        });
        renderState(st);
        $('newProfileId').value = '';
        $('newProfileLabel').value = '';
        $('addProfileBox').classList.add('hidden');
        showToast(tr('toastCreatedProfile') + id);
      } catch (err) { showToast(err.message, true); }
    };

    $('btnRefreshUsage').onclick = async () => {
      const btn = $('btnRefreshUsage');
      btn.disabled = true;
      btn.textContent = tr('btnSyncing');
      try {
        const res = await api('/api/usage/refresh', { method: 'POST' });
        renderState(res.state);
        showToast(tr('toastUsageRefreshed'));
      } catch (err) { showToast(err.message, true); } finally { btn.disabled = false; btn.textContent = tr('btnRefreshUsage'); }
    };

    $('btnNewChat').onclick = async () => {
      try {
        const res = await api('/api/session/new', { method: 'POST' });
        renderState(res.state);
        showToast(tr('toastNewChat'));
      } catch (err) { showToast(err.message, true); }
    };

    $('btnHandoff').onclick = async () => {
      const btn = $('btnHandoff');
      btn.disabled = true;
      btn.textContent = tr('btnRollingOver');
      try {
        const res = await api('/api/session/handoff', { method: 'POST' });
        renderState(res.state);
        showToast(res.ok ? tr('toastHandoffDone') : (res.error || 'Failed'), !res.ok);
      } catch (err) { showToast(err.message, true); } finally { btn.disabled = false; btn.textContent = tr('btnHandoff'); }
    };

    return { renderExtOutdatedBanner };
  };
})();
