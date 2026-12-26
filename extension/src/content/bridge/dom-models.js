/*
 * Gemini Web Local Bridge — Model picker & thinking-level enumeration and switching.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function findModelPickerButton() {
    const selectors = [
      'bard-mode-switcher button',
      '[data-test-id="bard-mode-menu-button"]',
      'button[aria-label*="model" i]',
      'button[aria-label*="模式"]',
      'button[aria-label*="模型"]',
      'button.input-area-switch',
      'model-picker button',
      '.logo-pill-btn'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const btn of list) {
        if (!D.isCssVisible(btn)) continue;
        const txt = D.normText(btn.textContent);
        if (txt && txt.length <= 50) return btn;
      }
    }
    const btns = document.querySelectorAll('button');
    for (const btn of btns) {
      if (!D.isCssVisible(btn)) continue;
      const txt = D.normText(btn.textContent);
      if (/^(Fast|Thinking|Pro|Flash|2\.5\s*(Pro|Flash)|3\.\d+|Gemini\s*\d|快速|思考|专业)/i.test(txt) && txt.length <= 40) {
        return btn;
      }
    }
    return null;
  }

  function getActiveModelAndThinking() {
    const btn = findModelPickerButton();
    if (!btn) return { activeModel: '', thinkingLevel: '' };
    const clone = btn.cloneNode(true);
    clone.querySelectorAll('mat-icon, svg, .mat-icon, [aria-hidden="true"]').forEach(function (n) { n.remove(); });
    let raw = D.normText(clone.textContent);
    if (!raw) {
      const aria = D.normText(btn.getAttribute('aria-label') || '');
      const am = aria.match(/^selected\s+model\s*:\s*(.+)$/i);
      if (am) raw = D.normText(am[1]);
    }
    const levelRe = /(Minimal|Low|Medium|High|Max|极简|低|中|高|最高)$/i;
    const m = raw.match(levelRe);
    if (m && raw.length > m[1].length) {
      const modelPart = D.normText(raw.slice(0, raw.length - m[1].length));
      return { activeModel: modelPart || raw, thinkingLevel: m[1] };
    }
    return { activeModel: raw, thinkingLevel: '' };
  }

  function getActiveModelLabel() {
    return getActiveModelAndThinking().activeModel;
  }

  function getActiveThinkingLevel() {
    return getActiveModelAndThinking().thinkingLevel;
  }

  async function closeVisibleMenus() {
    const backdrops = document.querySelectorAll('.cdk-overlay-backdrop.cdk-overlay-backdrop-showing, .cdk-overlay-backdrop');
    backdrops.forEach(function (bd) {
      try { bd.click(); } catch (e) {}
    });
    const escOpts = { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true };
    try { document.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    try { if (document.body) document.body.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    try { window.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    await D.sleep(180);
  }

  function extractMenuItemSegments(el) {
    const clone = el.cloneNode(true);
    clone.querySelectorAll('mat-icon, svg, .mat-icon').forEach(function (n) { n.remove(); });
    const segments = [];
    if (typeof document !== 'undefined' && document.createTreeWalker && typeof NodeFilter !== 'undefined') {
      const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT, null);
      let tNode;
      while ((tNode = walker.nextNode())) {
        const seg = D.normText(tNode.nodeValue);
        if (seg && segments[segments.length - 1] !== seg) segments.push(seg);
      }
    } else {
      const walk = function (node) {
        if (!node) return;
        if (node.nodeType === Node.TEXT_NODE) {
          const seg = D.normText(node.nodeValue);
          if (seg && segments[segments.length - 1] !== seg) segments.push(seg);
          return;
        }
        if (node.childNodes) {
          for (let i = 0; i < node.childNodes.length; i++) walk(node.childNodes[i]);
        }
      };
      walk(clone);
    }
    return segments;
  }

  function collectVisibleMenuItems(beforeButtons) {
    const items = [];
    const seen = new Set();
    const nodes = document.querySelectorAll(
      '.cdk-overlay-container [role="menuitem"], .cdk-overlay-container [role="menuitemradio"], .cdk-overlay-container [role="option"], .cdk-overlay-container button, .cdk-overlay-container .mat-mdc-menu-item, .cdk-overlay-container [tabindex="0"], [role="menu"] [role="menuitem"], [role="menu"] [role="menuitemradio"], [role="menu"] button, [role="listbox"] [role="option"], [role="dialog"] button, .mat-mdc-menu-panel button, .mat-mdc-menu-panel [role="menuitem"], .mat-mdc-menu-panel [role="menuitemradio"], bard-mode-switcher-menu button, bard-mode-switcher-menu [role="menuitem"], bard-mode-switcher-menu [role="menuitemradio"], [data-test-id*="bard-mode-option"]'
    );
    const allCandidates = Array.from(nodes);
    if (beforeButtons) {
      document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]').forEach(function (el) {
        if (!beforeButtons.has(el)) allCandidates.push(el);
      });
    }
    for (const el of allCandidates) {
      if (!D.isCssVisible(el)) continue;
      if (allCandidates.some(function (other) { return other !== el && el.contains(other) && D.isCssVisible(other); })) {
        continue;
      }
      const iconTexts = Array.from(el.querySelectorAll('mat-icon, .mat-icon'))
        .map(function (n) { return D.normText(n.textContent).toLowerCase(); });
      const locked = !!(
        el.disabled ||
        el.getAttribute('aria-disabled') === 'true' ||
        iconTexts.some(function (t) { return t === 'lock' || t === 'lock_outline' || t === 'locked'; })
      );
      const selected = !!(
        el.getAttribute('aria-checked') === 'true' ||
        el.getAttribute('aria-selected') === 'true' ||
        iconTexts.some(function (t) { return t === 'check' || t === 'done' || t === 'check_circle'; })
      );
      const segments = extractMenuItemSegments(el);
      const fullText = D.normText(segments.join(' '));
      if (!fullText || fullText.length > 220) continue;
      let label = segments.length >= 2 ? (segments[0] + ' — ' + segments[1]) : segments[0];
      label = D.normText(label).slice(0, 80);
      if (locked && label.indexOf('(locked)') === -1) label = label + ' (locked)';
      const key = label.toLowerCase();
      if (!label || seen.has(key)) continue;
      seen.add(key);
      items.push({ el: el, label: label, description: fullText, locked: locked, selected: selected });
    }
    return items;
  }

  function isThinkingTriggerLabel(label) {
    return /^(?:thinking\s*level\b|思考等级|思考深度|思考级别)/i.test(String(label || '').trim());
  }

  function filterModelMenuItems(items, keepThinkingTrigger) {
    return items.filter(function (it) {
      const l = it.label.trim();
      if (/^(full table|list view|close|dismiss|upgrade|unlock\b|learn more)/i.test(l)) return false;
      if (!keepThinkingTrigger && isThinkingTriggerLabel(l)) return false;
      if (/^\d{1,3}\s*—\s*[A-Z][a-z]?$/i.test(l)) return false;
      return true;
    });
  }

  function normalizeThinkingKey(raw) {
    const s = D.normText(raw);
    if (!s) return '';
    const head = D.normText(s.split('—')[0]).toLowerCase();
    if (/^(low|低)$/.test(head)) return 'low';
    if (/^(medium|med|中)$/.test(head)) return 'medium';
    if (/^(high|高)$/.test(head)) return 'high';
    if (/^(max|最高)$/.test(head)) return 'max';
    if (/^(minimal|min|极简)$/.test(head)) return 'minimal';
    if (/^(auto|自动)$/.test(head)) return 'auto';
    return s;
  }

  async function openModelPickerMenu(btn, keepThinkingTrigger) {
    await closeVisibleMenus();
    const before = new Set(document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]'));
    D.dispatchRealClick(btn);
    const deadline = Date.now() + 1400;
    let retriedPlainClick = false;
    let rawItems = [];
    while (Date.now() < deadline) {
      await D.sleep(120);
      rawItems = collectVisibleMenuItems(before);
      if (rawItems.length) break;
      const overlayItems = collectVisibleMenuItems(null);
      if (overlayItems.length) {
        rawItems = overlayItems;
        break;
      }
      if (!retriedPlainClick && Date.now() > deadline - 700) {
        retriedPlainClick = true;
        try { btn.click(); } catch (e) {}
      }
    }
    if (!rawItems.length) return [];

    const listViewBtn = rawItems.find(function (it) { return /^list\s*view$/i.test(it.label); });
    const hasPeriodicCells = rawItems.some(function (it) { return /^\d{1,3}\s*—\s*[A-Z][a-z]?$/i.test(it.label); });
    if (listViewBtn && hasPeriodicCells) {
      D.dispatchRealClick(listViewBtn.el);
      await D.sleep(300);
      const afterList = collectVisibleMenuItems(before);
      if (afterList.length) rawItems = afterList;
    }

    return filterModelMenuItems(rawItems, !!keepThinkingTrigger);
  }

  async function listModels() {
    const btn = findModelPickerButton();
    const current = getActiveModelLabel();
    const curThink = getActiveThinkingLevel();
    if (!btn) {
      return { ok: false, activeModel: current, thinkingLevel: curThink, models: [], error: 'Model picker button not found on page.' };
    }
    try {
      const items = await openModelPickerMenu(btn);
      return { ok: true, activeModel: current, thinkingLevel: curThink, models: items.map(function (it) { return it.label; }) };
    } finally {
      await closeVisibleMenus();
    }
  }

  async function switchModel(targetName) {
    const target = D.normText(targetName);
    const btn = findModelPickerButton();
    if (!btn) {
      return { ok: false, switched: false, activeModel: '', models: [], error: 'Model picker button not found.' };
    }
    const items = await openModelPickerMenu(btn);
    const names = items.map(function (it) { return it.label; });
    if (!items.length) {
      await closeVisibleMenus();
      return { ok: false, switched: false, activeModel: getActiveModelLabel(), models: [], error: 'No model options visible in picker.' };
    }
    const tl = target.toLowerCase();
    const best = items.find(function (it) { return it.label.toLowerCase() === tl; })
      || items.find(function (it) { return it.label.toLowerCase().indexOf(tl) !== -1; })
      || items.find(function (it) { return it.description.toLowerCase().indexOf(tl) !== -1; });
    if (!best) {
      await closeVisibleMenus();
      return { ok: false, switched: false, activeModel: getActiveModelLabel(), models: names, error: 'No model matching "' + target + '". Available: ' + names.join(', ') };
    }
    if (best.locked) {
      await closeVisibleMenus();
      return { ok: false, switched: false, activeModel: getActiveModelLabel(), models: names, error: 'Model "' + best.label + '" is locked on this Google account.' };
    }
    D.dispatchRealClick(best.el);
    await D.sleep(600);
    await closeVisibleMenus();
    return { ok: true, switched: true, activeModel: getActiveModelLabel() || best.label, thinkingLevel: getActiveThinkingLevel(), models: names };
  }

  function findDedicatedThinkingButton() {
    const selectors = [
      'button[aria-label*="thinking" i]',
      'button[aria-label*="思考深度"]',
      'button[aria-label*="思考等级"]',
      'button[aria-label*="思考级别"]'
    ];
    for (const sel of selectors) {
      for (const btn of document.querySelectorAll(sel)) {
        if (D.isCssVisible(btn)) return btn;
      }
    }
    return null;
  }

  async function switchThinkingLevel(targetLevel) {
    const target = D.normText(targetLevel);
    const btn = findDedicatedThinkingButton() || findModelPickerButton();
    if (!btn) {
      return { ok: false, switched: false, thinkingLevel: '', levels: [], error: 'Model picker button not found.' };
    }
    let items = await openModelPickerMenu(btn, true);
    const tlTrigger = items.find(function (it) {
      return /thinking\s*level|思考深度|思考等级|思考级别/i.test(it.label + ' ' + it.description);
    });
    if (tlTrigger) {
      const before2 = new Set(document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]'));
      try {
        tlTrigger.el.dispatchEvent(new PointerEvent('pointerover', { bubbles: true }));
        tlTrigger.el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
        tlTrigger.el.dispatchEvent(new MouseEvent('mouseenter', { bubbles: false }));
      } catch (e) {}
      D.dispatchRealClick(tlTrigger.el);
      await D.sleep(500);
      const subItems = collectVisibleMenuItems(before2);
      if (subItems.length) items = subItems;
    }

    const levelItems = items.filter(function (it) {
      const text = it.label + ' ' + it.description;
      return /\b(minimal|low|medium|high|max|auto)\b|(极简|低|中|高|最高|自动)/i.test(text) &&
        !/thinking\s*level|思考深度|思考等级|思考级别/i.test(it.label) &&
        !/everyday\s*help|deeper\s*analysis|code\s*&\s*complex|日常帮助|更深入的分析|代码和复杂工作/i.test(text);
    });
    const names = levelItems.map(function (it) { return it.label; });
    if (!levelItems.length) {
      await closeVisibleMenus();
      const curMode = D.getActiveChatMode ? D.getActiveChatMode() : '';
      const modeHint = curMode === 'Task'
        ? '当前处于 Task（任务）模式，Gemini 网页端不开放思考等级；切回 Chat（对话）模式即可选低/中/高。'
        : '当前 Gemini 网页模式/模型未开放思考等级菜单（Task 模式不支持思考等级，请先切到 Chat 对话模式）。';
      return { ok: !target, switched: false, activeModel: getActiveModelLabel(), thinkingLevel: getActiveThinkingLevel(), levels: [], error: modeHint };
    }
    if (!target) {
      await closeVisibleMenus();
      return { ok: true, switched: false, activeModel: getActiveModelLabel(), thinkingLevel: getActiveThinkingLevel(), levels: names };
    }

    const tl = target.toLowerCase();
    const aliasMap = {
      low: ['low', '低'], medium: ['medium', 'med', '中'], high: ['high', '高'],
      max: ['max', '最高'], minimal: ['minimal', 'min', '极简'], auto: ['auto', '自动']
    };
    const aliases = aliasMap[tl] || [tl];
    const getLevelHead = function (it) { return D.normText(String(it.label || '').split('—')[0]).toLowerCase(); };
    const best = levelItems.find(function (it) { return aliases.some(function (a) { return getLevelHead(it) === a; }); })
      || levelItems.find(function (it) { return aliases.some(function (a) { return getLevelHead(it).startsWith(a); }); })
      || levelItems.find(function (it) { const l = D.normText(it.label).toLowerCase(); return aliases.some(function (a) { return l === a; }); });

    if (!best) {
      await closeVisibleMenus();
      return { ok: false, switched: false, activeModel: getActiveModelLabel(), thinkingLevel: normalizeThinkingKey(getActiveThinkingLevel()), levels: names, error: 'No thinking level matching "' + target + '". Available: ' + names.join(', ') };
    }
    D.dispatchRealClick(best.el);
    await D.sleep(550);
    await closeVisibleMenus();
    const canonicalLevel = normalizeThinkingKey(best.label) || normalizeThinkingKey(getActiveThinkingLevel()) || best.label;
    return { ok: true, switched: true, activeModel: getActiveModelLabel(), thinkingLevel: canonicalLevel, levels: names };
  }

  Object.assign(D, {
    findModelPickerButton: findModelPickerButton,
    getActiveModelAndThinking: getActiveModelAndThinking,
    getActiveModelLabel: getActiveModelLabel,
    getActiveThinkingLevel: getActiveThinkingLevel,
    closeVisibleMenus: closeVisibleMenus,
    collectVisibleMenuItems: collectVisibleMenuItems,
    normalizeThinkingKey: normalizeThinkingKey,
    openModelPickerMenu: openModelPickerMenu,
    listModels: listModels,
    switchModel: switchModel,
    switchThinkingLevel: switchThinkingLevel
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
