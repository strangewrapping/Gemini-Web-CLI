(function () {
  'use strict';

  function formatFileSize(bytes) {
    const n = Number(bytes) || 0;
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    if (n >= 1024) return Math.max(1, Math.round(n / 1024)) + ' KB';
    return n + ' B';
  }

  function fileExtBadge(filename, mime) {
    const m = String(mime || '').toLowerCase();
    const ext = (String(filename || '').split('.').pop() || '').toUpperCase();
    if (m === 'application/pdf' || ext === 'PDF') return { text: 'PDF', cls: 'badge-pdf' };
    if (['DOC', 'DOCX', 'RTF'].includes(ext)) return { text: 'DOC', cls: 'badge-doc' };
    if (['XLS', 'XLSX', 'CSV'].includes(ext)) return { text: ext === 'CSV' ? 'CSV' : 'XLS', cls: 'badge-xls' };
    if (['PPT', 'PPTX'].includes(ext)) return { text: 'PPT', cls: 'badge-ppt' };
    if (m.startsWith('video/') || ['MP4', 'WEBM'].includes(ext)) return { text: 'VID', cls: 'badge-vid' };
    return { text: (ext || 'FILE').slice(0, 4), cls: 'badge-txt' };
  }

  window.GWB_createMediaPanel = function (ctx) {
    const { $, api, tr, showToast, formatLocalTime } = ctx;

    async function loadMedia() {
      try {
        const data = await api('/api/media');
        renderMedia(data.items || []);
      } catch (e) { /* ignore */ }
    }

    function renderMedia(items) {
      $('mediaCount').textContent = items.length;
      const list = $('mediaGrid');
      if (!items.length) {
        list.innerHTML = `<div class="empty-state">${tr('mediaEmpty')}</div>`;
        return;
      }
      list.innerHTML = '';
      items.slice(0, 24).forEach((item) => {
        const row = document.createElement('div');
        row.className = 'staged-row';
        const mime = String(item.mime_type || '').toLowerCase();
        const isImage = mime.startsWith('image/') || item.kind === 'image';
        const isVideo = mime.startsWith('video/') || item.kind === 'video';

        if (isImage) {
          const thumb = document.createElement('img');
          thumb.className = 'staged-thumb';
          thumb.src = item.http_url;
          thumb.alt = item.alt || item.filename;
          thumb.title = item.path;
          thumb.onclick = () => api('/api/media/open', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: item.filename }),
          }).catch(() => window.open(item.http_url, '_blank'));
          row.appendChild(thumb);
        } else {
          const bInfo = fileExtBadge(item.alt || item.filename, mime);
          const badge = document.createElement('div');
          badge.className = 'staged-badge ' + bInfo.cls;
          badge.textContent = bInfo.text;
          badge.title = item.path;
          badge.onclick = () => api('/api/media/open', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: item.filename }),
          }).catch(() => {});
          row.appendChild(badge);
        }

        const info = document.createElement('div');
        info.className = 'staged-info';
        const nameEl = document.createElement('div');
        nameEl.className = 'staged-name';
        nameEl.textContent = item.alt || item.filename;
        nameEl.title = item.path;
        const metaEl = document.createElement('div');
        metaEl.className = 'staged-meta';
        metaEl.textContent = `${formatFileSize(item.size_bytes)} · ${formatLocalTime(item.created_at)}`;
        info.append(nameEl, metaEl);
        row.appendChild(info);

        const acts = document.createElement('div');
        acts.className = 'staged-actions';

        const tagPrefix = isImage ? '@img' : (isVideo ? '@video' : '@attach');
        const btnRef = document.createElement('button');
        btnRef.className = 'btn btn-ghost staged-btn';
        btnRef.textContent = '@';
        btnRef.title = tagPrefix;
        btnRef.onclick = () => {
          const d = item.path.includes(' ') ? `${tagPrefix}:"${item.path}"` : `${tagPrefix}:${item.path}`;
          navigator.clipboard.writeText(d).then(() => showToast(tr('copied') + d));
        };

        const btnInj = document.createElement('button');
        btnInj.className = 'btn btn-ghost staged-btn';
        btnInj.textContent = tr('btnInjectItem');
        btnInj.onclick = async () => {
          btnInj.disabled = true;
          try {
            const r = await api('/api/media/inject', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ filename: item.filename }),
            });
            showToast(r.ok ? tr('injectedOk') : (r.error || 'Inject failed'), !r.ok);
          } catch (err) {
            showToast(err.message, true);
          } finally {
            btnInj.disabled = false;
          }
        };

        const btnDel = document.createElement('button');
        btnDel.className = 'btn btn-ghost staged-btn staged-del';
        btnDel.textContent = '×';
        btnDel.title = 'Remove';
        btnDel.onclick = async () => {
          try {
            await api('/api/media/' + encodeURIComponent(item.filename), { method: 'DELETE' });
            showToast(tr('toastDeletedStaged'));
            loadMedia();
          } catch (err) {
            showToast(err.message, true);
          }
        };

        acts.append(btnRef, btnInj, btnDel);
        row.appendChild(acts);
        list.appendChild(row);
      });
    }

    async function uploadFile(file) {
      if (!file) return;
      const fb = $('uploadFeedback');
      fb.textContent = tr('uploading') + (file.name || 'image') + '...';
      fb.classList.remove('hidden');

      const fd = new FormData();
      fd.append('file', file, file.name || 'pasted.png');
      fd.append('inject', $('chkInjectComposer').checked ? 'true' : 'false');

      try {
        const res = await api('/api/media/upload', { method: 'POST', body: fd });
        const dir = res.img_directive || '';
        fb.innerHTML = `${tr('savedFile')} <code>${res.item.filename}</code>` +
          (res.injected ? ` · <strong>${tr('injectedOk')}</strong>` : (res.inject_error ? ` · (${res.inject_error})` : '')) +
          (dir ? `<br/><code>${dir}</code>` : '');
        if (dir && navigator.clipboard) {
          navigator.clipboard.writeText(dir).catch(() => {});
        }
        showToast(res.injected ? tr('toastInjected') : tr('toastSavedCopy'));
        loadMedia();
      } catch (err) {
        fb.textContent = err.message;
        showToast(err.message, true);
      }
    }

    const btnOpenMediaDir = $('btnOpenMediaDir');
    if (btnOpenMediaDir) {
      btnOpenMediaDir.onclick = async () => {
        try {
          const res = await api('/api/media/open-folder', { method: 'POST' });
          if (res.ok) showToast(tr('toastOpenedMediaDir'));
          else showToast(res.error || 'Failed to open folder', true);
        } catch (err) {
          showToast(err.message, true);
        }
      };
    }

    const btnClearStaging = $('btnClearStaging');
    if (btnClearStaging) {
      btnClearStaging.onclick = async () => {
        try {
          await api('/api/media/clear', { method: 'POST' });
          showToast(tr('toastClearedStaging'));
          loadMedia();
        } catch (err) {
          showToast(err.message, true);
        }
      };
    }

    const dz = $('dropZone');
    dz.onclick = () => $('fileInput').click();
    dz.onkeydown = (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        $('fileInput').click();
      }
    };
    $('fileInput').onchange = (e) => {
      if (e.target.files && e.target.files[0]) uploadFile(e.target.files[0]);
      e.target.value = '';
    };
    dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', (e) => {
      e.preventDefault();
      dz.classList.remove('dragover');
      if (e.dataTransfer.files && e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]);
    });
    window.addEventListener('paste', (e) => {
      const items = (e.clipboardData && e.clipboardData.items) || [];
      for (const it of items) {
        if (it.type && it.type.startsWith('image/')) {
          const f = it.getAsFile();
          if (f) {
            e.preventDefault();
            uploadFile(f);
            break;
          }
        }
      }
    });

    return { loadMedia };
  };
})();
