/*
 * Gemini Web Local Bridge — Sidebar conversation rename & delete actions (dialog helpers).
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function findRowActionMenuButton(row) {
    if (!row) return null;
    const scopes = [row];
    const parent = row.parentElement;
    if (parent && parent.querySelectorAll && parent.querySelectorAll('a[href*="/app/"]').length <= 1) {
      scopes.push(parent);
    }
    const selectors = [
      '[data-test-id="actions-menu-button"]',
      'button[aria-label*="More options" i]', 'button[aria-label*="More actions" i]',
      'button[aria-label*="Conversation options" i]', 'button[aria-label*="Options" i]',
      'button[aria-label*="更多"]', 'button[aria-label*="选项"]'
    ];
    for (const scope of scopes) {
      for (const sel of selectors) {
        const list = scope.querySelectorAll ? scope.querySelectorAll(sel) : [];
        for (const btn of list) {
          if (D.isCssVisible(btn) && !btn.disabled && btn.getAttribute('aria-disabled') !== 'true') return btn;
        }
      }
      for (const btn of (scope.querySelectorAll ? scope.querySelectorAll('button') : [])) {
        if (!D.isCssVisible(btn) || btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        const icon = btn.querySelector && btn.querySelector(
          'mat-icon[fonticon="more_vert"], mat-icon[data-mat-icon-name="more_vert"], mat-icon[fonticon="more_horiz"], mat-icon[data-mat-icon-name="more_horiz"]'
        );
        if (icon) return btn;
        const txt = D.normText(btn.textContent || '');
        if (txt === 'more_vert' || txt === 'more_horiz' || txt === '...' || txt === '⋯') return btn;
      }
    }
    return null;
  }

  function findMenuItemByPattern(regex, testIdSelectors, rootEl) {
    const scope = (rootEl && typeof rootEl.querySelectorAll === 'function') ? rootEl : document;
    for (const sel of (testIdSelectors || [])) {
      for (const el of scope.querySelectorAll(sel)) {
        if (D.isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') return el;
      }
    }
    for (const el of scope.querySelectorAll('[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, .cdk-overlay-pane button, [role="menu"] button')) {
      if (!D.isCssVisible(el) || el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
      const clone = el.cloneNode(true);
      if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      const label = D.normText(clone.textContent || el.getAttribute('aria-label') || '');
      if (label && regex.test(label)) return el;
    }
    return null;
  }

  function getVisibleOverlayMenus() {
    const out = [];
    for (const p of document.querySelectorAll('[role="menu"], .mat-mdc-menu-panel, .cdk-overlay-pane')) {
      if (D.isCssVisible(p)) out.push(p);
    }
    return out;
  }

  async function openConversationActionMenu(row) {
    if (!row) return null;
    let hasStale = false;
    for (const mi of document.querySelectorAll('[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item')) {
      if (D.isCssVisible(mi)) { hasStale = true; break; }
    }
    if (hasStale) {
      try { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true })); } catch (e) {}
      await D.sleep(80);
    }
    const prePanes = new Set(getVisibleOverlayMenus());
    const preVisibleItems = new Set();
    const itemSel = '[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, [data-test-id="rename-button"], [data-test-id="delete-button"]';
    for (const mi of document.querySelectorAll(itemSel)) {
      if (D.isCssVisible(mi)) preVisibleItems.add(mi);
    }
    try {
      row.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }));
      row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    } catch (e) {}
    await D.sleep(120);
    const btn = findRowActionMenuButton(row);
    if (!btn) return null;
    D.dispatchRealClick(btn);
    const deadline = Date.now() + 2000;
    while (Date.now() < deadline) {
      for (const pane of getVisibleOverlayMenus()) {
        if (!prePanes.has(pane)) {
          for (const mi of (pane.querySelectorAll ? pane.querySelectorAll(itemSel) : [])) {
            if (D.isCssVisible(mi)) return { ok: true, root: pane };
          }
        }
      }
      for (const mi of document.querySelectorAll(itemSel)) {
        if (D.isCssVisible(mi) && !preVisibleItems.has(mi)) {
          const ownerPane = mi.closest ? mi.closest('[role="menu"], .mat-mdc-menu-panel, .cdk-overlay-pane') : null;
          return { ok: true, root: ownerPane || document };
        }
      }
      await D.sleep(80);
    }
    return null;
  }

  function setNativeInputValue(input, value) {
    if (!input) return;
    try {
      const proto = typeof HTMLInputElement !== 'undefined' ? HTMLInputElement.prototype : null;
      const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
      if (desc && typeof desc.set === 'function') desc.set.call(input, value);
      else input.value = value;
    } catch (e) {
      input.value = value;
    }
    try { input.dispatchEvent(new Event('input', { bubbles: true, composed: true })); } catch (e) {}
    try { input.dispatchEvent(new Event('change', { bubbles: true, composed: true })); } catch (e) {}
  }

  function getVisibleDialogs() {
    const out = [];
    for (const dlg of document.querySelectorAll('[role="dialog"], [role="alertdialog"], mat-dialog-container, .mdc-dialog, .cdk-overlay-pane')) {
      if (D.isCssVisible(dlg)) out.push(dlg);
    }
    return out;
  }

  function findDialogConfirmButton(pattern, testIdSelectors, excludeDialogs) {
    const allVisible = getVisibleDialogs();
    const visibleDialogs = (excludeDialogs && excludeDialogs.size)
      ? allVisible.filter(function (dlg) { return !excludeDialogs.has(dlg); })
      : allVisible;
    for (const dlg of visibleDialogs) {
      for (const sel of (testIdSelectors || [])) {
        for (const el of (dlg.querySelectorAll ? dlg.querySelectorAll(sel) : [])) {
          if (D.isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') return el;
        }
      }
      for (const btn of (dlg.querySelectorAll ? dlg.querySelectorAll('button') : [])) {
        if (!D.isCssVisible(btn) || btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        const label = D.normText(btn.textContent || btn.getAttribute('aria-label') || '');
        if (!label || /^(cancel|取消|close|关闭)$/i.test(label)) continue;
        if (pattern.test(label)) return btn;
      }
    }
    if (visibleDialogs.length === 0) {
      for (const sel of (testIdSelectors || [])) {
        for (const el of document.querySelectorAll(sel)) {
          if (D.isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') return el;
        }
      }
    }
    return null;
  }

  async function renameConversation(opts) {
    const cfg = opts || {};
    const waitMs = Math.max(500, Math.min(10000, Number(cfg.waitMs) || 4500));
    const explicitTitle = D.normText(cfg.title || '');
    const prefix = D.normText(cfg.prefix || '').slice(0, 48);
    if (!explicitTitle && !prefix) return { ok: false, error: 'Missing title or prefix.' };

    let convId = String(cfg.conversationId || '').trim() || D.extractConversationIdFromUrl();
    const urlDeadline = Date.now() + Math.min(waitMs, 3500);
    while (!convId && Date.now() < urlDeadline) {
      await D.sleep(150);
      convId = D.extractConversationIdFromUrl();
    }
    if (!convId) return { ok: false, error: 'Not in a saved conversation (/app/<id>).' };

    await D.ensureSidebarConversationsVisible(convId);
    let row = null;
    let currentTitle = '';
    const rowDeadline = Date.now() + waitMs;
    while (Date.now() < rowDeadline) {
      row = D.findConversationRowElement(convId);
      if (row) {
        currentTitle = D.extractRowTitle(row);
        if (currentTitle && currentTitle !== convId) break;
      }
      await D.sleep(200);
    }
    if (!row) return { ok: false, conversationId: convId, error: 'Conversation row not found in sidebar.' };

    let desiredTitle = '';
    if (explicitTitle) {
      desiredTitle = explicitTitle.slice(0, 120);
      if (currentTitle === desiredTitle) return { ok: true, skipped: true, conversationId: convId, title: currentTitle };
    } else {
      if (currentTitle === prefix || currentTitle.startsWith(prefix + ' ') || currentTitle.startsWith(prefix)) {
        return { ok: true, skipped: true, conversationId: convId, title: currentTitle };
      }
      desiredTitle = (prefix + ' ' + (currentTitle || 'Chat')).trim().slice(0, 120);
    }

    const menuOpened = await openConversationActionMenu(row);
    if (!menuOpened) return { ok: false, conversationId: convId, error: 'Could not open conversation actions menu.' };
    const renameItem = findMenuItemByPattern(/(^|\b)rename(\b|$)|重命名/i, [
      '[data-test-id="rename-button"]', 'button[aria-label*="Rename" i]', 'button[aria-label*="重命名"]'
    ]);
    if (!renameItem) return { ok: false, conversationId: convId, error: 'Rename menu item not found.' };
    D.dispatchRealClick(renameItem);

    let input = null;
    const inputDeadline = Date.now() + 2500;
    const inputSelectors = [
      '[role="dialog"] input', 'mat-dialog-container input', '.cdk-overlay-pane input',
      'input[aria-label*="Rename" i]', 'input[aria-label*="重命名"]', 'input[type="text"]'
    ];
    while (Date.now() < inputDeadline && !input) {
      for (const sel of inputSelectors) {
        for (const el of document.querySelectorAll(sel)) {
          if (D.isCssVisible(el) && !el.disabled) { input = el; break; }
        }
        if (input) break;
      }
      if (!input) await D.sleep(80);
    }
    if (!input) return { ok: false, conversationId: convId, error: 'Rename input field not found.' };

    try { input.focus(); } catch (e) {}
    setNativeInputValue(input, desiredTitle);
    await D.sleep(80);

    const confirmBtn = findDialogConfirmButton(/^(rename|save|ok|confirm|重命名|保存|确定)$/i, [
      '[data-test-id="rename-confirm-button"]', '[data-test-id="confirm-button"]'
    ]);
    if (confirmBtn) {
      D.dispatchRealClick(confirmBtn);
    } else {
      try {
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
        input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', bubbles: true }));
      } catch (e) {}
    }

    const closeDeadline = Date.now() + 2500;
    while (Date.now() < closeDeadline) {
      if (!input.isConnected || !D.isCssVisible(input)) break;
      await D.sleep(80);
    }
    return { ok: true, skipped: false, conversationId: convId, previousTitle: currentTitle, title: desiredTitle };
  }

  async function deleteConversation(opts) {
    const cfg = opts || {};
    const waitMs = Math.max(500, Math.min(10000, Number(cfg.waitMs) || 3500));
    const convId = String(cfg.conversationId || '').trim() || D.extractConversationIdFromUrl();
    if (!convId) return { ok: false, error: 'Refusing to delete: no saved conversation ID (/app/<id>).' };

    await D.ensureSidebarConversationsVisible(convId);
    let row = null;
    const rowDeadline = Date.now() + waitMs;
    while (Date.now() < rowDeadline && !row) {
      row = D.findConversationRowElement(convId);
      if (!row) await D.sleep(200);
    }
    if (!row) return { ok: false, conversationId: convId, error: 'Conversation row not found in sidebar.' };

    const rowHref = (row.getAttribute && row.getAttribute('href')) ||
      ((row.querySelector && row.querySelector('a[href*="/app/"]')) ? row.querySelector('a[href*="/app/"]').getAttribute('href') : '');
    if (!rowHref || D.extractConversationIdFromUrl(rowHref) !== convId) {
      return { ok: false, deleted: false, conversationId: convId, error: 'Sidebar row href missing or mismatch; aborting delete.' };
    }

    const menuOpened = await openConversationActionMenu(row);
    if (!menuOpened) return { ok: false, deleted: false, conversationId: convId, error: 'Could not open conversation actions menu.' };
    const deleteItem = findMenuItemByPattern(/(^|\b)delete(\b|$)|删除/i, [
      '[data-test-id="delete-button"]', 'button[aria-label*="Delete" i]', 'button[aria-label*="删除"]'
    ], menuOpened.root);
    if (!deleteItem) return { ok: false, deleted: false, conversationId: convId, error: 'Delete menu item not found.' };
    const preDialogs = new Set(getVisibleDialogs());
    D.dispatchRealClick(deleteItem);

    let confirmBtn = null;
    const dlgDeadline = Date.now() + 2500;
    while (Date.now() < dlgDeadline && !confirmBtn) {
      confirmBtn = findDialogConfirmButton(/^(delete|confirm|删除|确认删除|确定)$/i, [
        '[data-test-id="delete-confirm-button"]', '[data-test-id="confirm-button"]'
      ], preDialogs);
      if (!confirmBtn) await D.sleep(80);
    }
    if (!confirmBtn) return { ok: false, deleted: false, conversationId: convId, error: 'Delete confirmation button not found.' };
    D.dispatchRealClick(confirmBtn);

    let confirmedGone = false;
    const doneDeadline = Date.now() + 3000;
    while (Date.now() < doneDeadline) {
      if (D.extractConversationIdFromUrl() !== convId && !D.findConversationRowElement(convId)) {
        confirmedGone = true;
        break;
      }
      await D.sleep(120);
    }
    if (!confirmedGone) {
      return {
        ok: false, deleted: false, conversationId: convId,
        error: 'Delete not confirmed: conversation still present after timeout.',
        url: typeof location !== 'undefined' ? location.href : ''
      };
    }
    return { ok: true, deleted: true, conversationId: convId, url: typeof location !== 'undefined' ? location.href : '' };
  }

  Object.assign(D, {
    renameConversation: renameConversation,
    deleteConversation: deleteConversation
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
