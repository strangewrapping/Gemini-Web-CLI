/*
 * Gemini Web Local Bridge — Sidebar conversation listing, lookup, navigation, and New Chat.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function extractConversationIdFromUrl(url) {
    const raw = String(url || (typeof location !== 'undefined' ? location.href : '') || '');
    const m = raw.match(/\/app\/([a-zA-Z0-9_-]{6,})(?:[/?#]|$)/);
    if (!m) return '';
    const id = m[1];
    return (id === 'settings' || id === 'usage' || id === 'download') ? '' : id;
  }

  function extractRowTitle(row) {
    if (!row) return '';
    try {
      const clone = row.cloneNode(true);
      if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg, button').forEach(function (n) { n.remove(); });
      return D.normText(clone.textContent);
    } catch (e) {
      return D.normText(row.textContent || row.innerText || '');
    }
  }

  function clickAllConversationsExpandIfCollapsed() {
    for (const el of document.querySelectorAll('button, [role="button"], a, div, span')) {
      if (!D.isVisible(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.left > 340 || r.width < 20 || r.width > 260 || r.height < 16 || r.height > 56) continue;
      const clone = el.cloneNode(true);
      if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      const txt = D.normText(clone.textContent).toLowerCase();
      if (txt === 'all' || txt === 'all chats' || txt === 'recent' || txt === '全部' || txt === '最近') {
        D.dispatchRealClick(el.closest('button, [role="button"], a') || el);
        return true;
      }
    }
    return false;
  }

  async function listConversations() {
    const collect = function () {
      const items = [];
      const seen = new Set();
      const curPath = location.pathname.replace(/\/+$/, '');

      for (const a of document.querySelectorAll('a[href*="/app/"]')) {
        const id = extractConversationIdFromUrl(a.getAttribute('href') || '');
        if (!id || seen.has(id)) continue;
        seen.add(id);
        const clone = a.cloneNode(true);
        clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
        const title = D.normText(clone.textContent) || id;
        items.push({
          id: id,
          title: title.slice(0, 80),
          url: new URL('/app/' + id, location.origin).href,
          active: curPath.endsWith('/app/' + id)
        });
        if (items.length >= 25) break;
      }

      if (!items.length) {
        const rows = document.querySelectorAll(
          '[data-test-id="conversation"], .conversation, conversations-list [role="button"], conversations-list [role="listitem"], side-navigation-content [role="listitem"], .conversation-items-container [role="button"], .conversation-items-container a'
        );
        for (const row of rows) {
          if (!D.isVisible(row)) continue;
          const r = row.getBoundingClientRect();
          if (r.left > 360 || r.height < 18 || r.height > 80) continue;
          const title = extractRowTitle(row);
          if (!title || title.length < 2 || /^(all|new chat|library|images|scheduled|students|more|notebooks|new notebook)$/i.test(title)) continue;
          if (seen.has(title)) continue;
          seen.add(title);
          const a = row.matches('a[href*="/app/"]') ? row : row.querySelector('a[href*="/app/"]');
          const id = a ? extractConversationIdFromUrl(a.getAttribute('href') || '') : '';
          items.push({
            id: id || ('row_' + items.length),
            title: title.slice(0, 80),
            url: id ? new URL('/app/' + id, location.origin).href : '',
            active: !!(id && curPath.endsWith('/app/' + id)) || /selected|active/i.test(String(row.className || ''))
          });
          if (items.length >= 25) break;
        }
      }
      return items;
    };

    let items = collect();
    if (!items.length && clickAllConversationsExpandIfCollapsed()) {
      await D.sleep(600);
      items = collect();
    }
    if (!items.length) {
      const menuBtn = document.querySelector(
        '[data-test-id="side-nav-menu-button"], button[aria-label*="Main menu" i], button[aria-label*="主菜单"], button[aria-label*="展开菜单"], button[aria-label*="Toggle navigation" i]'
      );
      if (menuBtn && D.isVisible(menuBtn)) {
        D.dispatchRealClick(menuBtn);
        await D.sleep(500);
        items = collect();
        if (!items.length && clickAllConversationsExpandIfCollapsed()) {
          await D.sleep(600);
          items = collect();
        }
      }
    }
    return { ok: true, items: items, currentUrl: location.href };
  }

  async function openConversationByClick(titleToMatch) {
    const want = D.normText(titleToMatch).toLowerCase();
    if (!want) return { ok: false, error: 'Empty conversation title.' };
    const findRow = function () {
      const rows = document.querySelectorAll(
        'a[href*="/app/"], [data-test-id="conversation"], .conversation, conversations-list [role="button"], conversations-list [role="listitem"], side-navigation-content [role="listitem"]'
      );
      for (const row of rows) {
        if (!D.isVisible(row)) continue;
        const t = extractRowTitle(row).toLowerCase();
        if (t === want || t.indexOf(want) !== -1) return row;
      }
      return null;
    };
    let row = findRow();
    if (!row && clickAllConversationsExpandIfCollapsed()) {
      await D.sleep(550);
      row = findRow();
    }
    if (!row) return { ok: false, error: 'Conversation row not found in sidebar.' };
    D.dispatchRealClick(row);
    await D.sleep(1200);
    return { ok: true, url: location.href };
  }

  function findConversationRowElement(convId) {
    const targetId = String(convId || '').trim();
    const curPath = (typeof location !== 'undefined' && location.pathname) ? location.pathname.replace(/\/+$/, '') : '';
    if (targetId) {
      for (const a of document.querySelectorAll('a[href*="/app/"]')) {
        if (extractConversationIdFromUrl(a.getAttribute('href') || '') === targetId) {
          const wrapper = a.closest('[data-test-id="conversation"], .conversation, [role="listitem"], li');
          if (wrapper && wrapper.querySelectorAll && wrapper.querySelectorAll('a[href*="/app/"]').length <= 1) return wrapper;
          return a;
        }
      }
    }
    const rows = document.querySelectorAll(
      '[data-test-id="conversation"], .conversation, conversations-list [role="listitem"], side-navigation-content [role="listitem"], .conversation-items-container [role="button"]'
    );
    for (const row of rows) {
      if (!D.isVisible(row)) continue;
      const a = row.matches && row.matches('a[href*="/app/"]') ? row : (row.querySelector ? row.querySelector('a[href*="/app/"]') : null);
      const id = a ? extractConversationIdFromUrl(a.getAttribute('href') || '') : '';
      if (targetId && id && id === targetId) return row;
      if (!targetId && ((id && curPath.endsWith('/app/' + id)) || /selected|active/i.test(String(row.className || '')))) return row;
    }
    return null;
  }

  async function ensureSidebarConversationsVisible(convId) {
    if (findConversationRowElement(convId)) return true;
    if (clickAllConversationsExpandIfCollapsed()) {
      await D.sleep(500);
      if (findConversationRowElement(convId)) return true;
    }
    const menuBtn = document.querySelector(
      '[data-test-id="side-nav-menu-button"], button[aria-label*="Main menu" i], button[aria-label*="主菜单"], button[aria-label*="展开菜单"], button[aria-label*="Toggle navigation" i]'
    );
    if (menuBtn && D.isVisible(menuBtn)) {
      D.dispatchRealClick(menuBtn);
      await D.sleep(500);
      if (findConversationRowElement(convId)) return true;
      if (clickAllConversationsExpandIfCollapsed()) {
        await D.sleep(500);
        if (findConversationRowElement(convId)) return true;
      }
    }
    return !!findConversationRowElement(convId);
  }

  async function openNewChat(noHardReload) {
    const isLandingPath = function () {
      return /^\/(?:u\/\d+\/)?app\/?$/i.test(String((location && location.pathname) || ''));
    };
    const currentEditor = D.findEditor();
    if (isLandingPath() && currentEditor &&
        D.countExistingUserTurns() === 0 && !D.normText(currentEditor.innerText || '')) {
      return noHardReload ? true : { ok: true, url: location.href };
    }
    const selectors = [
      '[data-test-id="new-chat-button"]',
      'a[aria-label*="New chat" i]', 'button[aria-label*="New chat" i]',
      'a[aria-label*="新对话"]', 'button[aria-label*="新对话"]', 'a[aria-label*="发起新对话"]',
      'side-nav-action-button a[href="/app"]'
    ];
    let clicked = false;
    let cssFallbackBtn = null;
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && D.isVisible(el)) { D.dispatchRealClick(el); clicked = true; break; }
      if (!cssFallbackBtn && el && D.isCssVisible(el)) cssFallbackBtn = el;
    }
    if (!clicked && cssFallbackBtn) { D.dispatchRealClick(cssFallbackBtn); clicked = true; }
    if (!clicked) return noHardReload ? false : { ok: false, error: 'New chat button not found.' };

    const deadline = Date.now() + 6000;
    let ready = false;
    while (Date.now() < deadline) {
      await D.sleep(200);
      if (isLandingPath() && D.findEditor() && D.countExistingUserTurns() === 0) { ready = true; break; }
    }
    return noHardReload ? ready : {
      ok: ready,
      url: location.href,
      error: ready ? '' : ('New chat did not navigate to /app (stayed at ' + (location.pathname || '') + ').')
    };
  }

  Object.assign(D, {
    extractConversationIdFromUrl: extractConversationIdFromUrl,
    extractRowTitle: extractRowTitle,
    listConversations: listConversations,
    openConversationByClick: openConversationByClick,
    findConversationRowElement: findConversationRowElement,
    ensureSidebarConversationsVisible: ensureSidebarConversationsVisible,
    openNewChat: openNewChat
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
