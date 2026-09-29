/* رفع التوقيع والختم — تفاعل كامل (v2.50):
   نقر لاختيار الملف، معاينة فورية، زر معاينة بشفافية (إزالة الخلفية)،
   زر ✕ للحذف، ورفع XHR بشريط تقدم داخل نموذج marks-form. */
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
    hidePaper(slot);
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
    hidePaper(slot);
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
      hidePaper(slot);
      setHint(slot, 'غير محفوظ بعد — اضغط حفظ');
    };
    reader.readAsDataURL(file.files[0]);
  }

  function hidePaper(slot) {
    var paper = qs(slot, '.mark-paper');
    if (paper) { paper.removeAttribute('src'); paper.style.display = 'none'; }
  }

  function showPaper(slot, dataUrl, stripped) {
    var paper = qs(slot, '.mark-paper');
    if (!paper) return;
    paper.src = dataUrl;
    paper.style.display = 'block';
    setHint(slot, stripped ? 'تمت إزالة الخلفية ✓ — انقر الصورة لإخفائها' : 'المعاينة — انقر الصورة لإخفائها');
    paper.onclick = function (e) {
      e.stopPropagation();
      hidePaper(slot);
      setHint(slot, 'انقر لاختيار صورة');
    };
  }

  function postPreview(slot, blobOrFile) {
    var fd = new FormData();
    var name = 'preview.png';
    var file = blobOrFile instanceof File ? blobOrFile : new File([blobOrFile], name, { type: blobOrFile.type || 'image/png' });
    fd.append('file', file, file.name || name);
    var csrf = '';
    var form = slot.closest('form');
    var token = form ? form.querySelector('input[name="csrf_token"]') : null;
    if (token) { csrf = token.value; fd.append('csrf_token', csrf); }
    var xhr = new XMLHttpRequest();
    xhr.open('POST', slot.dataset.preview);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    if (csrf) xhr.setRequestHeader('X-CSRFToken', csrf);
    xhr.onload = function () {
      var data = null;
      try { data = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
      if (data && data.ok) {
        showPaper(slot, data.image, data.stripped);
      } else {
        setHint(slot, (data && data.message) || 'تعذّرت المعاينة');
      }
    };
    xhr.onerror = function () { setHint(slot, 'خطأ في الاتصال بالمعاينة'); };
    xhr.send(fd);
  }

  function onPreview(slot) {
    var file = qs(slot, '.mark-file');
    if (file && file.files && file.files.length) {
      postPreview(slot, file.files[0]);
      return;
    }
    var img = qs(slot, '.mark-thumb');
    if (img && img.src && !slot.classList.contains('pending-delete')) {
      setHint(slot, 'جارٍ تجهيز المعاينة…');
      fetch(img.src)
        .then(function (r) {
          if (!r.ok) throw new Error('fetch');
          return r.blob();
        })
        .then(function (b) { postPreview(slot, b); })
        .catch(function () { setHint(slot, 'تعذّرت قراءة الصورة الحالية'); });
      return;
    }
    if (file) { file.value = ''; file.click(); }
  }

  function bindSlot(slot) {
    if (slot.dataset.bound) return;
    slot.dataset.bound = '1';
    slot.dataset.orig = qs(slot, '.mark-thumb') ? qs(slot, '.mark-thumb').getAttribute('src') : '';

    slot.addEventListener('click', function (e) {
      if (e.target.closest('.mark-del')) { e.preventDefault(); e.stopPropagation(); onDelete(slot); return; }
      if (e.target.closest('.mark-preview-btn')) { e.preventDefault(); e.stopPropagation(); onPreview(slot); return; }
      if (e.target.closest('.mark-paper')) { return; }
      var file = qs(slot, '.mark-file');
      if (file) { file.value = ''; file.click(); }
    });

    slot.addEventListener('keydown', function (e) {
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
  }

  window.__marksInit = initMarks;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { initMarks(document); });
  } else {
    initMarks(document);
  }
})();
