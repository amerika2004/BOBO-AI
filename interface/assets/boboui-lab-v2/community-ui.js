(() => {
  const $ = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  const defaults = {theme:'dark', accent:'blue', density:'comfortable', enter_send:true,
    read_aloud:true, shared_context:true, show_author:false, answer_style:'balanced', language:'device'};
  let preferences = {...defaults}, user = null, generation = 0;
  async function api(path, body) {
    const response = await fetch(path, {method:body === undefined ? 'GET' : 'POST',
      credentials:'same-origin', headers:body === undefined ? {} : {'Content-Type':'application/json'},
      body:body === undefined ? undefined : JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || data.error || 'HTTP ' + response.status);
    return data;
  }
  function apply() {
    const html = document.documentElement;
    html.dataset.theme = preferences.theme;
    html.dataset.accent = preferences.accent;
    html.dataset.density = preferences.density;
    for (const key of ['theme','accent','density','answer_style']) $('pref-' + key).value = preferences[key];
    for (const key of ['read_aloud','shared_context','show_author']) $('pref-' + key).checked = preferences[key];
    $('enter-send').checked = preferences.enter_send;
    $('pref-language').value = preferences.language;
    window.boboLanguage?.apply(preferences.language);
  }
  async function activate(next) {
    user = next; const token = ++generation;
    preferences = {...defaults}; apply();
    $('shared-items').replaceChildren(); $('shared-status').textContent = '';
    if (!user) return;
    try {
      const data = await api('/preferences');
      if (token !== generation) return;
      preferences = {...defaults, ...data}; apply();
    } catch (error) { if (token === generation) $('preferences-status').textContent = error.message; }
  }
  $('save-preferences').onclick = async () => {
    const values = {};
    for (const key of ['theme','accent','density','answer_style']) values[key] = $('pref-' + key).value;
    for (const key of ['read_aloud','shared_context','show_author']) values[key] = $('pref-' + key).checked;
    values.enter_send = $('enter-send').checked;
    values.language = $('pref-language').value;
    try {
      const data = await api('/preferences', values);
      preferences = {...defaults, ...data}; apply();
      $('preferences-status').textContent = window.boboLanguage?.t('settings_saved') || 'Личные настройки сохранены.';
    } catch (error) { $('preferences-status').textContent = error.message; }
  };
  async function load() {
    const status = $('shared-status'), list = $('shared-items');
    status.textContent = t('loading');
    try {
      const data = await api('/shared?q=' + encodeURIComponent($('shared-search').value));
      list.replaceChildren();
      status.textContent = data.items.length ? t('publications_count').replace('{count}', data.items.length) : t('no_publications');
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const meta = document.createElement('small'); meta.textContent = item.author + ' · ' + item.created_at;
        const body = document.createElement('p'); body.textContent = item.content;
        card.append(title, meta, body);
        list.append(card);
      }
    } catch (error) { status.textContent = error.message; }
  }
  $('shared-refresh').onclick = load;
  document.addEventListener('boboai:language-changed', () => {
    if (!$('shared-view').hidden && user) load();
  });
  $('shared-search').addEventListener('keydown', event => { if (event.key === 'Enter') load(); });
  window.boboCommunity = {activate, load, get preferences() { return preferences; }};
})();
