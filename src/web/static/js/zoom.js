/* zoom.js — v2.82: تكبير ثابت للصفحة يصمد بعد النقر والتنقل وملء الشاشة
   يعترض Ctrl+= / Ctrl+- / Ctrl+0 و Ctrl+عجلة الفأرة، ويُحفظ في localStorage
   ويُعاد تطبيقه قبل أول رسم (head) وبعد كل تنقل — فلا يستطيع أي نقر أن يُعيد ضبطه.
   إن لم يدعم المتصفح CSS zoom تُترك اختصارات المتصفح الأصلية كما هي. */
(function () {
  'use strict';

  var KEY = 'emaar-zoom';
  var STEPS = [0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];
  var MIN = STEPS[0];
  var MAX = STEPS[STEPS.length - 1];
  var handlers = {};
  var zoom = 1;

  function supportsCssZoom() {
    try {
      var el = document.documentElement;
      var prev = el.style.zoom;
      el.style.zoom = '1.5';
      var ok = el.style.zoom === '1.5';
      el.style.zoom = prev;
      return ok;
    } catch (e) { return false; }
  }

  function readSaved() {
    try {
      var v = parseFloat(localStorage.getItem(KEY));
      if (v && isFinite(v) && v >= MIN && v <= MAX) return v;
    } catch (e) {}
    return 1;
  }

  function nearestIndex(z) {
    var idx = 0;
    for (var i = 0; i < STEPS.length; i++) {
      if (STEPS[i] >= z - 0.001) return i;
      idx = i;
    }
    return idx;
  }

  function updateUi() {
    try {
      var lbl = document.getElementById('zoomResetBtn');
      if (lbl) lbl.textContent = Math.round(zoom * 100) + '%';
      var out = document.getElementById('zoomOutBtn');
      var inn = document.getElementById('zoomInBtn');
      if (out) out.disabled = zoom <= MIN + 0.001;
      if (inn) inn.disabled = zoom >= MAX - 0.001;
      var rail = document.getElementById('zoomRail');
      if (rail) rail.setAttribute('data-zoom', Math.round(zoom * 100));
    } catch (e) {}
  }

  function apply(z, persist) {
    z = Math.min(MAX, Math.max(MIN, Math.round(z * 100) / 100));
    zoom = z;
    try { document.documentElement.style.zoom = String(z); } catch (e) {}
    if (persist !== false) {
      try { localStorage.setItem(KEY, String(z)); } catch (e) {}
    }
    updateUi();
  }

  function step(dir) {
    var idx = nearestIndex(zoom) + dir;
    if (idx < 0) idx = 0;
    if (idx > STEPS.length - 1) idx = STEPS.length - 1;
    apply(STEPS[idx]);
  }

  function onKeyDown(e) {
    if (!e) return;
    if (!e.ctrlKey && !e.metaKey) return;
    if (e.altKey) return;
    var k = e.key;
    var c = e.code || '';
    var dir = 0;
    var reset = false;
    if (k === '+' || k === '=' || c === 'Equal' || c === 'NumpadAdd') dir = 1;
    else if (k === '-' || k === '_' || c === 'Minus' || c === 'NumpadSubtract') dir = -1;
    else if (k === '0' || c === 'Digit0' || c === 'Numpad0') reset = true;
    else return;
    try { e.preventDefault(); } catch (err) {}
    if (reset) apply(1);
    else step(dir);
  }

  function onWheel(e) {
    if (!e) return;
    if (!e.ctrlKey && !e.metaKey) return;
    try { e.preventDefault(); } catch (err) {}
    step(e.deltaY < 0 ? 1 : -1);
  }

  function onStorage(e) {
    if (!e || e.key !== KEY) return;
    apply(readSaved(), false);
  }

  function onPageShow() {
    apply(zoom, false);
    updateUi();
  }

  if (!supportsCssZoom()) return; // متصفح قديم — نترك التكبير الأصلي للمتصفح

  zoom = readSaved();
  try { document.documentElement.style.zoom = String(zoom); } catch (e) {}

  handlers.keydown = onKeyDown;
  handlers.wheel = onWheel;
  handlers.storage = onStorage;
  handlers.pageshow = onPageShow;

  document.addEventListener('keydown', onKeyDown, false);
  document.addEventListener('wheel', onWheel, { passive: false });
  window.addEventListener('storage', onStorage, false);
  window.addEventListener('pageshow', onPageShow, false);

  function bind(id, fn) {
    try {
      var el = document.getElementById(id);
      if (el) el.addEventListener('click', function (ev) { ev.preventDefault(); fn(); });
    } catch (e) {}
  }
  bind('zoomInBtn', function () { step(1); });
  bind('zoomOutBtn', function () { step(-1); });
  bind('zoomResetBtn', function () { apply(1); });

  updateUi();
  window.__emaarZoom = { get: function () { return zoom; }, set: apply, step: step, _handlers: handlers };
})();
