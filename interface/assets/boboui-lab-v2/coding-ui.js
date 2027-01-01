(() => {
  const byId = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  const dialog = byId('coding-dialog'), toggle = byId('coding-settings');
  const enabled = byId('coding-enabled'), list = byId('coding-plugins');
  const modelMode = byId('coding-mode');
  const status = byId('coding-model-status'), save = byId('coding-save');
  const defaults = () => ({enabled:false, plugins:['language_docs'], mode:'auto'});
  let draft = defaults(), options = draft, catalog = {}, current = () => null, persist = () => {};
  function readOptions() {
    const stored = current()?.codingOptions;
    return stored && typeof stored.enabled === 'boolean' && Array.isArray(stored.plugins)
      ? {...stored, mode:['auto','fast','quality'].includes(stored.mode) ? stored.mode : 'auto'}
      : (current() ? defaults() : draft);
  }
  function updateToggle() {
    toggle.setAttribute('aria-pressed', String(options.enabled));
    toggle.textContent = t(options.enabled ? 'coding_toggle_enabled' : 'coding_toggle');
  }
  updateToggle();
  async function load() {
    status.textContent = t('coding_model_checking'); list.replaceChildren(); save.disabled = true;
    try {
      const response = await fetch('/coding/catalog');
      if (!response.ok) throw new Error(t('coding_catalog_error'));
      const data = await response.json(); catalog = data.plugins;
      status.textContent = data.model + ' · ' + (data.installed === true ? t('model_installed') :
        data.installed === false ? t('model_not_installed').replace('{model}', data.model) : t('ollama_unavailable'));
      if (data.reviewer_model) {
        const reviewerState = data.reviewer_installed === true ? t('model_installed') :
          data.reviewer_installed === false ? t('model_not_installed').replace('{model}', data.reviewer_model) : t('ollama_unavailable');
        status.textContent += ' · ' + t('reviewer_model') + ': ' + data.reviewer_model + ' (' + reviewerState + ')';
      }
      if (!data.docs_ready) status.textContent += ' · ' + t('docs_not_installed');
      enabled.checked = options.enabled;
      modelMode.value = options.mode || 'auto';
      for (const [id, plugin] of Object.entries(catalog)) {
        const row = document.createElement('label'); row.className = 'coding-option';
        const check = document.createElement('input'); check.type = 'checkbox';
        check.value = id; check.checked = options.plugins.includes(id);
        const text = document.createElement('span'), title = document.createElement('strong');
        const description = document.createElement('small');
        title.textContent = plugin.title; description.textContent = plugin.description;
        text.append(title, description); row.append(check, text); list.append(row);
      }
      save.disabled = false;
    } catch (error) { status.textContent = error.message; }
  }
  toggle.addEventListener('click', () => { options = readOptions(); dialog.showModal(); load(); });
  document.addEventListener('boboai:language-changed', () => {
    updateToggle();
    if (dialog.open) load();
  });
  byId('coding-close').addEventListener('click', () => dialog.close());
  save.addEventListener('click', () => {
    options = {
      enabled:enabled.checked,
      plugins:[...list.querySelectorAll('input:checked')].map(x => x.value),
      mode:modelMode.value
    };
    const thread = current();
    if (thread) { thread.codingOptions = options; persist(); } else { draft = options; }
    updateToggle(); dialog.close();
  });
  window.boboCoding = {
    bind(getCurrent, saveThreads) { current = getCurrent; persist = saveThreads; this.sync(); },
    sync() { options = readOptions(); updateToggle(); },
    adopt(thread) {
      thread.codingOptions = {...draft, plugins:[...draft.plugins]};
      draft = defaults(); persist();
    },
    options(thread) {
      const value = thread?.codingOptions || defaults();
      return value.enabled ? value : undefined;
    }
  };
})();
