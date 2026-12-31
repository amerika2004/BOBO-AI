/* Composer actions and explicit, text-only attachments. */
(() => {
  const $ = id => document.getElementById(id);
  const menu = $('composer-options'), toggle = $('composer-add-button'), input = $('input');
  const tray = $('composer-attachments'), notice = $('composer-notice');
  const voice = document.querySelector('.voice-disclosure');
  let mode = null, files = [], reading = false;
  const modes = {
    plan:{label:'Планирование', instruction:'Составь пошаговый план решения. Укажи зависимости и критерии завершения.'},
    goal:{label:'Цель', instruction:'Помоги сформулировать цель, критерии успеха и ближайшие шаги.'},
    brief:{label:'Краткий ответ', instruction:'Ответь кратко, сохранив главное.'}
  };
  const modeMark = '\n\n--- BoboAI: способ работы ---\n';
  const fileMark = '\n\n--- BoboAI: вложения ---\n';
  function close(focus = false) {
    menu.hidden = true; toggle.setAttribute('aria-expanded','false');
    if (focus) toggle.focus();
  }
  function open() {
    voice.open = false; menu.hidden = false; toggle.setAttribute('aria-expanded','true');
  }
  function notify(text) { notice.textContent = text; notice.hidden = !text; }
  function draw() {
    tray.replaceChildren();
    function chip(label, remove) {
      const item = document.createElement('span'); item.className = 'composer-chip';
      const text = document.createElement('span'); text.textContent = label;
      const button = document.createElement('button'); button.type = 'button'; button.textContent = '×';
      button.setAttribute('aria-label','Убрать ' + label); button.onclick = () => { remove(); draw(); };
      item.append(text,button); tray.append(item);
    }
    if (mode) chip(modes[mode].label, () => { mode = null; });
    files.forEach((file,index) => chip(file.name, () => { files.splice(index,1); }));
    tray.hidden = !mode && !files.length;
  }
  toggle.onclick = () => menu.hidden ? open() : close();
  document.addEventListener('click', event => {
    if (!event.target.closest('.composer-add')) close();
  });
  voice.addEventListener('toggle', () => { if (voice.open) close(); });
  document.addEventListener('keydown', event => {
    if (menu.hidden) return;
    if (event.key === 'Escape') { event.preventDefault(); close(true); }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const items = [...menu.querySelectorAll('button')], index = items.indexOf(document.activeElement);
      items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length].focus();
    }
  });
  menu.querySelectorAll('[data-composer-action]').forEach(button => button.onclick = () => {
    const action = button.dataset.composerAction;
    close();
    if (action === 'files' || action === 'folder') { $(action === 'files' ? 'composer-files' : 'composer-folder').click(); return; }
    if (modes[action]) { mode = mode === action ? null : action; draw(); input.focus(); return; }
    const nav = document.querySelector('.nav-button[data-view="' + action + '"]');
    if (nav) nav.click();
  });
  const icons = {
    files:'<path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6"/>',
    folder:'<path d="M3 6h7l2 2h9v11H3z"/>',
    vision:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    plan:'<path d="M9 6h11M9 12h11M9 18h11M3 6l1.5 1.5L7 4M3 12l1.5 1.5L7 10M3 18l1.5 1.5L7 16"/>',
    goal:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    brief:'<path d="M4 6h16M4 12h12M4 18h8"/>',
    research:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
    memory:'<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    tasks:'<path d="m4 12 5 5L20 6"/>'
  };
  menu.querySelectorAll('[data-composer-action]').forEach(button => {
    button.querySelector('.option-icon').innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + icons[button.dataset.composerAction] + '</svg>';
  });
  function addFollowups(actions) {
    const details = document.createElement('details'); details.className = 'followup-menu';
    const summary = document.createElement('summary'); summary.textContent = 'Продолжить';
    const list = document.createElement('div');
    for (const [label, prompt] of [
      ['Подробнее','Объясни предыдущий ответ подробнее.'],
      ['Пример','Покажи пример к предыдущему ответу.'],
      ['Другие варианты','Предложи альтернативы предыдущему решению и сравни их.']
    ]) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = label;
      button.onclick = () => {
        input.value = (input.value.trim() ? input.value.trimEnd() + '\n' : '') + prompt;
        input.dispatchEvent(new Event('input', {bubbles:true})); input.focus(); details.open = false;
      };
      list.append(button);
    }
    details.append(summary,list); actions.append(details);
  }
  const allowed = /\.(txt|md|rst|csv|json|ya?ml|toml|xml|html|css|js|jsx|ts|tsx|py|c|cpp|h|rs|go|java|cs|ini|cfg|log|sh|ps1|sql|vue|svelte)$/i;
  async function attach(list) {
    if (reading) return;
    reading = true; notify('Читаю файлы…');
    let skipped = 0, truncated = 0;
    try {
      for (const file of list) {
        const name = file.webkitRelativePath || file.name;
        if (files.length >= 6 || !allowed.test(file.name) || file.size > 131072 || files.some(x => x.name === name)) { skipped++; continue; }
        try {
          const text = await file.text();
          if (text.includes('\0')) { skipped++; continue; }
          const remaining = Math.max(0, 6000 - files.reduce((sum, item) => sum + item.text.length, 0));
          if (!remaining) { skipped++; continue; }
          if (text.length > remaining) truncated++;
          files.push({name, text:text.slice(0,remaining)});
        } catch { skipped++; }
      }
      draw();
      notify([skipped ? 'Пропущено файлов: ' + skipped + '. Лимит — 6 файлов до 128 КБ и 6 000 символов текста.' : '',
        truncated ? 'Сокращено файлов из-за лимита вложений: ' + truncated + '.' : ''].filter(Boolean).join(' '));
    } finally { reading = false; }
  }
  for (const id of ['composer-files','composer-folder']) {
    $(id).addEventListener('change', async event => {
      const chosen = [...event.target.files]; event.target.value = ''; await attach(chosen);
    });
  }
  function message(text) {
    if (reading) { notify('Дождитесь чтения файлов.'); return ''; }
    if (!text && !files.length) return '';
    let result = text || 'Проанализируй приложенные файлы.';
    if (mode) result += modeMark + modes[mode].label + '\n' + modes[mode].instruction;
    if (files.length) result += fileMark + files.map(file => 'Файл: ' + file.name + '\n' + file.text).join('\n\n');
    if (result.length > 8000) {
      notify('Сообщение вместе с вложениями превышает 8 000 символов. Сократите текст или уберите вложения.');
      return '';
    }
    return result;
  }
  function reset() { mode = null; files = []; draw(); notify(''); close(); }
  function renderMessage(root, content) {
    const raw = String(content ?? ''), fileIndex = raw.indexOf(fileMark);
    const beforeFiles = fileIndex < 0 ? raw : raw.slice(0,fileIndex);
    const modeIndex = beforeFiles.indexOf(modeMark);
    root.textContent = modeIndex < 0 ? beforeFiles : beforeFiles.slice(0,modeIndex);
    if (modeIndex >= 0) {
      const label = document.createElement('small'); label.className = 'message-mode';
      label.textContent = beforeFiles.slice(modeIndex + modeMark.length).split('\n')[0]; root.append(label);
    }
    if (fileIndex >= 0) {
      const details = document.createElement('details'); details.className = 'message-files';
      const summary = document.createElement('summary'); summary.textContent = 'Приложенные файлы';
      const pre = document.createElement('pre'); pre.textContent = raw.slice(fileIndex + fileMark.length);
      details.append(summary,pre); root.append(details);
    }
  }
  window.boboComposer = {message,reset,renderMessage,addFollowups};
})();
