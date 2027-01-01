/* Local, opt-in web voice conversation. */
(() => {
  const $ = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  const state = {enabled:false, context:null, stream:null, node:null, speaking:false,
    recording:false, busy:false, chunks:[], preroll:[], quiet:0, voiced:0, noise:0.006,
    text:'', queue:[], playing:false, source:null, generation:0, pending:0, rate:48000, muted:false, next:null, modelTimer:null};
  function status(text) { if ($('voice-status')) $('voice-status').textContent = text; }
  function resetCapture() { state.recording = false; state.chunks = []; state.quiet = 0; state.voiced = 0; state.preroll = []; }
  function stopPlayback() {
    state.generation++; state.queue = []; state.text = ''; state.pending = 0; state.muted = true; state.next = null; state.markup = ''; state.codeMode = false;
    window.speechSynthesis?.cancel();
    if (state.source) { try { state.source.stop(); } catch {} state.source = null; }
    state.speaking = false; state.playing = false;
  }
  async function post(path, body, binary = false) {
    const response = await fetch(path, {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':binary ? 'audio/wav' : 'application/json', 'X-Bobo-Language':document.documentElement.dataset.language || 'en'},
      body:binary ? body : JSON.stringify(body)});
    if (!response.ok) {
      let detail = 'HTTP ' + response.status;
      try { const data = await response.json(); detail = data.error || detail; } catch {}
      throw new Error(detail);
    }
    return response;
  }
  function wav(chunks, rate) {
    const length = chunks.reduce((n, c) => n + c.length, 0);
    const all = new Float32Array(length); let pos = 0;
    for (const c of chunks) { all.set(c, pos); pos += c.length; }
    const count = Math.floor(length * 16000 / rate);
    const buf = new ArrayBuffer(44 + count * 2), view = new DataView(buf);
    const str = (off, s) => [...s].forEach((c, i) => view.setUint8(off+i, c.charCodeAt(0)));
    str(0,'RIFF'); view.setUint32(4,36+count*2,true); str(8,'WAVE'); str(12,'fmt ');
    view.setUint32(16,16,true); view.setUint16(20,1,true); view.setUint16(22,1,true);
    view.setUint32(24,16000,true); view.setUint32(28,32000,true); view.setUint16(32,2,true);
    view.setUint16(34,16,true); str(36,'data'); view.setUint32(40,count*2,true);
    for (let i=0; i<count; i++) {
      const x = i * rate / 16000, a = Math.floor(x), f = x-a;
      const sample = Math.max(-1, Math.min(1, all[a]*(1-f) + (all[Math.min(a+1,length-1)] || 0)*f));
      view.setInt16(44+i*2, sample < 0 ? sample*32768 : sample*32767, true);
    }
    return buf;
  }
  async function finishCapture() {
    if (!state.recording || state.busy) { resetCapture(); return; }
    const chunks = state.chunks, duration = chunks.reduce((n,c) => n+c.length,0)/state.rate;
    resetCapture();
    if (duration < .4) { status(t('voice_listening')); return; }
    state.busy = true; status(t('voice_recognizing'));
    try {
      const response = await post('/voice/transcribe', wav(chunks, state.rate), true);
      const data = await response.json();
      if (!state.enabled) return;
      if (data.text?.trim()) {
        const input = $('input'); input.value = data.text.trim();
        input.dispatchEvent(new Event('input', {bubbles:true}));
        $('composer').requestSubmit();
      } else status(t('voice_not_recognized'));
    } catch (error) { status(t('voice_recognition_error').replace('{error}', error.message)); }
    finally { state.busy = false; }
  }
  function capture(chunk) {
    if (!state.enabled || state.busy) return;
    let energy = 0; for (const x of chunk) energy += x*x;
    const rms = Math.sqrt(energy/chunk.length), seconds = chunk.length/state.rate;
    const threshold = Math.max(.012, state.noise * 3.2);
    const voice = rms > threshold;
    if (!state.recording) {
      if (!voice && !state.speaking) state.noise = Math.max(.002, Math.min(.025, .98*state.noise + .02*rms));
      state.preroll.push(chunk);
      if (state.preroll.length > Math.ceil(.4/seconds)) state.preroll.shift();
      state.voiced = voice ? state.voiced + seconds : 0;
      if (state.voiced < (state.speaking ? .45 : .16)) return;
      if (state.speaking) stopPlayback();
      window.boboCancelChat?.();
      state.recording = true; state.chunks = [...state.preroll]; state.quiet = 0;
      status(t('voice_thinking'));
      return;
    }
    state.chunks.push(chunk); state.quiet = voice ? 0 : state.quiet + seconds;
    const duration = state.chunks.length * seconds;
    if (state.quiet >= 1.5 || duration >= 59) finishCapture();
  }
  async function prepare(text) {
    const language = document.documentElement.dataset.language || 'en';
    try {
      const response = await post('/voice/synthesize', {text, language});
      return state.context.decodeAudioData(await response.arrayBuffer());
    } catch (error) {
      if (error.message === 'tts_language_unsupported') {
        return {browserSpeech:true, text, language:document.documentElement.lang || language};
      }
      throw error;
    }
  }
  function browserSpeak(text, language) {
    if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      return Promise.reject(new Error(t('tts_not_available')));
    }
    return new Promise((resolve, reject) => {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = language;
      utterance.onend = resolve;
      utterance.onerror = event => {
        if (['canceled','interrupted'].includes(event.error)) resolve();
        else reject(new Error(t('tts_not_available')));
      };
      window.speechSynthesis.speak(utterance);
    });
  }
  function prefetch() {
    if (!state.enabled || !state.playing || state.next || !state.queue.length) return;
    const text = state.queue[0], promise = prepare(text);
    promise.catch(() => {});
    state.next = {text, promise};
  }
  async function pump() {
    if (state.playing || !state.enabled) return;
    state.playing = true; const generation = state.generation;
    try {
      while (state.queue.length && state.enabled && generation === state.generation) {
        const text = state.queue.shift(); state.speaking = true; status(t('voice_speaking'));
        const pending = state.next;
        state.next = null;
        const audio = pending?.text === text ? await pending.promise : await prepare(text);
        prefetch();
        if (generation !== state.generation || !state.enabled) break;
        if (audio?.browserSpeech) {
          await browserSpeak(audio.text, audio.language);
        } else {
          await new Promise(resolve => {
            const source = state.context.createBufferSource(); state.source = source;
            source.buffer = audio; source.connect(state.context.destination);
            source.onended = () => { if (state.source === source) state.source = null; resolve(); };
            source.start();
          });
        }
      }
    } catch (error) { if (generation === state.generation) status(t('voice_synthesis_error').replace('{error}', error.message)); }
    finally {
      if (generation === state.generation) {
        state.playing = false; state.speaking = false;
        if (state.enabled && !state.recording && !state.busy) status(t('voice_listening'));
      }
    }
  }
  function enqueue(text) {
    text = text.replace(/https?:\/\/\S+/g, t('link_word')).replace(/[*#_`]/g, '')
      .replace(/^\s*[-•]\s*/gm, '').trim();
    for (let i=0; i<text.length; i+=550) {
      const part = text.slice(i,i+550).trim(); if (part) state.queue.push(part);
    }
    if (state.playing) prefetch(); else pump();
  }
  function feed(text) {
    state.text += text;
    // Wait for the next word before committing punctuation from a streamed token.
    const abbreviations = /(?:^|\s)(?:т|д|г|гг|ул|им|рис|стр|см|напр|др|пр|руб)\.$/i;
    while (true) {
      const boundary = /[.!?…](?:\s+)(?=\S)/g;
      let match, cut = -1;
      while ((match = boundary.exec(state.text))) {
        const end = match.index + 1;
        const prefix = state.text.slice(0, end);
        if (abbreviations.test(prefix) || /(?:^|\s)[А-ЯЁ]\.$/.test(prefix)) continue;
        if (end >= 65 || /[!?…]$/.test(prefix)) { cut = end; break; }
      }
      if (cut < 0 && state.text.length > 320) {
        const space = state.text.lastIndexOf(' ', 300);
        if (space > 120) cut = space;
      }
      if (cut < 0) break;
      enqueue(state.text.slice(0, cut));
      state.text = state.text.slice(cut).trimStart();
    }
  }
  function push(text) {
    if (!state.enabled || state.muted || window.boboCommunity?.preferences.read_aloud === false) return;
    state.markup = (state.markup || '') + text;
    const fence = String.fromCharCode(96).repeat(3);
    while (true) {
      const at = state.markup.indexOf(fence);
      if (at < 0) break;
      if (!state.codeMode) { feed(state.markup.slice(0,at)); feed(' ' + t('voice_code_notice') + ' '); }
      state.codeMode = !state.codeMode;
      state.markup = state.markup.slice(at + 3);
    }
    const keep = /\x60{1,2}$/.exec(state.markup)?.[0].length || 0;
    const ready = state.markup.slice(0, state.markup.length - keep);
    state.markup = state.markup.slice(state.markup.length - keep);
    if (!state.codeMode) feed(ready);
  }
  function finish() {
    if (state.enabled && !state.muted) {
      if (!state.codeMode) feed(state.markup || '');
      if (state.text.trim()) enqueue(state.text.trim());
    }
    state.text = ''; state.markup = ''; state.codeMode = false;
  }
  async function enable() {
    if (!navigator.mediaDevices?.getUserMedia || !window.isSecureContext) {
      status(t('microphone_secure_context')); return;
    }
    try {
      status(t('request_microphone'));
      state.stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,
        noiseSuppression:true, autoGainControl:true, channelCount:1}});
      state.context = new AudioContext(); await state.context.resume(); state.rate = state.context.sampleRate;
      await state.context.audioWorklet.addModule('/assets/boboui-lab-v2/voice-capture.js');
      const input = state.context.createMediaStreamSource(state.stream);
      state.node = new AudioWorkletNode(state.context, 'bobo-capture');
      const mute = state.context.createGain(); mute.gain.value = 0;
      input.connect(state.node); state.node.connect(mute); mute.connect(state.context.destination);
      state.node.port.onmessage = event => capture(event.data);
      state.enabled = true; $('voice-toggle').textContent = t('disable_voice');
      $('voice-toggle').setAttribute('aria-pressed','true'); status(t('voice_listening'));
      post('/voice/warmup', {}).then(() => {
        const poll = async () => {
          try {
            const response = await fetch('/voice/status', {credentials:'same-origin'});
            const data = await response.json();
            if (!state.enabled) return;
            const names = {cold:t('model_waiting'), loading:t('model_loading'), ready:t('model_ready'), error:t('model_error')};
            $('voice-model-status').textContent = t('speech_status').replace('{stt}', names[data.state.stt] || '—').replace('{tts}', names[data.state.tts] || '—');
            if (data.state.stt === 'ready' && data.state.tts === 'ready') clearInterval(state.modelTimer);
          } catch {}
        };
        if (!state.enabled) return;
        poll(); state.modelTimer = setInterval(poll, 2000);
      }).catch(error => { if (state.enabled) $('voice-model-status').textContent = error.message; });
    } catch (error) { disable(); status(t('voice_enable_error').replace('{error}', error.message)); }
  }
  function disable() {
    state.enabled = false; clearInterval(state.modelTimer); state.modelTimer = null;
    if ($('voice-model-status')) $('voice-model-status').textContent = '';
    stopPlayback(); resetCapture();
    state.stream?.getTracks().forEach(track => track.stop()); state.stream = null;
    state.node?.disconnect(); state.node = null;
    if (state.context) { state.context.close().catch(() => {}); state.context = null; }
    if ($('voice-toggle')) { $('voice-toggle').textContent = t('enable_voice'); $('voice-toggle').setAttribute('aria-pressed','false'); }
    status(t('voice_off'));
  }
  function begin() { stopPlayback(); state.muted = false; }
  document.addEventListener('boboai:language-changed', () => {
    if ($('voice-toggle')) $('voice-toggle').textContent = t(state.enabled ? 'disable_voice' : 'enable_voice');
    if (!state.busy && !state.speaking) status(t(state.enabled ? 'voice_listening' : 'voice_off'));
  });
  window.boboVoice = {begin, push, finish, cancel:stopPlayback};
  document.addEventListener('DOMContentLoaded', () => {
    $('voice-toggle').onclick = () => state.enabled ? disable() : enable();
    $('voice-finish').onclick = finishCapture;
    $('voice-interrupt').onclick = () => { stopPlayback(); status(state.enabled ? t('voice_listening') : t('voice_off')); };
    window.addEventListener('pagehide', disable);
  });
})();
