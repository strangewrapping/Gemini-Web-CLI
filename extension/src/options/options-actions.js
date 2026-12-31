/*
 * Always Allow Auto-Confirm — Options page actions (tab test, picker, permissions, import/export, save)
 */
(function (root) {
  'use strict';

  function createOptionsActions(ctx) {
    const Config = ctx.Config;
    const state = ctx.state;
    const t = ctx.t;

    async function ensureCoreInjected(tabId) {
      await chrome.scripting.executeScript({
        target: { tabId: tabId },
        files: ['src/content/core.js']
      });
    }

    async function testRule(rule, presetTab) {
      const tab = presetTab || (await ctx.getTargetTab(rule));
      if (!tab) {
        ctx.toast(t('options.toast.noAuthorizedTab'));
        return;
      }
      try {
        await ensureCoreInjected(tab.id);
        const [out] = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: function (rule, safety) {
            const C = globalThis.AACore;
            if (!C) return { error: 'core-not-loaded' };
            const res = C.findTarget(document, rule, safety);
            return {
              url: location.href,
              found: !!res.target,
              target: res.target ? {
                text: res.text,
                strategy: res.strategy && (res.strategy.id || res.strategy.type),
                path: C.describe(res.target),
                alternatives: res.alternatives || 0
              } : null,
              containers: res.containers,
              tried: res.tried,
              rejected: res.rejected.slice(0, 10).map(function (r) {
                return { path: r.path, reason: r.reason, strategy: r.strategy };
              })
            };
          },
          args: [JSON.parse(JSON.stringify(rule)), JSON.parse(JSON.stringify(state.draft.safety))]
        });
        ctx.showLog({ tab: tab.title || tab.url, rule: rule.name, result: out && out.result }, true);
        if (out && out.result && out.result.found) {
          ctx.toast(t('options.toast.hit', { text: out.result.target.text || t('options.toast.hitButtonFallback') }));
        } else {
          ctx.toast(t('options.toast.noHitSwitched'));
        }
      } catch (e) {
        ctx.showLog(t('options.log.testFailed', { err: e && e.message ? e.message : e }), true);
      }
    }

    function pickElementInPage(timeoutMs, tipText) {
      return new Promise(function (resolve) {
        const OLD = document.getElementById('__aa_picker__');
        if (OLD) OLD.remove();

        const layer = document.createElement('div');
        layer.id = '__aa_picker__';
        layer.style.cssText = 'position:fixed;inset:0;z-index:2147483646;pointer-events:none;';

        const hl = document.createElement('div');
        hl.style.cssText = 'position:fixed;border:2px solid #0f62fe;background:rgba(15,98,254,.12);border-radius:4px;pointer-events:none;z-index:2147483647;transition:all .05s;';

        const tip = document.createElement('div');
        tip.style.cssText = 'position:fixed;left:50%;top:16px;transform:translateX(-50%);padding:8px 14px;background:#111827;color:#f9fafb;border-radius:7px;font:500 12.5px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.28);z-index:2147483647;pointer-events:none;';
        tip.textContent = tipText || 'Click the button to auto-click · Esc to cancel';

        layer.appendChild(hl);
        document.documentElement.appendChild(layer);
        document.documentElement.appendChild(tip);

        let done = false;

        function snapTarget(rawEl) {
          if (!rawEl) return null;
          return (rawEl.closest && rawEl.closest('button, [role="button"], a')) || rawEl;
        }

        function cssPath(el) {
          if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) {
            return '#' + CSS.escape(el.id);
          }
          const parts = [];
          let node = el;
          let depth = 0;
          while (node && node.nodeType === 1 && depth < 6) {
            if (node.id && document.querySelectorAll('#' + CSS.escape(node.id)).length === 1) {
              parts.unshift('#' + CSS.escape(node.id));
              break;
            }
            let part = node.tagName.toLowerCase();
            const cls = Array.prototype.slice.call(node.classList || [])
              .filter(function (c) {
                return c && c.indexOf('_ngcontent') === -1 && c.indexOf('_nghost') === -1 &&
                  c.indexOf('ng-') !== 0 && c.length < 32;
              })
              .slice(0, 2);
            if (cls.length) part += '.' + cls.map(function (c) { return CSS.escape(c); }).join('.');
            const parent = node.parentElement;
            if (parent) {
              const same = Array.prototype.slice.call(parent.children).filter(function (c) {
                return c.tagName === node.tagName;
              });
              if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(node) + 1) + ')';
            }
            parts.unshift(part);
            node = parent;
            depth++;
          }
          return parts.join(' > ');
        }

        function cleanup() {
          done = true;
          document.removeEventListener('mousemove', onMove, true);
          document.removeEventListener('click', onClick, true);
          document.removeEventListener('keydown', onKey, true);
          document.removeEventListener('pointerdown', block, true);
          document.removeEventListener('mousedown', block, true);
          if (layer.parentNode) layer.parentNode.removeChild(layer);
          if (tip.parentNode) tip.parentNode.removeChild(tip);
        }

        function block(e) {
          e.preventDefault();
          e.stopPropagation();
        }

        function onMove(e) {
          const el = document.elementFromPoint(e.clientX, e.clientY);
          if (!el || el === layer || el === tip) return;
          const target = snapTarget(el);
          const r = target.getBoundingClientRect();
          hl.style.left = r.left + 'px';
          hl.style.top = r.top + 'px';
          hl.style.width = r.width + 'px';
          hl.style.height = r.height + 'px';
        }

        function onClick(e) {
          e.preventDefault();
          e.stopPropagation();
          if (done) return;
          const rawEl = document.elementFromPoint(e.clientX, e.clientY);
          const target = snapTarget(rawEl);
          if (!target) { cleanup(); resolve(null); return; }
          const card = (target.closest && target.closest('remy-confirmation-card-v2, [role="dialog"], [class*="confirmation"]')) || null;
          const result = {
            selector: cssPath(target),
            tag: target.tagName.toLowerCase(),
            text: (target.innerText || target.textContent || '').trim().slice(0, 60),
            aria: target.getAttribute ? (target.getAttribute('aria-label') || '') : '',
            cardText: card ? (card.innerText || '').trim().slice(0, 200) : ''
          };
          cleanup();
          resolve(result);
        }

        function onKey(e) {
          if (e.key === 'Escape') {
            cleanup();
            resolve(null);
          }
        }

        document.addEventListener('mousemove', onMove, true);
        document.addEventListener('click', onClick, true);
        document.addEventListener('keydown', onKey, true);
        document.addEventListener('pointerdown', block, true);
        document.addEventListener('mousedown', block, true);

        setTimeout(function () {
          if (done) return;
          cleanup();
          resolve(null);
        }, timeoutMs || 20000);
      });
    }

    async function pickForRule(rule) {
      const tab = await ctx.getTargetTab(rule);
      if (!tab) {
        ctx.toast(t('options.toast.noAuthorizedTab'));
        return;
      }

      let selfTab = null;
      try {
        selfTab = await chrome.tabs.getCurrent();
      } catch (e) { /* ignore */ }

      try {
        if (tab.windowId != null) {
          try { await chrome.windows.update(tab.windowId, { focused: true }); } catch (e) { /* ignore */ }
        }
        await chrome.tabs.update(tab.id, { active: true });

        const [out] = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: pickElementInPage,
          args: [20000, t('options.picker.tip')],
          awaitPromise: true
        });
        const picked = out && out.result;

        if (selfTab && selfTab.id) {
          try {
            if (selfTab.windowId != null) await chrome.windows.update(selfTab.windowId, { focused: true });
            await chrome.tabs.update(selfTab.id, { active: true });
          } catch (e) { /* ignore */ }
        }

        if (!picked) {
          ctx.toast(t('options.toast.pickCancelled'));
          return;
        }

        const text = (picked.text || '').replace(/\s+/g, ' ').trim();
        if (text && text.length <= 30) {
          rule.strategies.push({
            id: Config.uid('s'),
            type: 'text',
            matchMode: 'exact',
            value: text,
            scope: '',
            enabled: true
          });
        }
        if (picked.aria && picked.aria.length <= 40 && picked.aria.toLowerCase() !== text.toLowerCase()) {
          rule.strategies.push({
            id: Config.uid('s'),
            type: 'aria',
            matchMode: 'exact',
            value: picked.aria,
            scope: '',
            enabled: true
          });
        }
        rule.strategies.push({
          id: Config.uid('s'),
          type: 'css',
          matchMode: 'exact',
          value: picked.selector,
          scope: '',
          enabled: true
        });
        ctx.renderRules();
        ctx.markDirty();
        ctx.showLog({ tab: tab.title || tab.url, picked: picked }, false);
        ctx.toast(t('options.toast.pickAdded'));
      } catch (e) {
        ctx.showLog(t('options.log.pickFailed', { err: e && e.message ? e.message : e }), true);
      }
    }

    async function requestPermission(rule) {
      const origins = Array.from(new Set(
        (rule.urlPatterns || []).map(function (p) { return Config.toMatchPattern(p); }).filter(Boolean)
      ));
      if (!origins.length) {
        ctx.toast(t('options.toast.noPermUrls'));
        return;
      }
      try {
        const granted = await chrome.permissions.request({ origins: origins });
        if (granted) {
          ctx.notifyBackground({ type: 'AA_RECONCILE', config: state.draft });
          await ctx.refreshTargetTabs();
          ctx.toast(t('options.toast.permGranted', { origins: origins.join(' , ') }));
        } else {
          ctx.toast(t('options.toast.permDenied'));
        }
      } catch (e) {
        ctx.toast(t('options.toast.permFailed', { err: e && e.message ? e.message : e }));
      }
    }

    function exportConfig() {
      const blob = new Blob([JSON.stringify(state.draft, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'always-allow-config.json';
      a.click();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    }

    function importConfig(file) {
      const reader = new FileReader();
      reader.onload = function () {
        try {
          const parsed = JSON.parse(String(reader.result));
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            ctx.toast(t('options.toast.importInvalid'));
            return;
          }
          state.draft = Config.sanitizeConfig(parsed);
          state.openRuleIds.clear();
          if (state.draft.rules[0]) state.openRuleIds.add(state.draft.rules[0].id);
          ctx.renderAll();
          ctx.markDirty();
          ctx.toast(t('options.toast.importSuccess'));
        } catch (e) {
          ctx.toast(t('options.toast.importParseError'));
        }
      };
      reader.readAsText(file);
    }

    async function save() {
      try {
        await Config.save(state.draft);
        ctx.notifyBackground({ type: 'AA_RECONCILE', config: state.draft });
        ctx.markClean();

        let hasPendingOrigin = false;
        for (const r of (state.draft.rules || [])) {
          if (!r || r.enabled === false) continue;
          for (const p of (r.urlPatterns || [])) {
            const mp = Config.toMatchPattern(p);
            if (!mp) continue;
            try {
              const ok = await chrome.permissions.contains({ origins: [mp] });
              if (!ok) { hasPendingOrigin = true; break; }
            } catch (e) { /* ignore */ }
          }
          if (hasPendingOrigin) break;
        }

        if (hasPendingOrigin) {
          ctx.toast(t('options.toast.savePendingOrigin'), 3600);
        } else {
          ctx.toast(t('options.toast.saveSuccess'));
        }
      } catch (e) {
        ctx.toast(t('options.toast.saveFailed', { err: e && e.message ? e.message : e }));
      }
    }

    return {
      ensureCoreInjected: ensureCoreInjected,
      testRule: testRule,
      pickForRule: pickForRule,
      requestPermission: requestPermission,
      exportConfig: exportConfig,
      importConfig: importConfig,
      save: save
    };
  }

  root.__AA_OPTIONS_ACTIONS__ = { create: createOptionsActions };
})(typeof globalThis !== 'undefined' ? globalThis : self);
