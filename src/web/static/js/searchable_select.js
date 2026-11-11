/* searchable_select.js — v2.202
 * النقر على قائمة <select data-searchable> يفتح مربع بحث بالاسم/الرقم
 * بدل القائمة الأصلية، مع ترشيح فوري وتنقل بالأسهم.
 * النموذج الأصلي <select> يبقى كما هو: قيمة النموذج، تحقق required،
 * وحدث change (والمستمعون existing) تعمل دون أي تغيير.
 */
(function () {
  'use strict';

  var CSS = [
    '.ss-panel{position:fixed;z-index:1085;direction:rtl;text-align:right;background:var(--bg-card,#fff);',
    'border:1px solid var(--border-color,#e2e8f0);border-radius:12px;box-shadow:0 16px 44px rgba(15,23,42,.18);',
    'overflow:hidden;display:none;min-width:260px}',
    '.ss-panel.ss-open{display:block;animation:ssIn .13s ease-out}',
    '@keyframes ssIn{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}}',
    '.ss-search{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid var(--border-color,#eef2f7);',
    'background:var(--bg-input,#f8fafc)}',
    '.ss-search i{color:#94a3b8;font-size:14px}',
    '.ss-input{flex:1;border:0;background:transparent;outline:none;font-size:13.5px;font-weight:700;',
    'color:var(--text-primary,#0f172a);font-family:inherit}',
    '.ss-count{font-size:10.5px;font-weight:800;color:#94a3b8;background:#f1f5f9;border-radius:20px;padding:2px 8px;white-space:nowrap}',
    '.ss-list{max-height:264px;overflow-y:auto;padding:6px}',
    '.ss-item{padding:8px 10px;border-radius:8px;font-size:13px;font-weight:600;',
    'color:var(--text-primary,#0f172a);cursor:pointer;line-height:1.55;white-space:normal}',
    '.ss-item:hover,.ss-item.ss-active{background:rgba(99,102,241,.12);color:#4f46e5}',
    '.ss-item.ss-selected{background:rgba(16,185,129,.10);color:#047857}',
    '.ss-item.ss-disabled{opacity:.45;pointer-events:none}',
    '.ss-empty{padding:18px 10px;text-align:center;font-size:12.5px;color:#94a3b8;font-weight:700}',
    '.ss-hint{display:flex;gap:12px;justify-content:center;align-items:center;padding:6px;',
    'border-top:1px solid var(--border-color,#eef2f7);background:var(--bg-input,#f8fafc);font-size:10.5px;',
    'color:#94a3b8;font-weight:700}',
    '.ss-hint kbd{background:#fff;border:1px solid #e2e8f0;border-radius:5px;padding:0 5px;font-family:inherit;',
    'font-size:10px;box-shadow:0 1px 0 #e2e8f0}'
  ].join('');

  var panel = null, listEl = null, inputEl = null, countEl = null;
  var activeSelect = null, rows = [], activeIdx = -1, placeTimer = null;

  function ensureStyle() {
    if (document.getElementById('ss-style')) return;
    var st = document.createElement('style');
    st.id = 'ss-style';
    st.textContent = CSS;
    document.head.appendChild(st);
  }

  function ensurePanel() {
    if (panel) return panel;
    ensureStyle();
    panel = document.createElement('div');
    panel.className = 'ss-panel';
    panel.setAttribute('role', 'listbox');
    panel.innerHTML =
      '<div class="ss-search"><i class="bi bi-search"></i>' +
      '<input type="text" class="ss-input" placeholder="اكتب للبحث بالاسم أو الرقم..." ' +
      'autocomplete="off" aria-label="بحث"><span class="ss-count"></span></div>' +
      '<div class="ss-list"></div>' +
      '<div class="ss-hint"><span><kbd>↑</kbd><kbd>↓</kbd> تنقل</span>' +
      '<span><kbd>Enter</kbd> اختيار</span><span><kbd>Esc</kbd> إغلاق</span></div>';
    document.body.appendChild(panel);
    listEl = panel.querySelector('.ss-list');
    inputEl = panel.querySelector('.ss-input');
    countEl = panel.querySelector('.ss-count');

    inputEl.addEventListener('input', function () { render(inputEl.value); });
    inputEl.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        move(e.key === 'ArrowDown' ? 1 : -1);
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (activeIdx >= 0 && rows[activeIdx]) pick(rows[activeIdx]);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    });
    listEl.addEventListener('mousedown', function (e) {
      var it = e.target.closest ? e.target.closest('.ss-item') : null;
      if (!it) return;
      e.preventDefault();
      var i = parseInt(it.getAttribute('data-i'), 10);
      if (rows[i]) pick(rows[i]);
    });
    return panel;
  }

  /* توحيد النص للبحث: تشكيل + همزة + تاء مربوطة + ياء */
  function norm(s) {
    return String(s || '')
      .toLowerCase()
      .replace(/[\u064B-\u0652\u0670\u0640]/g, '')
      .replace(/[أإآٱ]/g, 'ا')
      .replace(/ى/g, 'ي')
      .replace(/ة/g, 'ه')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function collect() {
    var out = [];
    if (!activeSelect) return out;
    for (var i = 0; i < activeSelect.options.length; i++) {
      var o = activeSelect.options[i];
      out.push({
        value: o.value,
        text: (o.textContent || '').replace(/\s+/g, ' ').trim(),
        disabled: o.disabled,
        selected: o.value === activeSelect.value
      });
    }
    return out;
  }

  function render(q) {
    var query = norm(q);
    listEl.innerHTML = '';
    rows = [];
    activeIdx = -1;
    var all = collect();
    var shown = 0;
    for (var i = 0; i < all.length; i++) {
      var o = all[i];
      if (query && norm(o.text).indexOf(query) === -1) continue;
      var div = document.createElement('div');
      div.className = 'ss-item' +
        (o.disabled ? ' ss-disabled' : '') +
        (o.selected && o.value ? ' ss-selected' : '');
      div.setAttribute('data-i', String(rows.length));
      div.textContent = o.text;
      listEl.appendChild(div);
      rows.push(o);
      shown++;
    }
    if (!shown) {
      var em = document.createElement('div');
      em.className = 'ss-empty';
      em.innerHTML = '<i class="bi bi-search me-1"></i>لا توجد نتائج مطابقة';
      listEl.appendChild(em);
    }
    countEl.textContent = shown + ' نتيجة';
    var selIdx = -1;
    for (var j = 0; j < rows.length; j++) { if (rows[j].selected) { selIdx = j; break; } }
    setActive(selIdx >= 0 ? selIdx : 0, false);
  }

  function setActive(i, scroll) {
    var old = listEl.querySelector('.ss-item.ss-active');
    if (old) old.classList.remove('ss-active');
    if (i < 0) i = 0;
    if (i >= rows.length) i = rows.length - 1;
    activeIdx = i;
    var el = listEl.querySelector('.ss-item[data-i="' + i + '"]');
    if (el) {
      el.classList.add('ss-active');
      if (scroll !== false) el.scrollIntoView({ block: 'nearest' });
    }
  }

  function move(step) {
    if (!rows.length) return;
    var i = activeIdx + step;
    if (i < 0) i = rows.length - 1;
    if (i >= rows.length) i = 0;
    setActive(i, true);
  }

  function pick(row) {
    if (!activeSelect || row.disabled) return;
    activeSelect.value = row.value;
    activeSelect.dispatchEvent(new Event('change', { bubbles: true }));
    close();
    try { activeSelect.focus(); } catch (e) { /* ignore */ }
  }

  function place() {
    if (!panel || !activeSelect) return;
    var r = activeSelect.getBoundingClientRect();
    // خارج الشاشة؟ نخفي اللوحة فقط (وتظهر عند العودة) بدل إغلاقها
    if (r.bottom < -4 || r.top > window.innerHeight + 4) {
      panel.style.visibility = 'hidden';
      return;
    }
    panel.style.visibility = 'visible';
    var w = Math.max(r.width, 280);
    panel.style.width = w + 'px';
    panel.style.left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8)) + 'px';
    panel.style.top = '0px';
    var ph = panel.offsetHeight;
    var below = r.bottom + 6;
    panel.style.top = (below + ph > window.innerHeight - 8 && r.top - ph - 6 > 8
      ? r.top - ph - 6 : below) + 'px';
  }

  function startPlaceTimer() {
    stopPlaceTimer();
    placeTimer = setInterval(function () {
      if (panel && panel.classList.contains('ss-open')) place();
      else stopPlaceTimer();
    }, 150);
  }

  function stopPlaceTimer() {
    if (placeTimer) { clearInterval(placeTimer); placeTimer = null; }
  }

  function open(select) {
    ensurePanel();
    if (activeSelect === select && panel.classList.contains('ss-open')) { close(); return; }
    activeSelect = select;
    panel.classList.add('ss-open');
    inputEl.value = '';
    render('');
    place();
    startPlaceTimer();
    try { inputEl.focus(); } catch (e) { /* ignore */ }
  }

  function close() {
    if (panel) panel.classList.remove('ss-open');
    stopPlaceTimer();
    activeSelect = null;
  }

  /* النقر: نمنع القائمة الأصلية ونفتح مربع البحث */
  document.addEventListener('mousedown', function (e) {
    var t = e.target;
    if (!t) return;
    var sel = t.closest ? t.closest('select[data-searchable]') : null;
    if (sel) {
      e.preventDefault();
      open(sel);
      return;
    }
    if (panel && panel.classList.contains('ss-open') &&
        !(t.closest && t.closest('.ss-panel'))) {
      close();
    }
  }, true);

  /* لوحة المفاتيح على القائمة نفسها: Enter/Space/Alt+Down تفتح البحث */
  document.addEventListener('keydown', function (e) {
    var t = e.target;
    if (!t || !t.matches || !t.matches('select[data-searchable]')) return;
    if (e.key === 'Enter' || e.key === ' ' ||
        (e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp'))) {
      e.preventDefault();
      open(t);
    } else if (e.key === 'Escape') {
      close();
    }
  }, true);

  /* التمرير/التغيير الحجم: اللوحة تتبع القائمة — تُخفى إن خرجت عن الشاشة
     (لا نُغلقها عند التمرير لأن التمرير نفسه قد يكون باتجاه القائمة) */
  window.addEventListener('scroll', function (e) {
    // تمرير داخل قائمة النتائج لا يُعيد محاذاة اللوحة
    if (panel && e.target && e.target.nodeType && panel.contains(e.target)) return;
    if (!panel || !panel.classList.contains('ss-open')) return;
    place();
  }, true);
  window.addEventListener('resize', function () {
    if (panel && panel.classList.contains('ss-open')) place();
  });
})();
