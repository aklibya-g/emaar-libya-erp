(function (global) {
  'use strict';

  var STORAGE_KEY = 'emaar-arabic-mode';

  var BASE = {
    'Backquote': 'ذ',
    'KeyQ': 'ض', 'KeyW': 'ص', 'KeyE': 'ث', 'KeyR': 'ق', 'KeyT': 'ف',
    'KeyY': 'غ', 'KeyU': 'ع', 'KeyI': 'ه', 'KeyO': 'خ', 'KeyP': 'ح',
    'BracketLeft': 'ج', 'BracketRight': 'د',
    'KeyA': 'ش', 'KeyS': 'س', 'KeyD': 'ي', 'KeyF': 'ب',
    'KeyG': 'ل', 'KeyH': 'ا', 'KeyJ': 'ت', 'KeyK': 'ن', 'KeyL': 'م',
    'Semicolon': 'ك', 'Quote': 'ط',
    'KeyZ': 'ئ', 'KeyX': 'ء', 'KeyC': 'ؤ', 'KeyV': 'ر',
    'KeyB': 'لا', 'KeyN': 'ى', 'KeyM': 'ة',
    'Comma': 'و', 'Period': 'ز', 'Slash': 'ظ'
  };

  var SHIFT = {
    'Backquote': 'ّ',
    'KeyQ': 'َ', 'KeyW': 'ً', 'KeyE': 'ُ', 'KeyR': 'ٌ', 'KeyT': 'لإ',
    'KeyY': 'إ', 'KeyU': '\u2018', 'KeyI': '÷', 'KeyO': '×', 'KeyP': '؛',
    'BracketLeft': '<', 'BracketRight': '>',
    'KeyA': 'ِ', 'KeyS': 'ٍ', 'KeyD': ']', 'KeyF': '[',
    'KeyG': 'لأ', 'KeyH': 'أ', 'KeyJ': 'ـ', 'KeyK': '،', 'KeyL': '/',
    'Semicolon': ':', 'Quote': '"',
    'KeyZ': '~', 'KeyX': 'ْ', 'KeyC': '}', 'KeyV': '{',
    'KeyB': 'لآ', 'KeyN': 'آ', 'KeyM': '\u2019',
    'Comma': ',', 'Period': '.', 'Slash': '؟'
  };

  var EXCLUDED_TYPES = [
    'password', 'email', 'number', 'url', 'date', 'time',
    'datetime-local', 'month', 'week', 'color', 'file',
    'hidden', 'range', 'tel'
  ];

  var EXCLUDED_NAME_RE = /password|passwd|pwd|otp|secret|one-time|username|email/i;

  var modeOn = true;
  var inited = false;
  var lastEditable = null;
  var chipEl = null;

  function mapKey(code, shift) {
    if (!code) return undefined;
    var table = shift ? SHIFT : BASE;
    return table[code];
  }

  function convertText(str) {
    if (typeof str !== 'string' || !str) return str;
    var out = '';
    for (var i = 0; i < str.length; i++) {
      var c = str.charAt(i);
      var mapped = undefined;
      if (c >= 'A' && c <= 'Z') {
        mapped = BASE['Key' + c];
      } else if (c >= 'a' && c <= 'z') {
        mapped = BASE['Key' + c.toUpperCase()];
      }
      out += mapped !== undefined ? mapped : c;
    }
    return out;
  }

  function isExcluded(el) {
    if (!el || !el.getAttribute) return false;
    if (el.hasAttribute && el.hasAttribute('data-latin')) return true;
    var hint = (el.getAttribute('name') || '') + ' ' +
      (el.id || '') + ' ' +
      (el.getAttribute('autocomplete') || '');
    return EXCLUDED_NAME_RE.test(hint);
  }

  function isEditable(el) {
    if (!el || !el.tagName) return false;
    var tag = el.tagName.toLowerCase();
    if (tag === 'textarea') return !isExcluded(el);
    if (tag === 'input') {
      var type = (el.type || 'text').toLowerCase();
      if (EXCLUDED_TYPES.indexOf(type) !== -1) return false;
      return !isExcluded(el);
    }
    if (el.isContentEditable) return !isExcluded(el);
    return false;
  }

  function dispatchInput(el) {
    var ev;
    try {
      ev = new InputEvent('input', { bubbles: true, inputType: 'insertText' });
    } catch (e) {
      ev = new Event('input', { bubbles: true });
    }
    el.dispatchEvent(ev);
  }

  function insertAtCursor(el, ch) {
    if (!el) return false;
    var tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      var start, end;
      try {
        start = el.selectionStart;
        end = el.selectionEnd;
      } catch (e) {
        return false;
      }
      if (typeof start !== 'number' || typeof end !== 'number') return false;
      var v = el.value || '';
      if (typeof el.maxLength === 'number' && el.maxLength > -1) {
        if (v.length - (end - start) + ch.length > el.maxLength) return false;
      }
      el.value = v.slice(0, start) + ch + v.slice(end);
      var pos = start + ch.length;
      try { el.setSelectionRange(pos, pos); } catch (e) {}
      dispatchInput(el);
      return true;
    }
    if (el.isContentEditable) {
      var ok = false;
      try { ok = document.execCommand('insertText', false, ch); } catch (e) { ok = false; }
      if (!ok) {
        var sel = window.getSelection ? window.getSelection() : null;
        if (sel && sel.rangeCount) {
          var range = sel.getRangeAt(0);
          range.deleteContents();
          var node = document.createTextNode(ch);
          range.insertNode(node);
          range.setStartAfter(node);
          range.collapse(true);
          sel.removeAllRanges();
          sel.addRange(range);
        } else {
          return false;
        }
        dispatchInput(el);
      }
      return true;
    }
    return false;
  }

  function shouldIntercept(e) {
    if (!modeOn) return false;
    if (!e || e.ctrlKey || e.metaKey || e.altKey) return false;
    if (e.defaultPrevented) return false;
    if (e.isComposing || e.keyCode === 229) return false;
    if (!e.code) return false;
    var ch = mapKey(e.code, e.shiftKey);
    if (ch === undefined || ch === null) return false;
    if (ch === e.key) return false;
    if (!isEditable(e.target)) return false;
    return true;
  }

  function onKeydown(e) {
    if (!shouldIntercept(e)) return;
    var ch = mapKey(e.code, e.shiftKey);
    if (insertAtCursor(e.target, ch)) {
      e.preventDefault();
      updateChip();
    }
  }

  function getText(el) {
    if (!el) return '';
    var tag = el.tagName ? el.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea') return el.value || '';
    if (el.isContentEditable) return el.textContent || '';
    return '';
  }

  function hasLatin(el) {
    return /[A-Za-z]{2,}/.test(getText(el));
  }

  function convertEditable(el) {
    if (!el) return false;
    var tag = el.tagName ? el.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea') {
      var v = el.value || '';
      if (!v) return false;
      var s, e2;
      try {
        s = el.selectionStart;
        e2 = el.selectionEnd;
      } catch (err) {
        s = e2 = null;
      }
      var converted;
      if (typeof s === 'number' && typeof e2 === 'number' && s !== e2) {
        var selTxt = v.slice(s, e2);
        converted = convertText(selTxt);
        if (converted === selTxt) return false;
        el.value = v.slice(0, s) + converted + v.slice(e2);
        try { el.setSelectionRange(s, s + converted.length); } catch (err) {}
      } else {
        converted = convertText(v);
        if (converted === v) return false;
        el.value = converted;
        try { el.setSelectionRange(converted.length, converted.length); } catch (err) {}
      }
      dispatchInput(el);
      return true;
    }
    if (el.isContentEditable) {
      var sel = window.getSelection ? window.getSelection() : null;
      if (sel && sel.rangeCount && !sel.isCollapsed) {
        var range = sel.getRangeAt(0);
        var txt = range.toString();
        var conv = convertText(txt);
        if (conv === txt) return false;
        range.deleteContents();
        range.insertNode(document.createTextNode(conv));
        dispatchInput(el);
        return true;
      }
      var whole = el.textContent || '';
      var convWhole = convertText(whole);
      if (convWhole === whole) return false;
      el.textContent = convWhole;
      dispatchInput(el);
      return true;
    }
    return false;
  }

  function toast(msg) {
    var t = document.createElement('div');
    t.textContent = msg;
    t.style.cssText = 'position:fixed;left:50%;bottom:30px;transform:translateX(-50%);' +
      'background:#0f172a;color:#fff;padding:9px 20px;border-radius:10px;' +
      'font-size:13.5px;font-weight:600;z-index:100000;direction:rtl;' +
      'box-shadow:0 8px 24px rgba(0,0,0,.3);opacity:0;transition:opacity .25s ease;' +
      'pointer-events:none;max-width:90vw;text-align:center;';
    document.body.appendChild(t);
    requestAnimationFrame(function () { t.style.opacity = '1'; });
    setTimeout(function () {
      t.style.opacity = '0';
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 300);
    }, 2600);
  }

  function getMode() { return modeOn; }

  function setMode(on) {
    modeOn = !!on;
    try { localStorage.setItem(STORAGE_KEY, modeOn ? 'on' : 'off'); } catch (e) {}
    updateToggleUI();
    updateChip();
  }

  function updateToggleUI() {
    if (typeof document === 'undefined') return;
    var btn = document.getElementById('arabicModeToggle');
    var label = document.getElementById('arabicModeLabel');
    if (!btn || !label) return;
    if (modeOn) {
      label.textContent = 'ع';
      label.style.color = '#059669';
      label.style.fontSize = '15px';
      label.style.fontWeight = '700';
      btn.title = 'وضع الكتابة العربية: مفعل — اضغط للإيقاف';
      btn.style.background = 'rgba(5,150,105,.12)';
      btn.style.borderRadius = '8px';
    } else {
      label.textContent = 'EN';
      label.style.color = '#94a3b8';
      label.style.fontSize = '11.5px';
      label.style.fontWeight = '700';
      btn.title = 'وضع الكتابة العربية: مُوقف — اضغط للتشغيل';
      btn.style.background = 'transparent';
      btn.style.borderRadius = '8px';
    }
  }

  function ensureChip() {
    if (chipEl || !document.body) return;
    chipEl = document.createElement('button');
    chipEl.type = 'button';
    chipEl.id = 'arabicConvertChip';
    chipEl.innerHTML = '<span style="font-size:13px;">\u21C4</span> تحويل إلى عربي';
    chipEl.style.cssText = 'position:fixed;display:none;z-index:9999;direction:rtl;' +
      'background:linear-gradient(135deg,#0f766e,#14b8a6);color:#fff;border:none;' +
      'padding:6px 14px;border-radius:20px;font-size:12.5px;font-weight:600;' +
      'cursor:pointer;box-shadow:0 6px 18px rgba(15,118,110,.35);font-family:inherit;' +
      'white-space:nowrap;';
    chipEl.addEventListener('pointerdown', function (e) { e.preventDefault(); });
    chipEl.addEventListener('click', function (e) {
      e.preventDefault();
      if (lastEditable && convertEditable(lastEditable)) {
        toast('تم التحويل إلى العربية');
      }
      updateChip();
    });
    document.body.appendChild(chipEl);
  }

  function updateChip() {
    if (typeof document === 'undefined' || !chipEl) return;
    var show = modeOn &&
      lastEditable &&
      document.activeElement === lastEditable &&
      isEditable(lastEditable) &&
      hasLatin(lastEditable);
    if (!show) {
      chipEl.style.display = 'none';
      return;
    }
    var rect = lastEditable.getBoundingClientRect();
    chipEl.style.display = 'block';
    var cw = chipEl.offsetWidth;
    var chh = chipEl.offsetHeight;
    var top = rect.top - chh - 8;
    if (top < 8) top = rect.bottom + 8;
    var left;
    if (getComputedStyle(document.body).direction === 'rtl') {
      left = rect.right - cw;
    } else {
      left = rect.left;
    }
    if (left < 8) left = 8;
    if (left + cw > window.innerWidth - 8) left = window.innerWidth - cw - 8;
    chipEl.style.top = Math.round(top) + 'px';
    chipEl.style.left = Math.round(left) + 'px';
  }

  function doTopbarConvert() {
    if (!lastEditable || !isEditable(lastEditable)) {
      toast('انقر داخل حقل النص أولاً');
      return;
    }
    if (convertEditable(lastEditable)) {
      toast('تم التحويل إلى العربية');
    } else {
      toast('لا يوجد نص إنجليزي للتحويل');
    }
    updateChip();
  }

  function init() {
    if (inited) return;
    if (typeof document === 'undefined') return;
    inited = true;

    try {
      modeOn = localStorage.getItem(STORAGE_KEY) !== 'off';
    } catch (e) {
      modeOn = true;
    }

    ensureChip();
    updateToggleUI();

    var toggle = document.getElementById('arabicModeToggle');
    if (toggle) {
      toggle.addEventListener('click', function () {
        setMode(!modeOn);
        toast(modeOn ? 'تم تفعيل الكتابة العربية' : 'تم إيقاف الكتابة العربية');
      });
    }

    var convertBtn = document.getElementById('arabicConvertBtn');
    if (convertBtn) {
      convertBtn.addEventListener('click', doTopbarConvert);
    }

    document.addEventListener('keydown', onKeydown, true);

    document.addEventListener('focusin', function (e) {
      if (isEditable(e.target)) lastEditable = e.target;
      updateChip();
    }, true);

    document.addEventListener('focusout', function () {
      setTimeout(updateChip, 0);
    }, true);

    document.addEventListener('input', updateChip, true);

    window.addEventListener('scroll', updateChip, true);
    window.addEventListener('resize', updateChip);
  }

  var api = {
    BASE: BASE,
    SHIFT: SHIFT,
    STORAGE_KEY: STORAGE_KEY,
    mapKey: mapKey,
    convertText: convertText,
    isExcluded: isExcluded,
    isEditable: isEditable,
    shouldIntercept: shouldIntercept,
    insertAtCursor: insertAtCursor,
    convertEditable: convertEditable,
    hasLatin: hasLatin,
    getMode: getMode,
    setMode: setMode,
    init: init
  };

  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  global.ArabicInput = api;

  if (typeof document !== 'undefined' && typeof window !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', init);
    } else {
      init();
    }
  }
})(typeof self !== 'undefined' ? self : this);
