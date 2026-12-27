// Regression test: generation-time file URL binding (dom-media.js) & direct background download (bridge-ws-media.js).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const DOM_MEDIA_SRC = fs.readFileSync(path.join(ROOT, 'extension/src/content/bridge/dom-media.js'), 'utf8');
const WS_MEDIA_SRC = fs.readFileSync(path.join(ROOT, 'extension/src/background/bridge-ws-media.js'), 'utf8');

function testCaptureResponseFiles() {
  const ctx = {
    location: { href: 'https://gemini.google.com/app/abc12345' },
    URL,
    Date,
    __GWB_DOM__: {
      normText: (s) => String(s || '').replace(/\s+/g, ' ').trim(),
    },
  };
  ctx.globalThis = ctx;
  ctx.window = ctx;
  vm.runInNewContext(DOM_MEDIA_SRC, ctx);

  function makeEl(attrs, text, opts = {}) {
    return {
      textContent: text || '',
      innerText: text || '',
      parentElement: opts.parent || null,
      hasAttribute: (k) => k in attrs,
      getAttribute: (k) => (k in attrs ? attrs[k] : null),
      closest: (sel) => (opts.closestMatches && opts.closestMatches.some((m) => sel.includes(m)) ? {} : null),
      querySelector: (sel) => (opts.nested && opts.nested[sel]) || opts.nestedAny || null,
    };
  }

  const pdfLink = makeEl(
    { href: 'https://storage.googleapis.com/bucket/Q4_Report.pdf?token=xyz', download: 'Q4_Report.pdf' },
    'Q4_Report.pdf',
    { parent: { innerText: 'Q4_Report.pdf · 4.8 MB' } }
  );
  const zipLink = makeEl(
    { href: 'https://lh3.googleusercontent.com/files/project_bundle.zip' },
    'project_bundle.zip (18.2 MB)'
  );
  const citationLink = makeEl(
    { href: 'https://example.com/guide.pdf' },
    'Citation PDF',
    { closestMatches: ['source-footnote'] }
  );
  const normalWebLink = makeEl(
    { href: 'https://en.wikipedia.org/wiki/Gemini' },
    'Wikipedia'
  );
  const pptCard = makeEl(
    { 'data-download-url': 'https://storage.googleapis.com/slides/Deck_Final.pptx' },
    'Deck_Final.pptx · 12.4 MB'
  );

  const container = {
    querySelectorAll: (sel) => {
      if (sel === 'a[href]') return [pdfLink, zipLink, citationLink, normalWebLink];
      return [pptCard];
    },
  };

  const files = ctx.__GWB_DOM__.captureResponseFiles(container);
  assert.equal(files.length, 3, 'should capture PDF, ZIP, and PPTX cards while skipping citations/web links');
  assert.equal(files[0].filename, 'Q4_Report.pdf');
  assert.equal(files[0].ext, '.pdf');
  assert.equal(files[0].url, 'https://storage.googleapis.com/bucket/Q4_Report.pdf?token=xyz');
  assert.equal(files[0].sizeText, '4.8 MB');
  assert.equal(files[1].filename, 'project_bundle.zip');
  assert.equal(files[1].ext, '.zip');
  assert.equal(files[2].filename, 'Deck_Final.pptx');
  assert.equal(files[2].ext, '.pptx');
  assert.equal(files[2].url, 'https://storage.googleapis.com/slides/Deck_Final.pptx');
}

async function testDirectBackgroundDownloadWithoutTabTouch() {
  const onChangedListeners = [];
  const dlCalls = [];
  let tabTouched = false;

  const chrome = {
    runtime: { lastError: null },
    downloads: {
      download: (opts, cb) => {
        dlCalls.push(opts);
        cb(77);
        setImmediate(() => {
          for (const fn of onChangedListeners) {
            fn({ id: 77, state: { current: 'complete' } });
          }
        });
      },
      search: (q, cb) => {
        if (q.id === 77) {
          cb([{ id: 77, state: 'complete', filename: 'C:\\Users\\test\\Downloads\\Deck_Final.pptx', fileSize: 13002342, mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' }]);
        } else {
          cb([]);
        }
      },
      onChanged: {
        addListener: (fn) => onChangedListeners.push(fn),
        removeListener: (fn) => {
          const i = onChangedListeners.indexOf(fn);
          if (i >= 0) onChangedListeners.splice(i, 1);
        },
      },
    },
  };

  const ctx = {
    chrome,
    console,
    setTimeout,
    clearTimeout,
    Promise,
    Uint8Array,
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    __GWB_WS__: {
      findGeminiTab: async () => { tabTouched = true; return null; },
    },
  };
  ctx.globalThis = ctx;
  ctx.self = ctx;
  vm.runInNewContext(WS_MEDIA_SRC, ctx);

  const res = await ctx.__GWB_WS__.downloadFileViaExtension({
    url: 'https://storage.googleapis.com/slides/Deck_Final.pptx',
    filename: 'Deck_Final.pptx',
    sourceType: 'url',
  });
  assert.equal(res.ok, true);
  assert.equal(res.localPath, 'C:\\Users\\test\\Downloads\\Deck_Final.pptx');
  assert.equal(res.sizeBytes, 13002342);
  assert.equal(dlCalls.length, 1);
  assert.equal(dlCalls[0].url, 'https://storage.googleapis.com/slides/Deck_Final.pptx');
  assert.equal(dlCalls[0].filename, 'Deck_Final.pptx');
  assert.equal(tabTouched, false, 'direct URL download must never touch or activate Gemini tab');
}

(async () => {
  testCaptureResponseFiles();
  await testDirectBackgroundDownloadWithoutTabTouch();
  console.log('test_dom_media.cjs OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
