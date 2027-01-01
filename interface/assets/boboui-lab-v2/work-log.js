/* Collapsible activity for events actually received by the chat. */
(() => {
  const expanded = new Map();
  const t = key => window.boboLanguage?.t(key) || key;
  function duration(ms) {
    const seconds = Math.max(1, Math.floor(ms / 1000));
    const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), rest = seconds % 60;
    return [hours ? hours + ' ' + t('hours_short') : '', minutes ? minutes + ' ' + t('minutes_short') : '', rest || (!hours && !minutes) ? rest + ' ' + t('seconds_short') : ''].filter(Boolean).join(' ');
  }
  function title(ms, running, count) {
    if (running) return t('work_running') + ' · ' + duration(ms);
    if (Number.isFinite(ms)) return t('work_duration') + ' ' + duration(ms);
    return t('work_actions') + ' · ' + count;
  }
  function remember(details, key) {
    details.open = expanded.get(key) || false;
    details.addEventListener('toggle', () => { if (details.isConnected) expanded.set(key, details.open); });
  }
  function create(key, tools = [], ms = null, running = false) {
    if (!running && !tools.length && !Number.isFinite(ms)) return null;
    const details = document.createElement('details'); details.className = 'work-log';
    remember(details, key);
    const summary = document.createElement('summary');
    const label = document.createElement('span'); label.className = 'work-log-label';
    const arrow = document.createElement('span'); arrow.className = 'work-log-arrow'; arrow.textContent = '⌄'; arrow.setAttribute('aria-hidden','true');
    summary.append(label, arrow);
    const list = document.createElement('div'); list.className = 'work-log-list';
    const note = document.createElement('p'); note.className = 'work-log-note';
    details.append(summary, list, note); details.dataset.key = key;
    update(details, tools, ms, running);
    return details;
  }
  function update(details, tools, ms, running, stage = '') {
    if (!details) return;
    details.querySelector('.work-log-label').textContent = title(ms, running, tools.length) + (running && stage ? ' · ' + stage : '');
    const list = details.querySelector('.work-log-list');
    // Tool events arrive in order. Keep existing details nodes and their open state.
    for (let index = list.children.length; index < tools.length; index++) {
      const event = tools[index] || {};
      const item = document.createElement('details'); item.className = 'work-log-item';
      remember(item, details.dataset.key + ':' + index);
      const summary = document.createElement('summary');
      const icon = document.createElement('span'); icon.className = 'work-log-icon'; icon.textContent = '▣'; icon.setAttribute('aria-hidden','true');
      const name = document.createElement('span'); name.className = 'work-log-name';
      name.textContent = String(event.tool || t('tool_name')).replaceAll('_',' ');
      const status = document.createElement('small'); status.className = 'work-log-status';
      status.textContent = event.status === 'completed' ? t('done')
        : event.status === 'failed' ? t('error')
        : event.status === 'deduplicated' ? t('repeat_prevented')
        : String(event.status || t('finished'));
      summary.append(icon, name, status); item.append(summary);
      let result = event.error ?? event.result;
      if (result?.confirmation_required) result = {path:result.path, status:t('awaiting_confirmation')};
      if (result !== undefined && result !== null) {
        const pre = document.createElement('pre'); pre.className = 'work-log-output';
        const text = typeof result === 'string' ? result : JSON.stringify(result, null, 2);
        pre.textContent = text.length > 12000 ? text.slice(0,12000) + '\n' + t('truncated_output') : text;
        item.append(pre);
      } else {
        const note = document.createElement('p'); note.className = 'work-log-note'; note.textContent = t('no_tool_output'); item.append(note);
      }
      list.append(item);
    }
    while (list.children.length > tools.length) list.lastElementChild.remove();
    list.hidden = !tools.length;
    list.dataset.label = t('actions_count').replace('{count}', tools.length);
    const note = details.querySelector('.work-log-note');
    note.hidden = tools.length > 0;
    note.textContent = running ? (stage || t('waiting_event')) : t('response_without_tools');
  }
  window.boboWorkLog = {create, update};
})();
