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

  function insertTextAtCursor(editor, text) {
    const str = String(text || '');
    if (!str) return;
    editor.focus();
    const beforeLen = (editor.innerText || '').trim().length;

    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);

    const lines = str.split('\n');
    for (let i = 0; i < lines.length; i++) {
      if (lines[i]) document.execCommand('insertText', false, lines[i]);
      if (i < lines.length - 1) {
        const brOk = document.execCommand('insertLineBreak', false, null);
        if (!brOk) {
          editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', shiftKey: true, bubbles: true }));
        }
      }
    }

    if ((editor.innerText || '').trim().length <= beforeLen) {
      try {
        const dt = new DataTransfer();
        dt.setData('text/plain', str);
        editor.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
      } catch (e) { /* ignore */ }
    }

    if ((editor.innerText || '').trim().length <= beforeLen) {
      editor.classList.remove('ql-blank');
      const existingEmpty = editor.children.length === 1 && editor.children[0].tagName === 'P' && !editor.children[0].textContent.trim();
      if (existingEmpty) editor.innerHTML = '';
      for (let i = 0; i < lines.length; i++) {
        const p = document.createElement('p');
        if (lines[i]) p.textContent = lines[i];
        else p.innerHTML = '<br>';
        editor.appendChild(p);
      }
      editor.dispatchEvent(new Event('input', { bubbles: true }));
    }

    if ((editor.innerText || '').trim().length <= beforeLen) {
      editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: str }));
    }
  }

  function findMentionPopoverOption(appName) {
    const targetLower = D.normText(appName).toLowerCase();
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
    for (const sel of optionSelectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (!D.isVisible(el)) continue;
        const txt = D.normText(el.textContent).toLowerCase();
        if (txt && txt.indexOf(targetLower) !== -1 && txt.length < 180) return el;
      }
    }
    return null;
  }

  async function injectMcpChipPrefix(editor, prefixConfig, turnId) {
    const appName = (prefixConfig && prefixConfig.app_name) || 'Local Shell Mcp';
    const chipQuery = (prefixConfig && prefixConfig.chip_query) || appName.split(/\s+/)[0] || 'Local';
    const triggerChip = !prefixConfig || prefixConfig.trigger_chip !== false;
    const fallbackPlain = (prefixConfig && prefixConfig.fallback_plain_prefix) || ('@' + appName + ' ');

    if (!triggerChip) {
      insertTextAtCursor(editor, fallbackPlain);
      return { chipTriggered: false, mode: 'plain' };
    }

    const queryStr = '@' + chipQuery;
    insertTextAtCursor(editor, queryStr);

    const deadline = Date.now() + 700;
    let matchedOption = null;
    while (Date.now() < deadline) {
      matchedOption = findMentionPopoverOption(appName);
      if (matchedOption) break;
      await D.sleep(45);
    }

    if (matchedOption) {
      D.dispatchRealClick(matchedOption);
      await D.sleep(220);
      const currentTxt = editor.innerText || '';
      if (currentTxt && !/\s$/.test(currentTxt)) insertTextAtCursor(editor, ' ');
      return { chipTriggered: true, mode: 'chip' };
    }

    const existingAfterQuery = D.normText(editor.innerText || '');
    if (existingAfterQuery.toLowerCase() === queryStr.toLowerCase() && fallbackPlain.trim().toLowerCase() === queryStr.toLowerCase()) {
      insertTextAtCursor(editor, ' ');
    } else {
      clearEditor(editor);
      if (D.normText(editor.innerText || '').toLowerCase() !== fallbackPlain.trim().toLowerCase()) {
        insertTextAtCursor(editor, fallbackPlain);
      } else {
        insertTextAtCursor(editor, ' ');
      }
    }
    D.sendBridgeEvent({
      type: 'TURN_STAGE',
      turnId: turnId,
      stage: 'chip_fallback',
      detail: 'Mention popover did not appear for "' + appName + '"; used plain prefix fallback.'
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
    return (editor && editor.closest && editor.closest('input-area-v2, .input-area-container, form'))
      || document.querySelector('input-area-v2, .input-area-container')
      || document;
  }

  function countAttachmentPreviews(editor) {
    const area = getComposerArea(editor);
    const selector = [
      'uploader-file-preview', 'uploader-file-preview-container', '.file-preview', '.image-preview',
      '.attachment-preview', '.attachment-chip', '[data-test-id="file-preview"]', '[data-test-id="file-chip"]',
      '[data-test-id*="attachment"]', 'button[aria-label*="Remove file" i]', 'button[aria-label*="移除"]',
      'button[aria-label*="删除附件"]', 'img[src^="blob:"]', 'img[src^="data:"]', 'video[src^="blob:"]',
      'video[src^="data:"]', '.file-chip'
    ].join(', ');
    const raw = Array.from(area.querySelectorAll(selector)).filter(function (el) { return D.isVisible(el); });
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
      if (D.isVisible(sp)) return true;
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
      return await waitForAttachStart(hasVideo ? 3000 : 2000);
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
    injectMcpChipPrefix: injectMcpChipPrefix,
    hasUploadSpinner: hasUploadSpinner,
    attachImages: attachImages
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
