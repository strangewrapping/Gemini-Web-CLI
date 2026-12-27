/*
 * Gemini Web Local Bridge — Service Worker image fetcher (with compact RGB preview) & direct URL downloads.
 */
(function (root) {
  'use strict';

  const W = root.__GWB_WS__ = root.__GWB_WS__ || {};

  function uint8ToBase64(bytes) {
    let binary = '';
    const chunkSize = 0x8000;
    for (let i = 0; i < bytes.length; i += chunkSize) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    return btoa(binary);
  }

  async function buildCompactRgbPreview(blob) {
    if (typeof createImageBitmap !== 'function' || typeof OffscreenCanvas !== 'function') return null;
    try {
      const bmp = await createImageBitmap(blob);
      const origW = bmp.width || 0;
      const origH = bmp.height || 0;
      if (!origW || !origH) {
        if (typeof bmp.close === 'function') bmp.close();
        return null;
      }
      const maxW = 160;
      const maxH = 104;
      const scale = Math.min(maxW / origW, maxH / origH, 1.0);
      const tw = Math.max(4, Math.round(origW * scale));
      let th = Math.max(2, Math.round(origH * scale));
      if (th % 2 === 1) th = Math.min(maxH, th + 1);
      const canvas = new OffscreenCanvas(tw, th);
      const ctx = canvas.getContext('2d');
      if (!ctx) {
        if (typeof bmp.close === 'function') bmp.close();
        return null;
      }
      ctx.drawImage(bmp, 0, 0, tw, th);
      if (typeof bmp.close === 'function') bmp.close();
      const imgData = ctx.getImageData(0, 0, tw, th).data;
      const rgb = new Uint8Array(tw * th * 3);
      for (let i = 0, j = 0; i < imgData.length; i += 4, j += 3) {
        const a = imgData[i + 3];
        if (a === 255) {
          rgb[j] = imgData[i];
          rgb[j + 1] = imgData[i + 1];
          rgb[j + 2] = imgData[i + 2];
        } else {
          const inv = 255 - a;
          rgb[j] = (imgData[i] * a + 17 * inv) >> 8;
          rgb[j + 1] = (imgData[i + 1] * a + 20 * inv) >> 8;
          rgb[j + 2] = (imgData[i + 2] * a + 38 * inv) >> 8;
        }
      }
      return { w: tw, h: th, origW: origW, origH: origH, rgbBase64: uint8ToBase64(rgb) };
    } catch (e) {
      return null;
    }
  }

  async function fetchImageAsBase64(url) {
    const resp = await fetch(url, { credentials: 'include' });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const contentType = (resp.headers.get('content-type') || 'image/png').split(';')[0].trim();
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const previewRgb = await buildCompactRgbPreview(new Blob([bytes], { type: contentType }));
    return {
      mimeType: contentType,
      dataBase64: uint8ToBase64(bytes),
      sizeBytes: bytes.length,
      width: previewRgb ? previewRgb.origW : 0,
      height: previewRgb ? previewRgb.origH : 0,
      previewRgb: previewRgb
    };
  }

  function sanitizeDownloadName(name) {
    const clean = String(name || '')
      .replace(/[\\/:*?"<>|]+/g, '_')
      .replace(/^\.+/, '')
      .trim();
    return clean ? clean.slice(0, 120) : '';
  }

  function waitForChromeDownloadComplete(downloadId, timeoutMs) {
    return new Promise(function (resolve, reject) {
      let finished = false;
      const done = function (err, item) {
        if (finished) return;
        finished = true;
        clearTimeout(timer);
        if (chrome.downloads && chrome.downloads.onChanged) {
          try { chrome.downloads.onChanged.removeListener(onChanged); } catch (e) {}
        }
        if (err) reject(err);
        else resolve(item);
      };

      const checkNow = function () {
        chrome.downloads.search({ id: downloadId }, function (items) {
          if (chrome.runtime.lastError) return;
          const it = items && items[0];
          if (!it) return;
          if (it.state === 'complete') done(null, it);
          else if (it.state === 'interrupted') done(new Error(it.error || 'Download interrupted'));
        });
      };

      const onChanged = function (delta) {
        if (!delta || delta.id !== downloadId) return;
        if (delta.state && (delta.state.current === 'complete' || delta.state.current === 'interrupted')) {
          checkNow();
        }
      };

      const timer = setTimeout(function () {
        done(new Error('Browser download timed out'));
      }, timeoutMs || 120000);

      chrome.downloads.onChanged.addListener(onChanged);
      checkNow();
    });
  }

  async function downloadFileViaExtension(msg) {
    const url = String((msg && msg.url) || '').trim();
    const safeName = sanitizeDownloadName((msg && msg.filename) || '');
    const hasDownloadsApi = !!(typeof chrome !== 'undefined' && chrome.downloads && typeof chrome.downloads.download === 'function');

    if (!url) {
      return { ok: false, error: 'No bound download URL on this file card.' };
    }

    // 1) Direct background download of the bound URL via Chrome native downloads API (zero webpage clicking / zero tab wake)
    if (hasDownloadsApi && (/^https?:\/\//i.test(url) || /^data:/i.test(url))) {
      const dlOpts = { url: url, conflictAction: 'uniquify', saveAs: false };
      if (safeName) dlOpts.filename = safeName;
      const downloadId = await new Promise(function (resolve, reject) {
        chrome.downloads.download(dlOpts, function (id) {
          if (chrome.runtime.lastError || !id) {
            reject(new Error((chrome.runtime.lastError && chrome.runtime.lastError.message) || 'chrome.downloads.download failed'));
            return;
          }
          resolve(id);
        });
      });
      const item = await waitForChromeDownloadComplete(downloadId, 120000);
      return {
        ok: true,
        localPath: item.filename || '',
        sizeBytes: Number(item.fileSize || item.totalBytes || 0),
        mimeType: item.mime || ''
      };
    }

    // 2) Bound blob: URL -> read cleanly in background page context without clicking or activating tab
    if (/^blob:/i.test(url)) {
      const tab = await W.findGeminiTab(false);
      if (!tab || !tab.id) {
        return { ok: false, error: 'Gemini tab is closed; blob: URL expired.' };
      }
      const res = await W.ensureContentScriptAndSend(tab, {
        type: 'BRIDGE_READ_BOUND_BLOB',
        payload: { url: url, filename: safeName }
      });
      if (res && res.ok && res.dataBase64) {
        return {
          ok: true,
          dataBase64: res.dataBase64,
          mimeType: res.mimeType || 'application/octet-stream',
          sizeBytes: Number(res.sizeBytes || 0),
          filename: safeName || 'download'
        };
      }
      return { ok: false, error: (res && res.error) || 'Failed to read bound blob URL.' };
    }

    // 3) Fallback when chrome.downloads permission is not active yet: fetch bound URL directly in Service Worker
    if (/^https?:\/\//i.test(url)) {
      const resp = await fetch(url, { credentials: 'include' });
      if (!resp.ok) return { ok: false, error: 'HTTP ' + resp.status };
      const buf = await resp.arrayBuffer();
      if (buf.byteLength > 25 * 1024 * 1024) {
        return { ok: false, error: 'File exceeds 25 MB fallback limit; reload extension to enable chrome.downloads.' };
      }
      const bytes = new Uint8Array(buf);
      return {
        ok: true,
        dataBase64: uint8ToBase64(bytes),
        mimeType: (resp.headers.get('content-type') || 'application/octet-stream').split(';')[0].trim(),
        sizeBytes: bytes.length,
        filename: safeName || 'download'
      };
    }

    return { ok: false, error: 'Unsupported bound URL scheme.' };
  }

  W.fetchImageAsBase64 = fetchImageAsBase64;
  W.downloadFileViaExtension = downloadFileViaExtension;
})(typeof globalThis !== 'undefined' ? globalThis : self);
