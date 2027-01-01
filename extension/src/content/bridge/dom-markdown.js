/*
 * Gemini Web Local Bridge — HTML-to-Markdown extraction, thinking trace capture, transcript & output images.
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  function isIgnoredUiNode(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
    const tag = el.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style' || tag === 'svg' || tag === 'mat-icon' || tag === 'button') return true;
    if (tag === 'remy-confirmation-card-v2' || tag === 'model-thoughts' || tag === 'thought-chip') return true;
    if (el.getAttribute('aria-hidden') === 'true') return true;
    if (el.getAttribute('role') === 'toolbar' || el.getAttribute('data-testid') === 'chat-response-action-bar') return true;
    const cls = String(el.className || '');
    if (/(copy-button|feedback|action-bar|response-footer|table-footer|export-sheets|tts-button|visually-hidden|cdk-visually-hidden|sr-only|thoughts-header|code-block-decoration)/i.test(cls)) {
      return true;
    }
    const testId = String(el.getAttribute('data-test-id') || el.getAttribute('data-testid') || '');
    return /(export-to-sheets|copy-table|table-footer)/i.test(testId);
  }

  function extractCodeBlockMarkdown(el) {
    let lang = '';
    const langEl = el.querySelector ? el.querySelector('.code-block-decoration span, .language-label, [data-test-id="code-language"]') : null;
    if (langEl) lang = D.normText(langEl.textContent).toLowerCase().replace(/[^a-z0-9_+-]/g, '');
    const codeEl = el.querySelector ? el.querySelector('pre code, code, pre') : null;
    if (!lang && codeEl && codeEl.className) {
      const m = String(codeEl.className).match(/language-([a-z0-9_+-]+)/i);
      if (m) lang = m[1].toLowerCase();
    }
    const raw = codeEl ? (codeEl.textContent || '') : (el.textContent || '');
    const body = raw.replace(/\r\n/g, '\n').replace(/\n+$/, '');
    if (!body.trim()) return '';
    let fenceLen = 3;
    const runs = body.match(/`{3,}/g);
    if (runs) {
      for (let i = 0; i < runs.length; i++) {
        if (runs[i].length >= fenceLen) fenceLen = runs[i].length + 1;
      }
    }
    const fence = '`'.repeat(fenceLen);
    return '\n' + fence + lang + '\n' + body + '\n' + fence + '\n';
  }

  function extractTableMarkdown(tableEl) {
    const rows = Array.from(tableEl.querySelectorAll('tr'));
    if (!rows.length) return '';
    const matrix = rows.map(function (tr) {
      return Array.from(tr.querySelectorAll('th, td')).map(function (cell) {
        return domToMarkdown(cell).replace(/\n+/g, ' ').replace(/\|/g, '\\|').trim();
      });
    }).filter(function (r) { return r.length > 0; });
    if (!matrix.length) return '';
    const colCount = Math.max.apply(null, matrix.map(function (r) { return r.length; }));
    const padRow = function (r) {
      while (r.length < colCount) r.push('');
      return '| ' + r.join(' | ') + ' |';
    };
    const lines = [padRow(matrix[0]), '| ' + Array(colCount).fill('---').join(' | ') + ' |'];
    for (let i = 1; i < matrix.length; i++) lines.push(padRow(matrix[i]));
    return '\n' + lines.join('\n') + '\n';
  }

  function childrenToMarkdown(el, depth) {
    let out = '';
    for (let i = 0; i < el.childNodes.length; i++) out += domToMarkdown(el.childNodes[i], depth);
    return out;
  }

  function domToMarkdown(node, listDepth) {
    if (!node) return '';
    const depth = listDepth || 0;
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    if (isIgnoredUiNode(node)) return '';
    const tag = node.tagName.toLowerCase();
    if (tag === 'code-block' || tag === 'pre') return extractCodeBlockMarkdown(node);
    if (tag === 'code') return '`' + (node.textContent || '').replace(/`/g, '\\`') + '`';
    if (tag === 'br') return '\n';
    if (tag === 'hr') return '\n---\n';
    if (tag === 'table') return extractTableMarkdown(node);
    if (tag === 'a') {
      const href = node.getAttribute('href') || '';
      const label = D.normText(childrenToMarkdown(node, depth));
      return (href && /^https?:\/\//i.test(href)) ? ('[' + (label || href) + '](' + href + ')') : label;
    }
    if (/^h[1-6]$/.test(tag)) {
      const lvl = Number(tag.charAt(1));
      const inner = D.normText(childrenToMarkdown(node, depth));
      return inner ? ('\n' + '#'.repeat(lvl) + ' ' + inner + '\n\n') : '';
    }
    if (tag === 'strong' || tag === 'b') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? ('**' + inner + '**') : '';
    }
    if (tag === 'em' || tag === 'i') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? ('*' + inner + '*') : '';
    }
    if (tag === 'blockquote') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? ('\n' + inner.split('\n').map(function (l) { return '> ' + l; }).join('\n') + '\n\n') : '';
    }
    if (tag === 'ul' || tag === 'ol') {
      const items = Array.from(node.children).filter(function (c) { return c.tagName && c.tagName.toLowerCase() === 'li'; });
      const indent = '  '.repeat(depth);
      const lines = items.map(function (li, idx) {
        return indent + (tag === 'ol' ? ((idx + 1) + '. ') : '- ') + childrenToMarkdown(li, depth + 1).trim();
      });
      return '\n' + lines.join('\n') + '\n';
    }
    if (tag === 'p') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? (inner + '\n\n') : '';
    }
    return childrenToMarkdown(node, depth);
  }

  function autoExpandThoughtsIfCollapsed(container, expandedSet) {
    if (!container) return;
    const toggleBtns = container.querySelectorAll(
      'model-thoughts button.thoughts-header-button, model-thoughts button[data-test-id*="thought"], thought-chip button, button.thoughts-header-button, button[data-test-id*="thought-toggle"], button[data-test-id*="thoughts-toggle"]'
    );
    const thoughtLabelRe = /^(?:show\s*thinking|thinking(?:\s+process)?|thought\s*for\b|显示思考过程|显示思路|展开思考|思考过程|已思考)/i;
    for (const btn of toggleBtns) {
      if (expandedSet.has(btn) || !D.isCssVisible(btn)) continue;
      if (btn.closest && btn.closest('message-content, table, code-block, message-actions, .response-footer, .table-footer, remy-confirmation-card-v2, user-query, generated-image, image-container, single-image, gem-media-attachment')) {
        continue;
      }
      const hasPopup = String(btn.getAttribute('aria-haspopup') || '').toLowerCase();
      if (hasPopup === 'menu' || hasPopup === 'listbox' || hasPopup === 'dialog') continue;
      if (/(?:mat-mdc-menu-trigger|mat-menu-trigger|export|copy|more|download|image|preview)/i.test(String(btn.className || ''))) {
        continue;
      }
      const ariaExp = btn.getAttribute('aria-expanded');
      if (ariaExp === 'true') continue;
      const txt = D.normText(btn.textContent || btn.getAttribute('aria-label') || '');
      if (thoughtLabelRe.test(txt)) {
        expandedSet.add(btn);
        D.dispatchRealClick(btn);
      }
    }
  }

  function isInsideThoughtNode(el) {
    if (!el || !el.closest) return false;
    return !!el.closest(
      'model-thoughts, thought-chip, [data-test-id*="thought"], [class*="model-thoughts"], [class*="thoughts-content"], [class*="thought-body"], remy-confirmation-card-v2'
    );
  }

  function extractThinkingText(container) {
    if (!container) return '';
    const parts = [];
    const seen = new Set();
    const ignoreLabelRe = /^(show\s*thinking|hide\s*thinking|thinking|thinking\s*it\s*through\.{0,3}|thought\s*for\s*\d+|显示思考过程|隐藏思考过程|思考过程|已思考|gemini\s*(?:said|[说說]))$/i;
    const pushLine = function (raw) {
      const txt = D.normText(raw);
      if (!txt || txt.length < 3 || txt.length > 320 || ignoreLabelRe.test(txt) || seen.has(txt)) return;
      seen.add(txt);
      parts.push(txt);
    };

    const bodyNodes = container.querySelectorAll(
      'model-thoughts .thoughts-content, model-thoughts .markdown, model-thoughts .thought-body, model-thoughts p, [data-test-id="thoughts-content"], [class*="trajectory"] p, [class*="reasoning"] p, [class*="step-detail"]'
    );
    for (const el of bodyNodes) {
      if (el.closest('button') || el.closest('message-content')) continue;
      pushLine(el.textContent);
    }

    const firstMsg = container.querySelector('message-content, .model-response-text, [data-model-response-turn-id]');
    for (const el of container.querySelectorAll('button, [role="button"], li, p, span, div')) {
      if (!D.isCssVisible(el)) continue;
      if (el.closest && el.closest('.cdk-visually-hidden, .sr-only, .visually-hidden, [class*="visually-hidden"]')) continue;
      if (firstMsg && (el === firstMsg || firstMsg.contains(el) || el.contains(firstMsg))) continue;
      if (firstMsg && (el.compareDocumentPosition(firstMsg) & Node.DOCUMENT_POSITION_FOLLOWING) === 0) continue;
      if (el.closest('remy-confirmation-card-v2, .response-footer, source-footnote, sources-carousel, .action-bar, .feedback, [data-testid="chat-response-action-bar"], [role="toolbar"]')) continue;
      if (el.querySelector('div, p, li, ul, ol, section, article, button')) continue;
      const clone = el.cloneNode(true);
      clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      pushLine(clone.textContent);
    }
    return parts.join('\n').trim();
  }

  function extractResponseMarkdown(container) {
    if (!container) return '';
    const collectNonNested = function (nodes) {
      const list = Array.from(nodes).filter(function (el) {
        if (!el.isConnected || isInsideThoughtNode(el)) return false;
        for (let cur = el; cur && cur !== container.parentElement; cur = cur.parentElement) {
          const style = window.getComputedStyle(cur);
          if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0' ||
              cur.hidden || cur.getAttribute('aria-hidden') === 'true') return false;
        }
        return true;
      });
      return list.filter(function (el) {
        return !list.some(function (other) { return other !== el && other.contains(el); });
      });
    };

    let roots = collectNonNested(container.querySelectorAll('message-content, .model-response-text, [data-model-response-turn-id]'));
    if (!roots.length && container.matches && container.matches('message-content, .model-response-text, [data-model-response-turn-id]')) {
      roots = collectNonNested([container]);
    }
    if (!roots.length) return '';

    let md = roots.map(function (r) { return domToMarkdown(r, 0).trim(); }).filter(Boolean).join('\n\n');
    const linksInMd = new Set();
    const linkRe = /https?:\/\/[^\s)]+/g;
    let m;
    while ((m = linkRe.exec(md)) !== null) linksInMd.add(m[0]);

    const extraSources = [];
    const sourceLinks = container.querySelectorAll(
      'source-footnote a[href^="http"], sources-carousel a[href^="http"], .citation-chip a[href^="http"], [data-test-id*="source"] a[href^="http"]'
    );
    for (const a of sourceLinks) {
      const href = a.getAttribute('href');
      if (!href || linksInMd.has(href)) continue;
      linksInMd.add(href);
      extraSources.push('- [' + (D.normText(a.textContent) || href) + '](' + href + ')');
    }
    if (extraSources.length) md = md.trimEnd() + '\n\n**Sources:**\n' + extraSources.join('\n');
    return md.replace(/\n{3,}/g, '\n\n').trim();
  }

  function countSourceChips(container) {
    if (!container) return 0;
    const seen = new Set();
    for (const a of container.querySelectorAll('source-footnote a[href^="http"], sources-carousel a[href^="http"], .citation-chip a[href^="http"], [data-test-id*="source"] a[href^="http"]')) {
      const href = a.getAttribute('href');
      if (href) seen.add(href);
    }
    return seen.size;
  }

  async function captureResponseImages(container, minPx) {
    if (!container) return [];
    const waitDeadline = Date.now() + 4000;
    while (Date.now() < waitDeadline) {
      const pending = Array.from(container.querySelectorAll('img')).some(function (im) {
        const s = im.currentSrc || im.src || '';
        return s && s.indexOf('favicon') === -1 && (!im.complete || im.naturalWidth === 0);
      });
      if (!pending) break;
      await D.sleep(250);
    }
    const threshold = Number(minPx) || 128;
    const seenSrc = new Set();
    const captured = [];
    for (const img of Array.from(container.querySelectorAll('img'))) {
      const src = img.currentSrc || img.src || '';
      if (!src || seenSrc.has(src) || src.indexOf('favicon') !== -1 || src.indexOf('avatar') !== -1) continue;
      const w = img.naturalWidth || img.width || 0;
      const h = img.naturalHeight || img.height || 0;
      if (w < threshold || h < threshold) continue;
      seenSrc.add(src);
      try {
        if (src.startsWith('data:image/')) {
          const parts = src.split(',');
          const mimeMatch = parts[0].match(/data:([^;]+);base64/);
          captured.push({ mimeType: mimeMatch ? mimeMatch[1] : 'image/png', dataBase64: parts[1] || '', alt: img.alt || 'Generated image' });
          continue;
        }
        const resp = await new Promise(function (resolve) {
          chrome.runtime.sendMessage({ type: 'BRIDGE_FETCH_IMAGE', url: src }, function (r) {
            resolve(chrome.runtime.lastError ? { ok: false, error: chrome.runtime.lastError.message } : (r || { ok: false }));
          });
        });
        if (resp && resp.ok && resp.data && resp.data.dataBase64) {
          captured.push({
            mimeType: resp.data.mimeType || 'image/png',
            dataBase64: resp.data.dataBase64,
            alt: img.alt || 'Generated image',
            width: resp.data.width || w || 0,
            height: resp.data.height || h || 0,
            previewRgb: resp.data.previewRgb || null
          });
        }
      } catch (e) { /* skip broken image */ }
    }
    return captured;
  }

  function extractConversationTranscript() {
    const userNodes = D.getUserQueryContainers ? D.getUserQueryContainers() : Array.from(document.querySelectorAll('user-query'));
    const respNodes = D.getResponseContainers();

    const tagged = [];
    for (const u of userNodes) tagged.push({ role: 'user', el: u });
    for (const r of respNodes) tagged.push({ role: 'assistant', el: r });
    tagged.sort(function (a, b) {
      if (a.el === b.el) return 0;
      return (a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1;
    });

    const messages = [];
    let totalChars = 0;
    for (const item of tagged) {
      let text = '';
      if (item.role === 'user') {
        const innerTarget = (item.el.querySelector && item.el.querySelector('.query-text, [data-test-id="query-text"], .user-query-bubble-with-background')) || item.el;
        const clone = innerTarget.cloneNode(true);
        if (clone.querySelectorAll) {
          clone.querySelectorAll('button, mat-icon, svg, textarea, [hidden], [aria-hidden="true"], .cdk-visually-hidden, .visually-hidden, .sr-only').forEach(function (n) { n.remove(); });
        }
        text = String(clone.innerText || clone.textContent || '').trim().replace(/^(?:你说|You\s+said)\s*[:：]?\s*/i, '').trim();
      } else {
        text = extractResponseMarkdown(item.el) || D.normText(item.el.innerText || item.el.textContent || '');
        text = text.replace(/^(?:Gemini\s*说|Gemini\s+said)\s*[:：]?\s*/i, '').trim();
      }
      if (!text) continue;
      totalChars += text.length;
      messages.push({ role: item.role, text: text, chars: text.length });
    }

    let title = '';
    const titleEl = document.querySelector('.conversation-title, [data-test-id="conversation-title"], a.selected[href*="/app/"], .conversation.selected');
    if (titleEl) title = D.normText(titleEl.textContent || '');
    if (!title && document.title) title = D.normText(document.title.replace(/\s*[-|–]\s*Google\s*Gemini\s*$/i, ''));

    return {
      ok: true,
      url: location.href,
      conversationId: D.extractConversationIdFromUrl(location.href),
      title: title,
      messages: messages,
      totalChars: totalChars,
      contextStats: D.estimateDomContext()
    };
  }

  function computeMarkdownDelta(prevText, nextText) {
    if (!nextText || nextText === prevText) return '';
    if (!prevText) return nextText;
    if (nextText.startsWith(prevText)) return nextText.slice(prevText.length);
    const plainLast = prevText.replace(/\*\*/g, '');
    const tail = plainLast.slice(-16);
    const plainMd = nextText.replace(/\*\*/g, '');
    const searchFrom = Math.max(0, plainLast.length - 48);
    let tailIdx = tail.length >= 2 ? plainMd.indexOf(tail, searchFrom) : -1;
    let tailLen = tail.length;
    if (tailIdx === -1) {
      const lastNl = plainLast.lastIndexOf('\n');
      if (lastNl !== -1) {
        const lineTail = plainLast.slice(lastNl + 1).slice(-16);
        if (lineTail.length >= 4) {
          tailIdx = plainMd.indexOf(lineTail, Math.max(0, lastNl));
          tailLen = lineTail.length;
        }
      }
    }
    if (tailIdx !== -1) {
      let need = plainMd.slice(tailIdx + tailLen).length;
      let cut = nextText.length;
      while (cut > 0 && need > 0) {
        cut--;
        if (nextText[cut] !== '*') need--;
      }
      return nextText.slice(cut);
    }
    let p = 0;
    const maxP = Math.min(prevText.length, nextText.length);
    while (p < maxP && prevText.charCodeAt(p) === nextText.charCodeAt(p)) p++;
    return nextText.slice(p);
  }

  Object.assign(D, {
    autoExpandThoughtsIfCollapsed: autoExpandThoughtsIfCollapsed,
    extractThinkingText: extractThinkingText,
    extractResponseMarkdown: extractResponseMarkdown,
    countSourceChips: countSourceChips,
    captureResponseImages: captureResponseImages,
    extractConversationTranscript: extractConversationTranscript,
    computeMarkdownDelta: computeMarkdownDelta
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
