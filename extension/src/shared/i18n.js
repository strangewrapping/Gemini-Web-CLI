/*
 * Gemini Web Bridge / Always Allow — Modular i18n runtime
 * -------------------------------------------------------------
 * Classic script (non-ES module) attached to globalThis.GWBI18n.
 * Dictionaries are loaded from i18n-en.js and i18n-zh.js.
 */
(function (root) {
  'use strict';

  const STORAGE_KEY = 'gwb_ext_lang';
  const DEFAULT_LANG = 'zh';

  const preloaded = root.__GWB_I18N_LOCALES__ || {};
  const LOCALES = {
    en: preloaded.en || (typeof require === 'function' ? require('./i18n-en.js') : {}),
    zh: preloaded.zh || (typeof require === 'function' ? require('./i18n-zh.js') : {})
  };

  let currentLang = DEFAULT_LANG;

  function registerLocale(lang, dict) {
    if (!lang || !dict || typeof dict !== 'object') return;
    const code = String(lang).trim();
    if (!code) return;
    if (!LOCALES[code]) {
      LOCALES[code] = {};
    }
    Object.assign(LOCALES[code], dict);
  }

  function getAvailableLanguages() {
    return Object.keys(LOCALES);
  }

  function getLanguage() {
    return currentLang;
  }

  function setLanguage(lang) {
    currentLang = (lang && LOCALES[lang]) ? lang : DEFAULT_LANG;
    return currentLang;
  }

  async function loadLanguage() {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        const res = await chrome.storage.local.get(STORAGE_KEY);
        const stored = res && res[STORAGE_KEY];
        if (stored && LOCALES[stored]) {
          currentLang = stored;
          return currentLang;
        }
      }
    } catch (e) { /* fall back to localStorage */ }

    try {
      if (typeof localStorage !== 'undefined') {
        const stored = localStorage.getItem(STORAGE_KEY);
        if (stored && LOCALES[stored]) {
          currentLang = stored;
          return currentLang;
        }
      }
    } catch (e) { /* ignore */ }

    currentLang = DEFAULT_LANG;
    return currentLang;
  }

  async function saveLanguage(lang) {
    const resolved = setLanguage(lang);
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(STORAGE_KEY, resolved);
      }
    } catch (e) { /* ignore */ }

    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        const payload = {};
        payload[STORAGE_KEY] = resolved;
        await chrome.storage.local.set(payload);
      }
    } catch (e) { /* ignore */ }

    return resolved;
  }

  function t(key, vars) {
    const active = LOCALES[currentLang];
    const fallback = LOCALES[DEFAULT_LANG];
    let raw;
    if (active && Object.prototype.hasOwnProperty.call(active, key)) {
      raw = active[key];
    } else if (fallback && Object.prototype.hasOwnProperty.call(fallback, key)) {
      raw = fallback[key];
    } else {
      return key;
    }

    if (typeof raw === 'function') {
      return String(raw(vars || {}));
    }
    if (raw == null) return key;

    let str = String(raw);
    if (vars && typeof vars === 'object') {
      str = str.replace(/\{(\w+)\}/g, function (match, name) {
        if (Object.prototype.hasOwnProperty.call(vars, name) && vars[name] != null) {
          return String(vars[name]);
        }
        return match;
      });
    }
    return str;
  }

  function applyI18n(rootEl) {
    const scope = rootEl || (typeof document !== 'undefined' ? document : null);
    if (!scope) return;

    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.lang = currentLang === 'zh' ? 'zh-CN' : currentLang;
    }

    if (typeof scope.querySelectorAll !== 'function') return;

    scope.querySelectorAll('[data-i18n]').forEach(function (el) {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = t(k);
    });
    scope.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', t(k));
    });
    scope.querySelectorAll('[data-i18n-title]').forEach(function (el) {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', t(k));
    });
  }

  const api = {
    STORAGE_KEY: STORAGE_KEY,
    DEFAULT_LANG: DEFAULT_LANG,
    LOCALES: LOCALES,
    registerLocale: registerLocale,
    getAvailableLanguages: getAvailableLanguages,
    getLanguage: getLanguage,
    setLanguage: setLanguage,
    loadLanguage: loadLanguage,
    saveLanguage: saveLanguage,
    t: t,
    applyI18n: applyI18n
  };

  root.GWBI18n = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : self);
