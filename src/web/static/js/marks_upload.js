/* رفع التوقيع والختم — تفاعل كامل (v2.51):
   نقر لاختيار الملف، معاينة فورية، زر «ذكاء اصطناعي» يحوّل الخلفية إلى شفافة
   ويطبّقها على الصورة، مربع حذف ×، رفع XHR بشريط تقدم، ومجسّم تكبير عائم
   يظهر عند الوقوف على الصورة ويختفي عند إزالة المؤشر. */
(function () {
  'use strict';

  function kindLabel(slot) {
    return slot.dataset.kind === 'signature' ? 'التوقيع' : 'الختم';
  }

  function qs(slot, sel) { return slot.querySelector(sel); }

  function setHint(slot, text) {
    var hint = qs(slot, '.mark-hint');
    if (hint) hint.textContent = text;
  }

  function showEmpty(slot) {
    var img = qs(slot, '.mark-thumb');
    if (img) img.remove();
    var del = qs(slot, '.mark-del');
    if (del) del.remove();
    slot.classList.remove('has-image', 'pending-delete', 'dirty');
    slot.removeAttribute('data-pending');
    if (!qs(slot, '.mark-empty')) {
      var empty = document.createElement('div');
      empty.className = 'mark-empty';
      empty.innerHTML = '<i class="bi bi-upload"></i><span></span>';
      empty.querySelector('span').textContent = kindLabel(slot);
      slot.insertBefore(empty, slot.firstChild);
    }
    var flag = qs(slot, '.mark-flag');
    if (flag) flag.value = '';
    var file = qs(slot, '.mark-file');
    if (file) file.value = '';
    setHint(slot, 'انقر لاختيار صورة');
  }

  function showImage(slot, url) {
    slot.dataset.orig = url;
    slot.classList.remove('dirty');
    var thumb = ensureThumb(slot);
    thumb.src = url;
    thumb.classList.remove('fading');
    var flag = qs(slot, '.mark-flag');
    if (flag) flag.value = '';
    var file = qs(slot, '.mark-file');
    if (file) file.value = '';
    setHint(slot, 'انقر لاختيار صورة');
  }

  function restoreOrig(slot) {
    if (slot.dataset.orig) {
      showImage(slot, slot.dataset.orig);
    } else {
      showEmpty(slot);
    }
  }

  function onDelete(slot) {
    var flag = qs(slot, '.mark-flag');
    var file = qs(slot, '.mark-file');
    if (slot.classList.contains('pending-delete')) {
      restoreOrig(slot);
      return;
    }
    if (slot.classList.contains('dirty') || (file && file.files && file.files.length)) {
      restoreOrig(slot);
      return;
    }
    if (flag) flag.value = 'on';
    slot.classList.add('pending-delete');
    var img = qs(slot, '.mark-thumb');
    if (img) img.classList.add('fading');
    setHint(slot, 'سيُحذف عند الحفظ — انقر ✕ للتراجع');
  }

  function ensureThumb(slot) {
    var empty = qs(slot, '.mark-empty');
    if (empty) empty.remove();
    slot.classList.remove('pending-delete');
    slot.removeAttribute('data-pending');
    var thumb = qs(slot, '.mark-thumb');
    if (!thumb) {
      thumb = document.createElement('img');
      thumb.className = 'mark-thumb';
      thumb.alt = kindLabel(slot);
      slot.insertBefore(thumb, slot.firstChild);
    }
    if (!qs(slot, '.mark-del')) {
      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'mark-del';
      del.title = 'إزالة ' + kindLabel(slot);
      del.setAttribute('aria-label', 'إزالة ' + kindLabel(slot));
      del.innerHTML = '&times;';
      slot.appendChild(del);
    }
    slot.classList.add('has-image');
    return thumb;
  }

  function onFileSelected(slot) {
    var file = qs(slot, '.mark-file');
    if (!file || !file.files || !file.files.length) return;
    var flag = qs(slot, '.mark-flag');
    if (flag) flag.value = '';
    var reader = new FileReader();
    reader.onload = function (ev) {
      var thumb = ensureThumb(slot);
      thumb.src = ev.target.result;
      thumb.classList.remove('fading');
      slot.classList.add('dirty');
      slot.dataset.pending = '1';
      setHint(slot, 'غير محفوظ — اضغط ✨ لاستخراج ' + kindLabel(slot) + ' فقط ثم حفظ');
    };
    reader.readAsDataURL(file.files[0]);
  }

  /* ===== زر الذكاء الاصطناعي: تحويل الخلفية إلى شفافة وتطبيقها ===== */

  function extFromDataUrl(u) {
    var m = (u.match(/data:(image\/[a-z0-9.+-]+);/) || [])[1] || 'image/png';
    var sub = m.split('/')[1].toLowerCase();
    if (sub === 'jpeg') return '.jpg';
    if (sub === 'png' || sub === 'webp' || sub === 'gif' || sub === 'bmp') return '.' + sub;
    return '.png';
  }

  function dataUrlToFile(dataUrl, nameBase) {
    var parts = dataUrl.split(',');
    var mime = (parts[0].match(/data:(.*?);/) || [])[1] || 'image/png';
    var bin = atob(parts[1]);
    var arr = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new File([arr], nameBase + extFromDataUrl(dataUrl), { type: mime });
  }

  function applyAiResult(slot, dataUrl, originalName) {
    var base = originalName ? originalName.replace(/\.[^.]+$/, '') : (slot.dataset.kind + '_ai');
    var f = dataUrlToFile(dataUrl, base);
    var dt = new DataTransfer();
    dt.items.add(f);
    var file = qs(slot, '.mark-file');
    if (file) file.files = dt.files;
    var thumb = ensureThumb(slot);
    thumb.src = dataUrl;
    thumb.classList.remove('fading');
    slot.classList.add('dirty');
    slot.dataset.pending = '1';
  }

  function setAiBusy(slot, busy) {
    var btn = qs(slot, '.mark-ai');
    if (!btn) return;
    btn.disabled = busy;
    btn.classList.toggle('loading', busy);
  }

  function aiClean(slot, blobOrFile, originalName) {
    setAiBusy(slot, true);
    setHint(slot, 'جارٍ المعالجة بالذكاء الاصطناعي…');
    var fd = new FormData();
    var file = blobOrFile instanceof File ? blobOrFile : new File([blobOrFile], 'current.png', { type: blobOrFile.type || 'image/png' });
    fd.append('file', file, file.name || 'current.png');
    var csrf = '';
    var form = slot.closest('form');
    var token = form ? form.querySelector('input[name="csrf_token"]') : null;
    if (token) { csrf = token.value; fd.append('csrf_token', csrf); }
    var xhr = new XMLHttpRequest();
    xhr.open('POST', slot.dataset.preview);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    if (csrf) xhr.setRequestHeader('X-CSRFToken', csrf);
    xhr.onload = function () {
      setAiBusy(slot, false);
      var data = null;
      try { data = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
      if (data && data.ok && data.reason === 'kept') {
        setHint(slot, 'تعذّر استخراج ' + kindLabel(slot) + ' — جرّب صورة بخلفية أفتح');
      } else if (data && data.ok) {
        applyAiResult(slot, data.image, originalName);
        if (data.reason === 'stripped') setHint(slot, 'استُخرج ' + kindLabel(slot) + ' فقط ✓ — الخلفية شفافة، اضغط حفظ للحفظ');
        else setHint(slot, 'الخلفية شفافة أصلاً ✓ — اضغط حفظ');
      } else {
        setHint(slot, (data && data.message) || 'تعذّرت المعالجة');
      }
    };
    xhr.onerror = function () {
      setAiBusy(slot, false);
      setHint(slot, 'خطأ في الاتصال بالخادم');
    };
    xhr.send(fd);
  }

  function onAi(slot) {
    if (slot.classList.contains('pending-delete')) return;
    var file = qs(slot, '.mark-file');
    if (file && file.files && file.files.length) {
      aiClean(slot, file.files[0], file.files[0].name);
      return;
    }
    var img = qs(slot, '.mark-thumb');
    if (img && img.src && slot.classList.contains('has-image')) {
      setHint(slot, 'جارٍ جلب الصورة…');
      fetch(img.src)
        .then(function (r) { if (!r.ok) throw new Error('fetch'); return r.blob(); })
        .then(function (b) { aiClean(slot, b, ''); })
        .catch(function () { setHint(slot, 'تعذّرت قراءة الصورة الحالية'); });
      return;
    }
    if (file) { file.value = ''; file.click(); }
  }

  /* ===== مجسّم التكبير العائم عند الوقوف على الصورة ===== */

  var zoomEl = null, zoomShownFor = null, zoomShowTimer = null, zoomHideTimer = null, zoomBound = false;

  function ensureZoom() {
    if (zoomEl) return zoomEl;
    zoomEl = document.createElement('div');
    zoomEl.className = 'img-zoom';
    zoomEl.setAttribute('aria-hidden', 'true');
    var im = document.createElement('img');
    im.alt = '';
    zoomEl.appendChild(im);
    document.body.appendChild(zoomEl);
    return zoomEl;
  }

  function zoomTriggerFrom(node) {
    if (!node || !node.closest) return null;
    var el = node.closest('.mark-thumb, .marks-block .marks-sig img, .marks-block .marks-stamp img');
    if (!el || el.tagName !== 'IMG' || !el.src) return null;
    return el;
  }

  function showZoom(el) {
    var pop = ensureZoom();
    var slot = el.closest('.mark-slot');
    var isStamp = !!el.closest('.marks-stamp') || !!(slot && slot.dataset.kind === 'stamp');
    pop.classList.toggle('for-stamp', isStamp);
    pop.querySelector('img').src = el.currentSrc || el.src;
    var r = el.getBoundingClientRect();
    var zw = pop.offsetWidth, zh = pop.offsetHeight;
    var top = r.top - zh - 14;
    if (top < 12) top = r.bottom + 14;
    if (top + zh > window.innerHeight - 12) top = Math.max(12, window.innerHeight - zh - 12);
    var left = r.left + r.width / 2 - zw / 2;
    left = Math.max(12, Math.min(left, window.innerWidth - zw - 12));
    pop.style.top = Math.max(12, top) + 'px';
    pop.style.left = left + 'px';
    pop.classList.add('show');
    zoomShownFor = el;
  }

  function hideZoom(immediate) {
    clearTimeout(zoomShowTimer);
    var run = function () {
      if (zoomEl) zoomEl.classList.remove('show');
      zoomShownFor = null;
    };
    if (immediate) {
      clearTimeout(zoomHideTimer);
      run();
    } else {
      clearTimeout(zoomHideTimer);
      zoomHideTimer = setTimeout(run, 70);
    }
  }

  function bindZoom() {
    if (zoomBound) return;
    zoomBound = true;
    ensureZoom();
    document.addEventListener('mouseover', function (e) {
      var el = zoomTriggerFrom(e.target);
      if (!el) return;
      if (zoomShownFor === el && zoomEl.classList.contains('show')) return;
      clearTimeout(zoomHideTimer);
      clearTimeout(zoomShowTimer);
      zoomShowTimer = setTimeout(function () { showZoom(el); }, 140);
    });
    document.addEventListener('mouseout', function (e) {
      var el = zoomTriggerFrom(e.target);
      if (!el) return;
      if (zoomShownFor === el) hideZoom(false);
      else clearTimeout(zoomShowTimer);
    });
    window.addEventListener('scroll', function () { hideZoom(true); }, true);
    window.addEventListener('resize', function () { hideZoom(true); });
    document.addEventListener('mousedown', function () { hideZoom(true); });
  }

  /* ===== ربط المربّعات والنموذج ===== */

  function bindSlot(slot) {
    if (slot.dataset.bound) return;
    slot.dataset.bound = '1';
    slot.dataset.orig = qs(slot, '.mark-thumb') ? qs(slot, '.mark-thumb').getAttribute('src') : '';

    slot.addEventListener('click', function (e) {
      if (e.target.closest('.mark-del')) { e.preventDefault(); e.stopPropagation(); onDelete(slot); return; }
      if (e.target.closest('.mark-ai')) { e.preventDefault(); e.stopPropagation(); onAi(slot); return; }
      var file = qs(slot, '.mark-file');
      if (file) { file.value = ''; file.click(); }
    });

    slot.addEventListener('keydown', function (e) {
      if (e.target !== slot) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        var file = qs(slot, '.mark-file');
        if (file) { file.value = ''; file.click(); }
      }
    });

    var file = qs(slot, '.mark-file');
    if (file) file.addEventListener('change', function () { onFileSelected(slot); });
  }

  function updatePreviewBlock(urls) {
    var block = document.querySelector('.marks-block');
    if (!block) return;
    [['sig', 'signature_url'], ['stamp', 'stamp_url']].forEach(function (pair) {
      var box = block.querySelector('.marks-' + pair[0]);
      if (!box) return;
      var url = urls[pair[1]];
      var img = box.querySelector('img');
      if (url) {
        if (!img) {
          box.innerHTML = '';
          img = document.createElement('img');
          img.alt = '';
          box.appendChild(img);
        }
        img.src = url;
      } else if (img) {
        box.innerHTML = pair[0] === 'sig'
          ? '<span class="marks-ph">توقيع</span>'
          : '<span class="marks-ph-circle">مكان الختم</span>';
      }
    });
  }

  function setupForm(form) {
    if (form.dataset.bound) return;
    form.dataset.bound = '1';
    var progress = form.querySelector('.marks-progress');
    var bar = progress ? progress.querySelector('.marks-progress-bar span') : null;
    var msg = form.querySelector('.marks-msg');

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (progress) {
        progress.hidden = false;
        if (bar) bar.style.width = '0%';
      }
      var btn = form.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;

      var fd = new FormData(form);
      var xhr = new XMLHttpRequest();
      xhr.open('POST', form.action);
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');

      xhr.upload.onprogress = function (ev) {
        if (ev.lengthComputable && bar) {
          bar.style.width = Math.round((ev.loaded / ev.total) * 100) + '%';
        }
      };

      xhr.onload = function () {
        if (btn) btn.disabled = false;
        if (progress) progress.hidden = true;
        var data = null;
        try { data = JSON.parse(xhr.responseText); } catch (err) { /* ignore */ }
        if (!data) data = { ok: xhr.status >= 200 && xhr.status < 300, message: 'استجابة غير متوقعة' };

        var hasUrls = data && (data.signature_url !== undefined || data.stamp_url !== undefined);
        if (hasUrls) {
          form.querySelectorAll('.mark-slot').forEach(function (slot) {
            var key = slot.dataset.kind + '_url';
            if (data[key]) showImage(slot, data[key]);
            else showEmpty(slot);
          });
          updatePreviewBlock(data);
          var warn = document.getElementById('marks-missing-alert');
          if (warn) {
            if (data.signature_url && data.stamp_url) {
              warn.style.display = 'none';
            } else {
              var missing = (!data.signature_url && !data.stamp_url)
                ? 'التوقيع <strong>و</strong> الختم'
                : (!data.signature_url ? 'التوقيع' : 'الختم');
              warn.style.display = '';
              var body = warn.querySelector('.marks-missing-body');
              if (body) {
                body.innerHTML = '<strong>لم تُرفع صورتك الكاملة بعد.</strong> '
                  + 'لن تتمكن من اعتماد أي مستند داخل المنظومة حتى ترفع '
                  + missing + ' من البطاقة المجاورة.';
              }
            }
          }
        }

        if (msg) {
          msg.textContent = data.message || (data.ok ? 'تم الحفظ' : 'حدث خطأ');
          msg.className = 'marks-msg ' + (data.ok ? 'ok' : 'err');
          msg.hidden = false;
          setTimeout(function () { msg.hidden = true; }, 4000);
        }
      };

      xhr.onerror = function () {
        if (btn) btn.disabled = false;
        if (progress) progress.hidden = true;
        if (msg) {
          msg.textContent = 'خطأ في الاتصال بالخادم';
          msg.className = 'marks-msg err';
          msg.hidden = false;
          setTimeout(function () { msg.hidden = true; }, 4000);
        }
      };

      xhr.send(fd);
    });
  }

  function initMarks(root) {
    var scope = root || document;
    scope.querySelectorAll('.mark-slot').forEach(bindSlot);
    scope.querySelectorAll('form.marks-form').forEach(setupForm);
    bindZoom();
  }

  window.__marksInit = initMarks;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { initMarks(document); });
  } else {
    initMarks(document);
  }
})();
