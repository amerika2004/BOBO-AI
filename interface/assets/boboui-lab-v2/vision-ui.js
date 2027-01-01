(() => {
  const byId = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  const form = byId('vision-form'), status = byId('vision-status');
  const video = byId('vision-video'), preview = byId('vision-preview');
  const open = byId('vision-open-camera'), snap = byId('vision-snap');
  const close = byId('vision-close-camera');
  let selected = null, stream = null, previewUrl = null;
  let referenceUrl = null, running = false;
  let hasVisionResult = false;
  status.textContent = t('vision_result_placeholder');
  byId('vision-stage').textContent = t('vision_prepare');
  document.addEventListener('boboai:language-changed', () => {
    if (!running) {
      byId('vision-stage').textContent = t('vision_prepare');
      if (!hasVisionResult) status.textContent = t('vision_result_placeholder');
    }
  });
  const progress = byId('vision-progress'), previews = byId('vision-previews');
  byId('vision-reference').addEventListener('change', event => {
    if (referenceUrl) URL.revokeObjectURL(referenceUrl);
    const file = event.target.files[0];
    referenceUrl = file ? URL.createObjectURL(file) : null;
    const stage = byId('vision-reference-stage'), image = byId('vision-reference-preview');
    if (referenceUrl) image.src = referenceUrl; else image.removeAttribute('src');
    stage.hidden = !file;
    previews.classList.toggle('has-reference', !!file);
  });

  function localizeStage(stage) {
    const keys = {'Подготовка':'vision_prepare', 'Готово':'vision_done', 'Обработка прервана':'vision_interrupted'};
    return keys[stage] ? t(keys[stage]) : stage;
  }
  function displayProgress(stage, percent, started, estimate) {
    progress.hidden = false;
    byId('vision-stage').textContent = localizeStage(stage);
    byId('vision-percent').textContent = percent + '%';
    byId('vision-progress-fill').style.width = percent + '%';
    progress.querySelector('[role="progressbar"]').setAttribute('aria-valuenow', String(percent));
    const elapsed = (Date.now() - started) / 1000;
    const remaining = Math.ceil(estimate - elapsed);
    byId('vision-time').textContent = percent === 100
      ? t('elapsed_done').replace('{seconds}', String(Math.ceil(elapsed)))
      : t('elapsed_time').replace('{seconds}', String(Math.floor(elapsed))) + ' · ' +
        (remaining > 0 ? t('elapsed_remaining').replace('{seconds}', String(remaining)) : t('time_unknown'));
  }

  async function runProcess(kind, data) {
    if (running) throw new Error(t('wait_process'));
    running = true;
    const started = Date.now(), key = 'boboai.vision.duration.' + kind;
    let estimate = kind === 'web' ? 20 : (data.reference ? 18 : 15);
    try {
      const previous = Number(sessionStorage.getItem(key));
      if (previous > 0 && previous < 600) estimate = previous;
    } catch {}
    stopCamera();
    const controls = ['vision-file', 'vision-capture', 'vision-reference', 'vision-open-camera']
      .map(byId);
    controls.forEach(control => { control.disabled = true; });
    previews.classList.add('is-scanning');
    displayProgress(t('vision_prepare'), 0, started, estimate);
    let stage = t('vision_prepare'), percent = 0;
    const timer = setInterval(() => displayProgress(stage, percent, started, estimate), 500);
    try {
      const response = await fetch('/vision/process', {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({kind, data})});
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || error.error || t('vision_processing_error'));
      }
      const reader = response.body.getReader(), decoder = new TextDecoder();
      let buffer = '', result = null;
      while (true) {
        const chunk = await reader.read();
        buffer += decoder.decode(chunk.value || new Uint8Array(), {stream:!chunk.done});
        const lines = buffer.split('\n'); buffer = lines.pop();
        for (const line of lines) {
          if (!line.trim()) continue;
          const update = JSON.parse(line);
          if (update.error) throw new Error(update.error);
          stage = localizeStage(update.stage || (update.percent === 100 ? 'Готово' : stage));
          percent = update.percent ?? percent;
          displayProgress(stage, percent, started, estimate);
          if (update.result) result = update.result;
        }
        if (chunk.done) break;
      }
      if (!result) throw new Error(t('vision_interrupted'));
      try { sessionStorage.setItem(key, String((Date.now() - started) / 1000)); } catch {}
      return result;
    } catch (error) {
      byId('vision-stage').textContent = t('vision_interrupted');
      byId('vision-time').textContent = error.message;
      throw error;
    } finally {
      clearInterval(timer); running = false; previews.classList.remove('is-scanning');
      controls.forEach(control => { control.disabled = false; });
    }
  }

  function stopCamera() {
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null; video.srcObject = null; video.hidden = true;
    byId('vision-placeholder').hidden = !!selected;
    snap.hidden = true; close.hidden = true; open.hidden = false;
  }
  function selectPhoto(blob) {
    selected = blob;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = blob ? URL.createObjectURL(blob) : null;
    if (previewUrl) preview.src = previewUrl; else preview.removeAttribute('src');
    preview.hidden = !blob;
    byId('vision-placeholder').hidden = !!blob;
  }
  for (const id of ['vision-file', 'vision-capture']) {
    byId(id).addEventListener('change', event => {
      const file = event.target.files[0];
      if (!file) return;
      stopCamera();
      byId(id === 'vision-file' ? 'vision-capture' : 'vision-file').value = '';
      selectPhoto(file); status.textContent = '';
    });
  }
  open.addEventListener('click', async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      status.textContent = t('camera_secure_context');
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}, audio:false});
      video.srcObject = stream; video.hidden = false; byId('vision-placeholder').hidden = true; await video.play();
      open.hidden = true; snap.hidden = false; close.hidden = false; status.textContent = '';
    } catch (error) { stopCamera(); status.textContent = t('camera_open_error'); }
  });
  close.addEventListener('click', stopCamera);
  snap.addEventListener('click', () => {
    if (!video.videoWidth) return;
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    canvas.toBlob(blob => {
      if (blob) { selectPhoto(blob); byId('vision-file').value = ''; byId('vision-capture').value = ''; }
    }, 'image/jpeg', .9);
    stopCamera();
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopCamera(); });
  new MutationObserver(() => { if (byId('vision-view').hidden) stopCamera(); })
    .observe(byId('vision-view'), {attributes:true, attributeFilter:['hidden']});

  async function encodePhoto(blob) {
    // Re-encode in the browser to handle camera formats and keep uploads bounded.
    const url = URL.createObjectURL(blob);
    try {
      const img = new Image();
      await new Promise((resolve, reject) => {
        img.onload = resolve; img.onerror = () => reject(new Error(t('image_format_error')));
        img.src = url;
      });
      const scale = Math.min(1, 1920 / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
      canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', .88).split(',')[1];
    } finally { URL.revokeObjectURL(url); }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!selected) { status.textContent = t('select_photo_first'); return; }
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true; hasVisionResult = false; status.textContent = t('vision_analyzing');
    try {
      const image = await encodePhoto(selected);
      const ref = byId('vision-reference').files[0];
      const reference = ref ? await encodePhoto(ref) : null;
      const data = await runProcess('image', {image, reference, question:byId('vision-question').value});
      const faces = data.face_analysis;
      const lines = [t('face_count').replace('{count}', String(faces.count))];
      if (faces.cosine_similarity != null) lines.push(t('similarity_score').replace('{score}', String(faces.cosine_similarity)) + t('identity_not_proven'));
      lines.push(data.description || data.vision_error || t('vision_model_missing'));
      status.textContent = lines.join('\n'); hasVisionResult = true;
    } catch (error) { status.textContent = error.message || t('vision_error'); hasVisionResult = true; }
    finally { button.disabled = false; }
  });

  const webForm = byId('vision-web-form'), webStatus = byId('vision-web-status');
  const webResults = byId('vision-web-results');
  webForm.addEventListener('submit', async event => {
    event.preventDefault();
    const query = byId('vision-web-query').value.trim();
    if (!query) return;
    const button = webForm.querySelector('button');
    button.disabled = true; webStatus.textContent = t('vision_searching'); webResults.replaceChildren();
    try {
      const data = await runProcess('web', {query});
      for (const item of data.items || []) {
        let url;
        try { url = new URL(item.url); } catch { continue; }
        if (!['https:', 'http:'].includes(url.protocol)) continue;
        const card = document.createElement('article'); card.className = 'vision-source';
        const link = document.createElement('a'); link.href = url.href; link.target = '_blank';
        link.rel = 'noopener noreferrer'; link.textContent = item.title || url.hostname;
        const host = document.createElement('small'); host.textContent = url.hostname;
        const snippet = document.createElement('p'); snippet.textContent = item.snippet || '';
        card.append(link, host, snippet); webResults.append(card);
      }
      const findings = data.findings || [];
      if (findings.length) {
        const summary = document.createElement('section'); summary.className = 'vision-summary';
        const heading = document.createElement('strong'); heading.textContent = t('source_information');
        summary.append(heading);
        for (const finding of findings) {
          const row = document.createElement('p'); row.textContent = finding.claim;
          const source = document.createElement('a');
          try {
            const url = new URL(finding.url);
            if (['https:', 'http:'].includes(url.protocol)) {
              source.href = url.href; source.target = '_blank'; source.rel = 'noopener noreferrer';
              source.textContent = t('source'); row.append(' ', source);
            }
          } catch {}
          summary.append(row);
        }
        webResults.prepend(summary);
      }
      webStatus.textContent = data.summary_error || (webResults.childElementCount ? t('search_results') : t('sources_not_found'));
    } catch (error) { webStatus.textContent = error.message || t('search_error'); }
    finally { button.disabled = false; }
  });
})();
