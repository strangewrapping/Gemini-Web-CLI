/*
 * Gemini Web Local Bridge — Composer text editing, @chip MCP prefix injection, and media attachment uploads.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function clearEditor(editor) {
    editor.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    sel.removeAllRanges();
    sel.addRange(range);
    document.execCommand('delete', false, null);
    if ((editor.innerText || '').trim()) {
      editor.innerHTML = '<p><br></p>';
      editor.classList.add('ql-blank');
    }
    editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'deleteContentBackward' }));
  }

  async function insertTextAtCursor(editor, text) {
    const str = String(text || '');
    if (!str) return;
    editor.focus();
    const beforeRawLen = (editor.innerText || '').length;
    const beforeLen = (editor.innerText || '').trim().length;
    const hasGrowth = function () {
      return str.trim()
        ? (editor.innerText || '').trim().length > beforeLen
        : (editor.innerText || '').length > beforeRawLen;
    };

    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);

    const lines = str.split('\n');
    const useAtomicPasteFirst = lines.length > 3 || str.length > 300;
    if (useAtomicPasteFirst) {
      let pastePrevented = false;
      try {
        const dtAtomic = new DataTransfer();
        dtAtomic.setData('text/plain', str);
        const pasteEvt = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dtAtomic });
        editor.dispatchEvent(pasteEvt);
        pastePrevented = !!pasteEvt.defaultPrevented;
      } catch (e) { /* fall back to execCommand */ }
      if (hasGrowth()) return;
      // Quill handles ClipboardEvent('paste') asynchronously; wait briefly before falling back to execCommand to avoid 2x double-paste.
      const waitDeadline = Date.now() + (pastePrevented ? 320 : 200);
      while (Date.now() < waitDeadline) {
        await D.sleep(20);
        if (hasGrowth()) return;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      if (lines[i]) document.execCommand('insertText', false, lines[i]);
      if (i < lines.length - 1) {
        const brOk = document.execCommand('insertLineBreak', false, null);
        if (!brOk) {
          editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', shiftKey: true, bubbles: true }));
        }
      }
    }

    if (!hasGrowth() && !useAtomicPasteFirst) {
      try {
        const dt = new DataTransfer();
        dt.setData('text/plain', str);
        editor.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
      } catch (e) { /* ignore */ }
    }

    if (!hasGrowth()) {
      if (editor.classList) editor.classList.remove('ql-blank');
      const existingEmpty = editor.children && editor.children.length === 1 && editor.children[0].tagName === 'P' && !editor.children[0].textContent.trim();
      if (existingEmpty) editor.innerHTML = '';
      for (let i = 0; i < lines.length; i++) {
        const p = document.createElement('p');
        if (lines[i]) p.textContent = lines[i];
        else p.innerHTML = '<br>';
        editor.appendChild(p);
      }
      editor.dispatchEvent(new Event('input', { bubbles: true }));
    }

    if (!hasGrowth()) {
      editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: str }));
    }
  }

  function dismissOpenOverlays() {
    const menus = document.querySelectorAll(
      '.cdk-overlay-pane [role="menu"], .cdk-overlay-pane [role="listbox"], .cdk-overlay-pane .mat-mdc-menu-panel'
    );
    let hadOpen = false;
    for (const el of menus) {
      if (D.isCssVisible(el)) {
        hadOpen = true;
        break;
      }
    }
    if (!hadOpen) return false;
    try {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
    } catch (e) { /* ignore */ }
    return true;
  }

  function findMentionPopoverOption(appName, chipQuery) {
    const targetLower = D.normText(appName).toLowerCase();
    const queryLower = D.normText(chipQuery || '').toLowerCase();
    const optionSelectors = [
      '.cdk-overlay-container [role="option"]',
      '.cdk-overlay-container [role="menuitem"]',
      '.cdk-overlay-container .mat-mdc-option',
      '.cdk-overlay-container button',
      '.cdk-overlay-container li',
      '[role="listbox"] [role="option"]',
      '[role="menu"] [role="menuitem"]',
      'extensions-mention-menu [role="option"]',
      'extensions-mention-menu button',
      'extensions-mention-menu li',
      '.mention-menu-item',
      '.tool-mention-item'
    ];
    let partialMatch = null;
    for (const sel of optionSelectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (!D.isCssVisible(el)) continue;
        const txt = D.normText(el.textContent).toLowerCase();
        if (!txt || txt.length >= 180) continue;
        if (txt.indexOf(targetLower) !== -1) return el;
        if (!partialMatch && queryLower.length >= 3 && txt.indexOf(queryLower) !== -1 &&
            /(?:mcp|shell|extension|扩展|工具|local)/i.test(txt)) {
          partialMatch = el;
        }
      }
    }
    return partialMatch;
  }

  async function waitForMentionOption(appName, chipQuery, waitMs) {
    const deadline = Date.now() + Math.max(50, waitMs);
    while (Date.now() < deadline) {
      const matched = findMentionPopoverOption(appName, chipQuery);
      if (matched) return matched;
      await D.sleep(50);
    }
    return findMentionPopoverOption(appName, chipQuery);
  }

  async function injectMcpChipPrefix(editor, prefixConfig, turnId) {
    const appName = (prefixConfig && prefixConfig.app_name) || 'Local Shell Mcp';
    const chipQuery = (prefixConfig && prefixConfig.chip_query) || appName.split(/\s+/)[0] || 'Local';
    const triggerChip = !prefixConfig || prefixConfig.trigger_chip !== false;
    const fallbackPlain = (prefixConfig && prefixConfig.fallback_plain_prefix) || ('@' + appName + ' ');

    if (!triggerChip) {
      await insertTextAtCursor(editor, fallbackPlain);
      return { chipTriggered: false, mode: 'plain' };
    }

    if (dismissOpenOverlays()) {
      await D.sleep(80);
    }

    const totalWaitMs = Math.max(200, Number(prefixConfig && prefixConfig.chip_wait_ms) || 3200);
    const firstWaitMs = Math.max(100, Math.floor(totalWaitMs / 2));
    const queryStr = '@' + chipQuery;
    await insertTextAtCursor(editor, queryStr);

    let matchedOption = await waitForMentionOption(appName, chipQuery, firstWaitMs);
    if (!matchedOption) {
      // Cold-start retry: clear and type '@' separately so Quill/Angular opens the extensions mention menu.
      clearEditor(editor);
      await D.sleep(60);
      await insertTextAtCursor(editor, '@');
      await D.sleep(120);
      await insertTextAtCursor(editor, chipQuery);
      matchedOption = await waitForMentionOption(appName, chipQuery, Math.max(100, totalWaitMs - firstWaitMs));
    }

    if (matchedOption) {
      D.dispatchRealClick(matchedOption);
      await D.sleep(220);
      const currentTxt = editor.innerText || '';
      if (currentTxt && !/\s$/.test(currentTxt)) await insertTextAtCursor(editor, ' ');
      D.sendBridgeEvent({
        type: 'TURN_STAGE',
        turnId: turnId,
        stage: 'chip_bound',
        detail: appName
      });
      return { chipTriggered: true, mode: 'chip' };
    }

    const existingAfterQuery = D.normText(editor.innerText || '');
    if (existingAfterQuery.toLowerCase() === queryStr.toLowerCase() && fallbackPlain.trim().toLowerCase() === queryStr.toLowerCase()) {
      await insertTextAtCursor(editor, ' ');
    } else {
      clearEditor(editor);
      if (D.normText(editor.innerText || '').toLowerCase() !== fallbackPlain.trim().toLowerCase()) {
        await insertTextAtCursor(editor, fallbackPlain);
      } else {
        await insertTextAtCursor(editor, ' ');
      }
    }
    D.sendBridgeEvent({
      type: 'TURN_STAGE',
      turnId: turnId,
      stage: 'chip_fallback',
      detail: 'Mention popover did not appear for "' + appName + '" within ' + totalWaitMs + 'ms; used plain prefix fallback.'
    });
    return { chipTriggered: false, mode: 'fallback' };
  }

  function base64ToFile(imgSpec, idx) {
    const mimeType = imgSpec.mimeType || 'image/png';
    const ext = mimeType.split('/')[1] || 'png';
    const filename = imgSpec.filename || ('upload_' + idx + '.' + ext);
    const binStr = atob(imgSpec.dataBase64 || '');
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
    return new File([bytes], filename, { type: mimeType });
  }

  function getComposerArea(editor) {
    return (editor && editor.closest && (editor.closest('input-container') || editor.closest('input-area-v2, .input-area-container, form')))
      || document.querySelector('input-container, input-area-v2, .input-area-container')
      || document;
  }

  function isAttachedNodePresent(el) {
    if (!el || !el.isConnected || el.hidden) return false;
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      if (cur.hidden) return false;
      const style = window.getComputedStyle(cur);
      // Do NOT reject opacity:0 here — hidden Chrome windows pause CSS enter transitions at opacity:0!
      if (!style || style.display === 'none' || style.visibility === 'hidden') return false;
    }
    return true;
  }

  function countAttachmentPreviews(editor) {
    const area = getComposerArea(editor);
    const primary = Array.from(area.querySelectorAll('uploader-file-preview, gem-media-attachment'))
      .filter(isAttachedNodePresent);
    const selector = [
      'file-preview-chip', '.file-preview', '.image-preview',
      '.attachment-preview', '.attachment-chip', '[data-test-id="file-preview"]', '[data-test-id="file-chip"]',
      '[data-test-id*="attachment"]', 'button[aria-label*="Remove file" i]', 'button[aria-label*="Remove image" i]',
      'button[aria-label*="移除附件"]', 'button[aria-label*="移除文件"]', 'button[aria-label*="移除图片"]',
      'button[aria-label*="删除附件"]', 'img.gem-attachment-style-img', 'img[src^="blob:"]', 'img[src^="data:"]',
      'video[src^="blob:"]', 'video[src^="data:"]', '.file-chip'
    ].join(', ');
    const raw = primary.length
      ? primary
      : Array.from(area.querySelectorAll(selector)).filter(isAttachedNodePresent);
    let count = 0;
    for (const el of raw) {
      let nested = false;
      for (const other of raw) {
        if (other !== el && other.contains(el)) { nested = true; break; }
      }
      if (!nested) count++;
    }
    return count;
  }

  function hasFilenameInComposer(editor, images) {
    if (!Array.isArray(images) || !images.length) return false;
    const area = getComposerArea(editor);
    const hay = String(area.textContent || '') + ' ' + Array.from(area.querySelectorAll('[title], [aria-label]'))
      .map(function (el) { return (el.getAttribute('title') || '') + ' ' + (el.getAttribute('aria-label') || ''); })
      .join(' ');
    for (const im of images) {
      const name = String((im && im.filename) || '').trim();
      if (name && hay.indexOf(name) !== -1) return true;
    }
    return false;
  }

  function hasUploadSpinner(editor) {
    const area = getComposerArea(editor);
    for (const sp of area.querySelectorAll('mat-progress-spinner, mat-progress-bar, [role="progressbar"], .uploading')) {
      if (D.isCssVisible(sp)) return true;
    }
    return false;
  }

  async function attachImages(editor, images, turnId, turnState) {
    if (!Array.isArray(images) || !images.length) return true;
    if (turnState && turnState.cancelled) return false;
    const hasVideo = images.some(function (im) {
      return String((im && im.mimeType) || '').toLowerCase().startsWith('video/');
    });
    const hasNonImage = images.some(function (im) {
      return !String((im && im.mimeType) || '').toLowerCase().startsWith('image/');
    });
    D.sendBridgeEvent({
      type: 'TURN_STAGE',
      turnId: turnId,
      stage: 'uploading',
      detail: 'Attaching ' + images.length + (hasNonImage ? ' file(s)...' : ' image(s)...')
    });

    const beforeCount = countAttachmentPreviews(editor);
    const dt = new DataTransfer();
    for (let i = 0; i < images.length; i++) dt.items.add(base64ToFile(images[i], i + 1));

    const isAttachmentDetected = function () {
      return countAttachmentPreviews(editor) > beforeCount || hasUploadSpinner(editor) || hasFilenameInComposer(editor, images);
    };

    const waitForAttachStart = async function (timeoutMs) {
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        if (turnState && turnState.cancelled) return false;
        if (isAttachmentDetected()) return true;
        await D.sleep(150);
      }
      return !(turnState && turnState.cancelled) && isAttachmentDetected();
    };

    const tryFileInput = async function () {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      const area = getComposerArea(editor);
      let fileInputs = Array.from(area.querySelectorAll('input[type="file"]'));
      if (!fileInputs.length) fileInputs = Array.from(document.querySelectorAll('input[type="file"]'));
      for (const inp of fileInputs) {
        if (turnState && turnState.cancelled) return false;
        if (isAttachmentDetected()) return true;
        try {
          inp.files = dt.files;
          inp.dispatchEvent(new Event('change', { bubbles: true }));
          if (await waitForAttachStart(hasVideo ? 6000 : 2500)) return true;
        } catch (e) { /* try next */ }
      }
      return false;
    };

    const tryPaste = async function () {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      editor.focus();
      editor.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
      return await waitForAttachStart(hasVideo ? 4000 : 3200);
    };

    const tryDrop = async function () {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      const dropTarget = getComposerArea(editor) || editor;
      try {
        dropTarget.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
        return await waitForAttachStart(hasVideo ? 5000 : 2500);
      } catch (e) { /* ignore */ }
      return false;
    };

    let appeared = false;
    if (hasNonImage) {
      appeared = await tryFileInput();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryDrop();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryPaste();
    } else {
      appeared = await tryPaste();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryFileInput();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryDrop();
    }
    if (!appeared || (turnState && turnState.cancelled)) return false;

    const targetCount = beforeCount + images.length;
    const uploadDeadline = Date.now() + (hasVideo ? 75000 : 30000);
    await D.sleep(hasVideo ? 1200 : 500);
    while (Date.now() < uploadDeadline) {
      if (turnState && turnState.cancelled) return false;
      const curCount = countAttachmentPreviews(editor);
      if (!hasUploadSpinner(editor) && (curCount >= targetCount || (hasNonImage && hasFilenameInComposer(editor, images)))) {
        await D.sleep(hasVideo ? 600 : 350);
        if (turnState && turnState.cancelled) return false;
        const settledCount = countAttachmentPreviews(editor);
        if (!hasUploadSpinner(editor) && (settledCount >= targetCount || (hasNonImage && hasFilenameInComposer(editor, images)))) {
          return true;
        }
      }
      await D.sleep(250);
    }
    if (turnState && turnState.cancelled) return false;
    return !hasUploadSpinner(editor) && (countAttachmentPreviews(editor) > beforeCount || hasFilenameInComposer(editor, images));
  }

  Object.assign(D, {
    clearEditor: clearEditor,
    insertTextAtCursor: insertTextAtCursor,
    dismissOpenOverlays: dismissOpenOverlays,
    injectMcpChipPrefix: injectMcpChipPrefix,
    hasUploadSpinner: hasUploadSpinner,
    attachImages: attachImages
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
