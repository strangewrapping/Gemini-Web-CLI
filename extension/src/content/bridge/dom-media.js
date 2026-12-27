/*
 * Gemini Web Local Bridge — Generation-time file/artifact URL binding & blob reader (no webpage clicking).
 */
(function (root) {
  'use strict';

  const D = root.__GWB_DOM__ = root.__GWB_DOM__ || {};

  const FILE_EXT_RE = /\.(pdf|docx?|pptx?|xlsx?|csv|zip|rar|7z|tar|gz|tgz|epub|mp4|webm|mp3|wav|rtf|json|xml|txt|md)$/i;
  const SIZE_RE = /\b(\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|KiB|MiB|GiB))\b/i;
  const EXT_MIME_MAP = {
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.csv': 'text/csv',
    '.zip': 'application/zip',
    '.rar': 'application/vnd.rar',
    '.7z': 'application/x-7z-compressed',
    '.tar': 'application/x-tar',
    '.gz': 'application/gzip',
    '.tgz': 'application/gzip',
    '.epub': 'application/epub+zip',
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.rtf': 'application/rtf',
    '.json': 'application/json',
    '.txt': 'text/plain',
    '.md': 'text/markdown'
  };

  let fileSeq = 0;

  function resolveAbsoluteUrl(rawHref) {
    const s = String(rawHref || '').trim();
    if (!s || s.startsWith('#') || /^javascript:/i.test(s)) return '';
    if (/^(?:https?:|blob:|data:)/i.test(s)) return s;
    try {
      return new URL(s, (typeof location !== 'undefined' && location.href) || 'https://gemini.google.com/').href;
    } catch (e) {
      return '';
    }
  }

  function guessExtAndName(rawName, href) {
    let name = D.normText(rawName || '').replace(/[\r\n\t]+/g, ' ').trim();
    let urlPathName = '';
    if (href && /^https?:\/\//i.test(href)) {
      try {
        const u = new URL(href);
        const seg = decodeURIComponent(u.pathname.split('/').pop() || '');
        if (seg && FILE_EXT_RE.test(seg)) urlPathName = seg;
        const qName = u.searchParams.get('filename') || u.searchParams.get('file') || '';
        if (!urlPathName && qName && FILE_EXT_RE.test(qName)) urlPathName = qName;
      } catch (e) {}
    }
    if (!name || !FILE_EXT_RE.test(name)) {
      const mInName = name.match(/([^\s/\\:*?"<>|]+\.(?:pdf|docx?|pptx?|xlsx?|csv|zip|rar|7z|tar|gz|tgz|epub|mp4|webm|mp3|wav|rtf))/i);
      if (mInName) name = mInName[1];
      else if (urlPathName) name = urlPathName;
    }
    name = name.replace(/[<>:"/\\|?*]+/g, '_').trim();
    const extM = (name || urlPathName).match(FILE_EXT_RE);
    const ext = extM ? ('.' + extM[1].toLowerCase()) : '';
    if (!name) name = ext ? ('download' + ext) : 'attachment';
    if (name.length > 96) name = name.slice(0, 96);
    return { filename: name, ext: ext, mimeType: EXT_MIME_MAP[ext] || 'application/octet-stream' };
  }

  function isIgnoredDownloadNode(el) {
    if (!el || !el.closest) return true;
    if (el.closest('source-footnote, sources-carousel, .citation-chip, [data-testid="chat-response-action-bar"], .response-footer, .feedback, .action-bar, model-thoughts')) {
      return true;
    }
    const label = D.normText((el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('data-test-id') || el.getAttribute('data-testid'))) || el.textContent || '');
    if (/(copy|复制|listen|朗读|tts|share|分享|export\s+to\s+sheets|导出到表格|download\s+full\s+size|下载完整尺寸|下载图片|download\s+image)/i.test(label)) {
      return true;
    }
    return false;
  }

  function extractBoundUrlFromNode(el) {
    if (!el || !el.getAttribute) return '';
    for (const attr of ['href', 'data-download-url', 'data-url', 'data-href', 'src']) {
      const val = resolveAbsoluteUrl(el.getAttribute(attr));
      if (val) return val;
    }
    if (el.querySelector) {
      const nested = el.querySelector('a[href], [data-download-url], [data-url], source[src], video[src], audio[src]');
      if (nested) {
        for (const attr of ['href', 'data-download-url', 'data-url', 'src']) {
          const val = resolveAbsoluteUrl(nested.getAttribute(attr));
          if (val) return val;
        }
      }
    }
    return '';
  }

  function nextFileId() {
    fileSeq += 1;
    return 'gwb_file_' + Date.now().toString(36) + '_' + fileSeq;
  }

  function captureResponseFiles(container) {
    if (!container) return [];
    const results = [];
    const seenKeys = new Set();

    const addItem = function (rec) {
      const key = rec.url ? ('u:' + rec.url) : ('n:' + rec.filename.toLowerCase());
      if (seenKeys.has(key)) return;
      seenKeys.add(key);
      results.push(rec);
    };

    // 1) All <a> links with explicit download attr, blob/data docs, downloadable file ext, or Google download URLs
    for (const a of Array.from(container.querySelectorAll('a[href]'))) {
      if (isIgnoredDownloadNode(a)) continue;
      const href = resolveAbsoluteUrl(a.getAttribute('href'));
      if (!href) continue;
      const dlAttr = String(a.getAttribute('download') || '').trim();
      const rawLabel = D.normText(a.textContent || a.getAttribute('aria-label') || a.getAttribute('title') || '');
      const hasDlAttr = a.hasAttribute('download');
      const isBlobOrDataDoc = /^blob:/i.test(href) || /^data:(?:application|text|audio|video)\//i.test(href);
      const hasFileExt = FILE_EXT_RE.test(href.split('?')[0]) || FILE_EXT_RE.test(dlAttr) || FILE_EXT_RE.test(rawLabel);
      const isGoogleDownload = /(?:googleusercontent\.com|storage\.googleapis\.com|drive\.google\.com\/uc|\/download\b|[?&]export=download)/i.test(href);
      if (!hasDlAttr && !isBlobOrDataDoc && !hasFileExt && !isGoogleDownload) continue;
      if (!hasDlAttr && /\.(?:png|jpe?g|webp|gif|svg)(?:$|\?)/i.test(href)) continue;

      const guessed = guessExtAndName(dlAttr || rawLabel, href);
      if (!guessed.ext && !hasDlAttr && !isBlobOrDataDoc) continue;
      const cardText = D.normText((a.parentElement && a.parentElement.innerText) || rawLabel);
      const sizeM = cardText.match(SIZE_RE);
      addItem({
        fileId: nextFileId(),
        filename: guessed.filename,
        ext: guessed.ext,
        mimeType: guessed.mimeType,
        url: href,
        sizeText: sizeM ? sizeM[1] : '',
        sourceType: /^blob:/i.test(href) ? 'blob' : (/^data:/i.test(href) ? 'data' : 'url'),
        label: rawLabel || guessed.filename
      });
    }

    // 2) File / artifact / media cards with embedded URLs (data-download-url, video/audio src, nested links)
    const cardSelectors = [
      'download-generated-file',
      '[data-download-url]',
      '[class*="file-attachment"]',
      '[class*="generated-file"]',
      '[class*="artifact-card"]',
      'video[src]',
      'audio[src]'
    ].join(', ');
    for (const card of Array.from(container.querySelectorAll(cardSelectors))) {
      if (isIgnoredDownloadNode(card)) continue;
      if (card.closest('generated-image, image-container, single-image, [class*="generated-image"]')) continue;
      const boundUrl = extractBoundUrlFromNode(card);
      if (!boundUrl) continue;
      const cardText = D.normText(card.innerText || card.getAttribute('aria-label') || card.getAttribute('title') || '');
      const guessed = guessExtAndName(cardText, boundUrl);
      if (!guessed.ext && !/^blob:|^data:/i.test(boundUrl)) continue;
      const sizeM = cardText.match(SIZE_RE);
      addItem({
        fileId: nextFileId(),
        filename: guessed.filename,
        ext: guessed.ext,
        mimeType: guessed.mimeType,
        url: boundUrl,
        sizeText: sizeM ? sizeM[1] : '',
        sourceType: /^blob:/i.test(boundUrl) ? 'blob' : (/^data:/i.test(boundUrl) ? 'data' : 'url'),
        label: guessed.filename
      });
    }

    return results;
  }

  async function readBoundBlobUrl(payload) {
    const url = String((payload && payload.url) || '').trim();
    if (!url || !/^blob:/i.test(url)) {
      return { ok: false, error: 'Only blob: URLs require page-context fetching.' };
    }
    try {
      const resp = await fetch(url);
      if (!resp.ok) return { ok: false, error: 'HTTP ' + resp.status };
      const buf = await resp.arrayBuffer();
      if (!buf.byteLength) return { ok: false, error: 'Empty blob response.' };
      if (buf.byteLength > 25 * 1024 * 1024) {
        return { ok: false, error: 'Blob file exceeds 25 MB inline transfer limit.' };
      }
      const bytes = new Uint8Array(buf);
      let binary = '';
      const chunkSize = 0x8000;
      for (let i = 0; i < bytes.length; i += chunkSize) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
      }
      return {
        ok: true,
        mode: 'inline_base64',
        dataBase64: btoa(binary),
        mimeType: (resp.headers.get('content-type') || 'application/octet-stream').split(';')[0].trim(),
        sizeBytes: bytes.length
      };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e) };
    }
  }

  Object.assign(D, {
    captureResponseFiles: captureResponseFiles,
    readBoundBlobUrl: readBoundBlobUrl
  });
})(typeof globalThis !== 'undefined' ? globalThis : window);
