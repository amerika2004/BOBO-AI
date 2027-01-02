(() => {
  const $ = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  $('profile-name').textContent = t('local_profile');
  $('account-label').textContent = t('account');
  $('model-name').textContent = t('checking_connection');
  $('project-index-status').textContent = t('project_index_desc');
  $('system-output').textContent = t('refresh_status_prompt');
  $('audit-output').textContent = t('audit_empty');
  $('voice-device-note').textContent = t('voice_device_note');
  const messagesEl = $('messages'), threadsEl = $('threads'), input = $('input');
  const storageKey = 'jarvis.chat.threads.v1';
  const projectInput = $('chat-project');
  projectInput.value = localStorage.getItem('boboai.newChatProject') || '';
  projectInput.addEventListener('input', () => localStorage.setItem('boboai.newChatProject', projectInput.value));
  let threads = readThreads(), activeId = localStorage.getItem('jarvis.chat.active') || '';
  let busy = false;
  let taskMonitorTimer = null, taskMonitorRequest = 0;
  let currentUser = null, authWaiter = null, authPromise = null, registrationRequired = false;
  const enterSend = true;
  $('enter-send').checked = enterSend;
  if (!threads.some(t => t.id === activeId)) activeId = '';
  function readThreads() { try { const data = JSON.parse(localStorage.getItem(storageKey) || '[]'); return Array.isArray(data) ? data : []; } catch { return []; } }
  function persist() { localStorage.setItem(storageKey, JSON.stringify(threads.slice(0, 40))); localStorage.setItem('jarvis.chat.active', activeId); }
  function current() { return threads.find(t => t.id === activeId); }
  function renderThreads() {
    threadsEl.replaceChildren();
    for (const thread of threads) {
      const row = document.createElement('div'); row.className = 'thread-row';
      const b = document.createElement('button'); b.className = 'thread' + (thread.id === activeId ? ' active' : ''); b.textContent = thread.title || t('new_chat'); b.title = thread.project ? 'Проект: ' + thread.project : 'Общий контекст'; b.onclick = () => { activeId = thread.id; persist(); showView('chat'); closeSidebar(); syncChatUrl(thread); render(); };
      const remove = document.createElement('button'); remove.className = 'thread-delete'; remove.textContent = '×'; remove.title = 'Удалить чат'; remove.setAttribute('aria-label', 'Удалить чат');
      remove.onclick = async event => {
        event.stopPropagation();
        if (!confirm(`Удалить чат «${thread.title || t('new_chat')}» и его сообщения?`)) return;
        try {
          if (thread.conversationId) {
            try { await api('/conversations/' + encodeURIComponent(thread.conversationId), 'DELETE'); }
            catch (error) { if (error.status !== 404) throw error; }
          }
          threads = threads.filter(item => item.id !== thread.id);
          if (activeId === thread.id) activeId = threads[0]?.id || '';
          persist(); syncChatUrl(current(), true); render();
        } catch (error) { $('state').textContent = t('chat_delete_failed').replace('{error}', error.message); }
      };
      row.append(b, remove); threadsEl.append(row);
    }
  }
  // BOBOAI_MARKDOWN_V3
  function renderMarkdown(source) {
    const escape = value => String(value).replace(/[&<>"']/g, c => ({
      '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
    }[c]));

    const codeBlocks = [];
    let text = String(source ?? '').replace(/\r\n?/g, '\n');

    text = text.replace(/```([^\n`]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const index = codeBlocks.length;
      codeBlocks.push({lang: lang.trim(), code});
      return `@@BOBOAI_CODE_${index}@@`;
    });

    text = escape(text);

    text = text.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    text = text.replace(/^### (.+)$/gm, '<h3>$1</h3>');
    text = text.replace(/^## (.+)$/gm, '<h2>$1</h2>');
    text = text.replace(/^# (.+)$/gm, '<h1>$1</h1>');
    text = text.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    text = text.replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, '<em>$1</em>');
    text = text.replace(/^&gt; (.+)$/gm, '<blockquote>$1</blockquote>');
    text = text.replace(/^\s*[-*] (.+)$/gm, '<li>$1</li>');
    text = text.replace(/(<li>.*<\/li>\n?)+/g, '<ul>$&</ul>');
    text = text.replace(/\n/g, '<br>');

    for (let i = 0; i < codeBlocks.length; i++) {
      const block = codeBlocks[i];
      const html = `<div class="code-card">
        <div class="code-toolbar">
          <span>${escape(block.lang || 'CODE')}</span>
          <button type="button" class="copy-code">${t('copy')}</button>
        </div>
        <pre><code class="language-${escape(block.lang.replace(/[^a-zA-Z0-9_+-]/g, ''))}">${escape(block.code)}</code></pre>
      </div>`;
      text = text.replace(`@@BOBOAI_CODE_${i}@@`, html);
    }

    return text;
  }

  function applyCodeHighlighting(root) {
    const highlight = () => {
      if (!window.hljs) return;
      root.querySelectorAll('pre code').forEach(block => {
        if (!block.dataset.highlighted) {
          window.hljs.highlightElement(block);
        }
      });
    };

    if (window.hljs) {
      highlight();
      return;
    }

    if (!window.__boboHighlightLoading) {
      window.__boboHighlightLoading = true;
      const script = document.createElement('script');
      script.src = '/assets/boboui-lab-v2/highlight.min.js';
      script.onload = () => {
        document.querySelectorAll('.message .body').forEach(highlightRoot => {
          highlightRoot.querySelectorAll('pre code').forEach(block => {
            if (!block.dataset.highlighted) window.hljs.highlightElement(block);
          });
        });
      };
      script.onerror = () => { window.__boboHighlightLoading = false; };
      document.head.append(script);
    }
  }

  function addEditButton(actions, content) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'message-copy message-reuse';
    button.textContent = t('edit_prompt');
    button.addEventListener('click', () => {
      input.value = String(content ?? '');
      input.focus();
      input.dispatchEvent(new Event('input', {bubbles:true}));
    });
    actions.append(button);
  }

  function addCopyButton(actions, content) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'message-copy';
    button.textContent = t('copy');
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(String(content ?? ''));
        button.textContent = t('copied');
        setTimeout(() => button.textContent = t('copy'), 1500);
      } catch {
        button.textContent = t('copy_error');
      }
    });
    actions.append(button);
  }

  function addRetryButton(actions, messageIndex) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'message-copy message-retry';
    button.textContent = t('retry_answer');
    button.addEventListener('click', () => {
      const thread = current();
      const previous = thread?.messages?.[messageIndex - 1];

      if (!previous || previous.role !== 'user' || busy) return;

      input.value = String(previous.content ?? '');
      input.dispatchEvent(new Event('input', {bubbles:true}));
      send();
    });
    actions.append(button);
  }

  messagesEl.addEventListener('click', async event => {
    const button = event.target.closest('.copy-code');
    if (!button) return;
    const code = button.closest('.code-card')?.querySelector('pre code')?.textContent;
    if (code == null) return;
    try {
      await navigator.clipboard.writeText(code);
      button.textContent = t('copied');
      setTimeout(() => button.textContent = t('copy'), 1500);
    } catch {
      button.textContent = t('error');
    }
  });
  const pendingHistory = new Set();
  function render() {
    window.boboCoding?.sync();
    renderThreads(); messagesEl.replaceChildren();
    const thread = current();
    if (thread && !Array.isArray(thread.messages)) {
      const loading = document.createElement('p');
      loading.className = 'activity'; loading.textContent = t('loading_conversation'); messagesEl.append(loading);
      if (!pendingHistory.has(thread.id)) {
        pendingHistory.add(thread.id);
        api('/conversations/' + encodeURIComponent(thread.conversationId)).then(detail => {
          thread.messages = detail.messages || [];
          persist();
          if (current() === thread) render();
        }).catch(error => {
          if (error.status === 404) {
            loading.textContent = t('conversation_unavailable');
            const remove = document.createElement('button'); remove.textContent = t('remove_from_list');
            remove.onclick = () => {
              threads = threads.filter(item => item !== thread);
              if (current() === thread) activeId = '';
              persist(); syncChatUrl(null, true); render();
            };
            loading.append(' ', remove); return;
          }
          loading.textContent = t('conversation_load_error').replace('{error}', error.message);
          const retry = document.createElement('button'); retry.textContent = t('retry');
          retry.onclick = () => render(); loading.append(' ', retry);
        }).finally(() => pendingHistory.delete(thread.id));
      }
    }
    else if (thread) thread.messages.forEach((message, index) => addMessage(message.role, message.content, message.tools || [], index, message.durationMs, Boolean(message.pending)));
    else {
      const welcome = document.createElement('section'); welcome.className = 'welcome';
      welcome.innerHTML = '<div class="welcome-mark">✦</div><h1>' + t('welcome_title') + '</h1><p>' + t('welcome_desc') + '</p><div class="feature-grid"></div>';
      const grid = welcome.querySelector('.feature-grid');
      for (const [icon, title, description, prompt] of [
        ['◈',t('plan_task_title'),t('plan_task_desc'),t('plan_task_prompt')],
        ['▦',t('research_topic_title'),t('research_topic_desc'),t('research_topic_prompt')],
        ['✧',t('project_work_title'),t('project_work_desc'),t('project_work_prompt')]
      ]) {
        const button = document.createElement('button'); button.type = 'button'; button.className = 'feature-card';
        const mark = document.createElement('b'); mark.className = 'suggestion-icon';
        const paths = {
          '◈':'<path d="M5 5h14v14H5zM8 9h8M8 12h8M8 15h5"/>',
          '▦':'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
          '✧':'<path d="M3 7h7l2 2h9v10H3zM3 7V5h7l2 2"/>'
        };
        mark.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + paths[icon] + '</svg>';
        const label = document.createElement('strong'); label.textContent = title;
        const note = document.createElement('small'); note.textContent = description;
        button.append(mark, label, note); button.onclick = () => { input.value = prompt; input.focus(); input.dispatchEvent(new Event('input')); };
        grid.append(button);
      }
      messagesEl.append(welcome);
    }
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }
  function addMessage(role, content, tools = [], messageIndex = -1, durationMs = null, pending = false) {
    const row = document.createElement('article'); row.className = 'message ' + role; row.dataset.messageIndex = String(messageIndex);
    const avatar = document.createElement('div'); avatar.className = 'avatar'; avatar.textContent = role === 'user' ? 'B' : '✦';
    const body = document.createElement('div'); body.className = 'body';
    if (role === 'assistant') { body.innerHTML = renderMarkdown(content); applyCodeHighlighting(body); }
    else if (role === 'user' && window.boboComposer) window.boboComposer.renderMessage(body, content);
    else body.textContent = content;
    const actions = document.createElement('div');
    actions.className = 'message-actions';
    addCopyButton(actions, content);
    if (role === 'user') addEditButton(actions, content);
    if (role === 'assistant' && messageIndex > 0 && current()?.messages?.[messageIndex - 1]?.role === 'user') {
      addRetryButton(actions, messageIndex);
    }
    if (role === 'assistant' && content && window.boboComposer) {
      window.boboComposer.addFollowups(actions);
    }
    const author = document.createElement('div'); author.className = 'message-author';
    author.textContent = role === 'user' ? t('you') : 'BoboAI';
    row.append(avatar, author);
    if (role === 'assistant') {
      const log = window.boboWorkLog?.create((current()?.id || 'chat') + ':' + messageIndex, tools, durationMs, pending);
      if (log) row.append(log);
    }
    row.append(body, actions);
    messagesEl.append(row);
    for (const toolEvent of tools) {
      const action = toolEvent.result;
      if (action?.confirmed || action?.cancelled) {
        const completed = document.createElement('div'); completed.className = 'activity'; completed.textContent = action.confirmed ? t('action_confirmed').replace('{path}', action.path) : t('action_cancelled').replace('{path}', action.path); messagesEl.append(completed); continue;
      }
      if (!action?.confirmation_required) continue;
      const card = document.createElement('section'); card.className = 'pending-card';
      const creating = action.operation === 'create';
      const heading = document.createElement('strong'); heading.textContent = creating ? t('prepared_create') : t('prepared_edit');
      const path = document.createElement('div'); path.textContent = action.path;
      const preview = document.createElement('pre'); preview.className = 'pending-preview'; preview.textContent = t('loading_prepared_text');
      const controls = document.createElement('div'); controls.className = 'item-actions';
      const confirmButton = document.createElement('button'); confirmButton.textContent = t('confirm_write');
      const cancelButton = document.createElement('button'); cancelButton.textContent = t('cancel');
      const outcome = document.createElement('small'); outcome.textContent = t('write_after_confirmation');
      const activeThread = current();
      confirmButton.onclick = async () => {
        confirmButton.disabled = cancelButton.disabled = true;
        try {
          await api('/tools/files/confirm-edit', 'POST', {token:action.token, confirmed:true});
          action.confirmation_required = false; action.confirmed = true; outcome.textContent = creating ? t('file_created') : t('file_updated'); persist(); render();
        } catch (error) { confirmButton.disabled = cancelButton.disabled = false; outcome.textContent = t('operation_failed').replace('{error}', error.message); }
      };
      cancelButton.onclick = async () => {
        confirmButton.disabled = cancelButton.disabled = true;
        try {
          await api('/tools/files/confirm-edit', 'POST', {token:action.token, confirmed:false});
          action.confirmation_required = false; action.cancelled = true; outcome.textContent = t('edit_cancelled'); persist(); render();
        } catch (error) { confirmButton.disabled = cancelButton.disabled = false; outcome.textContent = t('operation_failed').replace('{error}', error.message); }
      };
      controls.append(confirmButton, cancelButton); card.append(heading, path, preview, controls, outcome); messagesEl.append(card);
      api('/tools/files/pending-edit/' + encodeURIComponent(action.token)).then(data => { preview.textContent = data.content; }).catch(error => { preview.textContent = t('proposal_unavailable').replace('{error}', error.message); confirmButton.disabled = cancelButton.disabled = true; });
      if (!activeThread) { confirmButton.disabled = cancelButton.disabled = true; }
    }
  }
  // UI links use the page fragment, leaving /conversations for JSON requests.
  function syncChatUrl(thread, replace = false) {
    routeGeneration++;
    const url = new URL(location.href);
    if (url.hash && !url.hash.startsWith('#chat=')) return;
    const hash = thread?.conversationId ? '#chat=' + encodeURIComponent(thread.conversationId) : '';
    if (url.hash === hash) return;
    url.hash = hash;
    history[replace ? 'replaceState' : 'pushState'](null, '', url);
  }
  let routeGeneration = 0;
  function mergeChatMessages(remote, local) {
    return (remote || []).map((message, index) => {
      const cached = Array.isArray(local) ? local[index] : null;
      if (!cached || cached.role !== message.role || cached.content !== message.content) return message;
      return {...message, tools:message.tools || cached.tools || [],
        durationMs:message.durationMs ?? cached.durationMs};
    });
  }
  async function openChatFromUrl() {
    const match = /^#chat=([a-zA-Z0-9_-]{1,100})$/.exec(location.hash);
    if (!match) return;
    const generation = ++routeGeneration, id = match[1];
    try {
      const detail = await api('/conversations/' + encodeURIComponent(id));
      if (generation !== routeGeneration) return;
      let thread = threads.find(item => item.conversationId === id);
      if (!thread) {
        thread = {id, conversationId:id, title:t('conversation'), messages:detail.messages || []};
        threads.unshift(thread);
      } else thread.messages = mergeChatMessages(detail.messages, thread.messages);
      activeId = thread.id; persist(); showView('chat'); render();
    } catch (error) {
      if (generation !== routeGeneration) return;
      showView('chat'); activeId = ''; persist(); render();
      $('state').textContent = error.status === 404
        ? t('shared_link_unavailable')
        : t('shared_link_open_error').replace('{error}', error.message);
    }
  }
  window.addEventListener('hashchange', () => {
    if (location.hash.startsWith('#chat=')) { openChatFromUrl(); return; }
    routeGeneration++;
    if (!location.hash) { activeId = ''; persist(); showView('chat'); render(); }
  });
  function newThread() { activeId = ''; persist(); showView('chat'); syncChatUrl(null); render(); closeSidebar(); input.focus(); }
  $('new-chat').onclick = newThread; $('compact-new-chat').onclick = newThread;
  function newLocalId() {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
    return `chat-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  }
  function showAuth(mode) {
    const registering = mode === 'register';
    $('login-form').hidden = registering;
    $('register-form').hidden = !registering;
    $('auth-title').textContent = t(registering ? 'register_title' : 'login_title');
    $('auth-intro').textContent = t(registering ? 'register_intro' : 'login_intro');
    $('auth-switch').hidden = registrationRequired;
    $('auth-switch').textContent = t(registering ? 'switch_to_login' : 'create_account');
    $('auth-error').textContent = '';
    if (!$('auth-dialog').open) $('auth-dialog').showModal();
  }
  document.addEventListener('boboai:language-changed', () => {
    if (currentUser) {
      $('account-role').textContent = t(
        currentUser.role === 'developer' ? 'account_role_developer' : 'account_role_user'
      );
    }
    if ($('auth-dialog').open) {
      const registering = !$('register-form').hidden;
      $('auth-title').textContent = t(registering ? 'register_title' : 'login_title');
      $('auth-intro').textContent = t(registering ? 'register_intro' : 'login_intro');
      $('auth-switch').textContent = t(registering ? 'switch_to_login' : 'create_account');
    }
  });
  async function ensureAuth() {
    if (currentUser) return;
    if (!authPromise) authPromise = (async () => {
      const response = await fetch('/auth/status', {credentials:'same-origin'});
      const data = await response.json();
      registrationRequired = Boolean(data.registration_required);
      if (data.authenticated && data.user) { setCurrentUser(data.user); return; }
      showAuth(registrationRequired ? 'register' : 'login');
      await new Promise(resolve => { authWaiter = resolve; });
    })();
    try { await authPromise; } finally { authPromise = null; }
  }
  function setCurrentUser(user) {
    currentUser = user;
    window.boboCommunity?.activate(user);
    $('project-index-panel').hidden = user?.role !== 'developer';
    $('user-label').textContent = user.name;
    $('profile-name').textContent = user.name;
    $('account-label').textContent = user.name;
    $('account-role').textContent = t(user.role === 'developer' ? 'account_role_developer' : 'account_role_user');
    $('developer-upgrade').hidden = user.role === 'developer';
  }
  async function submitAuth(event, route, fields) {
    event.preventDefault(); $('auth-error').textContent = t('checking_credentials');
    try {
      const response = await fetch(route, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify(fields)});
      const data = await response.json();
      if (!response.ok || !data.authenticated) throw new Error(data.detail || t('auth_failed'));
      setCurrentUser(data.user); $('auth-dialog').close(); $('login-form').reset(); $('register-form').reset();
      authWaiter?.(); authWaiter = null;
    } catch (error) { $('auth-error').textContent = error.message; }
  }
  $('login-form').onsubmit = event => submitAuth(event, '/auth/login', {
    name:$('login-name').value, pin:$('login-pin').value,
  });
  $('register-form').onsubmit = event => submitAuth(event, '/auth/register', {
    name:$('register-name').value, birth_date:$('register-birth').value, pin:$('register-pin').value,
    developer_code:$('register-developer-code').value,
  });
  $('auth-switch').onclick = () => showAuth($('register-form').hidden ? 'register' : 'login');
  async function api(path, method = 'GET', body) {
    await ensureAuth();
    const headers = body ? {'Content-Type':'application/json'} : {};
    const response = await fetch(path, {method, credentials:'same-origin', headers, body:body ? JSON.stringify(body) : undefined});
    const data = await response.json();
    if (response.status === 401 && path !== '/auth/login') { currentUser = null; showAuth('login'); }
    if (!response.ok) {
      const error = new Error(data.detail || data.error || `HTTP ${response.status}`);
      error.status = response.status; throw error;
    }
    return data;
  }
  $('logout').onclick = async () => {
    try { await fetch('/auth/logout', {method:'POST', credentials:'same-origin'}); } finally { location.reload(); }
  };
  $('activate-developer').onclick = async () => {
    $('developer-upgrade-note').textContent = t('developer_code_checking');
    try {
      const data = await api('/auth/developer', 'POST', {code:$('developer-upgrade-code').value});
      setCurrentUser(data.user); $('developer-upgrade-code').value = '';
      $('developer-upgrade-note').textContent = t('developer_profile_enabled');
    } catch (error) { $('developer-upgrade-note').textContent = error.message; }
  };
  function showView(name) {
    document.querySelectorAll('.view').forEach(view => view.hidden = view.id !== name + '-view');
    document.querySelectorAll('.nav-button').forEach(button => {
      const active = button.dataset.view === name;
      button.classList.toggle('active', active);
      if (active && button.closest('.workspace-nav')) button.closest('.workspace-nav').open = true;
      if (active) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    $('new-chat').hidden = false;
    $('threads').hidden = name !== 'chat';
    $('chat-project').hidden = $('chat-project').previousElementSibling.hidden = name !== 'chat';
    $('view-title').textContent = window.boboLanguage?.viewTitle(name) || name;
    if (name === 'memory') { loadMemories(); }
    if (taskMonitorTimer) { clearInterval(taskMonitorTimer); taskMonitorTimer = null; }
    if (name === 'tasks') {
      loadTasks();
      loadTaskMonitor();
      taskMonitorTimer = setInterval(() => {
        if (!document.getElementById('tasks-view').hidden) loadTaskMonitor();
      }, 5000);
    }
    if (name === 'learning') loadLearning();
    if (name === 'shared') window.boboCommunity?.load();
    window.boboDevice?.view(name);
  }
  document.addEventListener('boboai:language-changed', () => {
    if (!busy && !$('chat-view').hidden) render();
    if (!$('memory-view').hidden) loadMemories();
    if (!$('tasks-view').hidden) { loadTasks(); loadTaskMonitor(); }
    if (!$('learning-view').hidden) loadLearning();
    if ($('settings').open) loadVoiceDevices();
    if (!$('project-index-status').dataset.loaded) $('project-index-status').textContent = t('project_index_desc');
    if (!$('system-output').dataset.loaded) $('system-output').textContent = t('refresh_status_prompt');
    if (!$('audit-output').dataset.loaded) $('audit-output').textContent = t('audit_empty');
  $('voice-device-note').textContent = t('voice_device_note');
  });
  document.querySelectorAll('[data-view]').forEach(button => button.onclick = () => showView(button.dataset.view));
  $('top-profile').onclick = () => $('open-settings').click();
  function closeSidebar() {
    const wasOpen = document.body.classList.contains('sidebar-open');
    document.body.classList.remove('sidebar-open');
    $('sidebar-backdrop').hidden = true;
    $('sidebar-toggle').setAttribute('aria-expanded', 'false');
    if (wasOpen) $('sidebar-toggle').focus();
  }
  $('sidebar-toggle').setAttribute('aria-controls', 'sidebar');
  $('sidebar-toggle').setAttribute('aria-expanded', 'false');
  $('sidebar-toggle').onclick = () => {
    if (document.body.classList.contains('sidebar-open')) { closeSidebar(); return; }
    document.body.classList.add('sidebar-open');
    $('sidebar-backdrop').hidden = false;
    $('sidebar-toggle').setAttribute('aria-expanded', 'true');
    $('new-chat').focus();
  };
  $('sidebar-backdrop').onclick = closeSidebar;
  new MutationObserver(() => {
    const enabled = $('voice-toggle').getAttribute('aria-pressed') === 'true';
    document.querySelector('.voice-disclosure summary').classList.toggle('enabled', enabled);
    document.querySelector('.voice-disclosure summary').setAttribute('aria-label', enabled ? t('voice_mode_enabled') : t('voice_mode'));
  }).observe($('voice-toggle'), {attributes:true, attributeFilter:['aria-pressed']});
  document.addEventListener('keydown', event => {
    if (!document.body.classList.contains('sidebar-open')) return;
    if (event.key === 'Escape') { closeSidebar(); return; }
    if (event.key === 'Tab') {
      const controls = [...$('sidebar').querySelectorAll('button, input, a[href]')].filter(el => !el.disabled && el.getClientRects().length);
      if (!controls.length) return;
      if (event.shiftKey && document.activeElement === controls[0]) { event.preventDefault(); controls.at(-1).focus(); }
      else if (!event.shiftKey && document.activeElement === controls.at(-1)) { event.preventDefault(); controls[0].focus(); }
    }
  });
  matchMedia('(min-width: 901px)').addEventListener('change', event => { if (event.matches) closeSidebar(); });
  document.querySelectorAll('.sidebar [data-view], .sidebar #new-chat, .sidebar #open-settings').forEach(button => button.addEventListener('click', closeSidebar));
  async function loadLearning() {
    const status = $('learning-status'), list = $('learning-items');
    status.textContent = t('loading');
    try {
      const filter = $('learning-filter').value;
      const data = await api('/learning' + (filter ? '?status=' + encodeURIComponent(filter) : ''));
      list.replaceChildren();
      status.textContent = data.items.length ? t('memory_records_count').replace('{count}', data.items.length) : t('no_records');
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const meta = document.createElement('small'); meta.textContent =
          (item.kind === 'knowledge' ? t('knowledge') : t('experience')) + ' · ' +
          ({pending:t('pending_review'),accepted:t('accepted_status'),rejected:t('rejected_status')})[item.status] +
          ' · ' + item.observed_at;
        const content = document.createElement('p'); content.textContent = item.content;
        const evidence = document.createElement('details');
        const summary = document.createElement('summary'); summary.textContent = t('source_evidence');
        const ref = document.createElement('p'); ref.textContent = item.source_type === 'task'
          ? t('task') + ' ' + item.source_ref + ' · ' + item.source_title : item.source_ref;
        const quote = document.createElement('blockquote'); quote.textContent = item.evidence;
        evidence.append(summary, ref, quote); card.append(title, meta, content, evidence);
        list.append(card);
      }
    } catch (error) { status.textContent = t('loading_error').replace('{error}', error.message); }
    await loadCognitiveMemory();
  }
  async function debugCognitiveRetrieval() {
    const query = $('cognitive-query').value.trim();
    const status = $('cognitive-retrieval-status');
    const results = $('cognitive-retrieval-results');
    if (!query) { status.textContent = 'Введите поисковый запрос.'; return; }
    status.textContent = t('loading');
    results.replaceChildren();
    try {
      const project = $('cognitive-project').value.trim();
      const params = 'q=' + encodeURIComponent(query) + '&limit=10'
        + (project ? '&project=' + encodeURIComponent(project) : '');
      const data = await api('/cognitive-memory/retrieve?' + params);
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const meta = document.createElement('small');
        const score = Number(item.retrieval_score);
        meta.textContent = item.retrieval_reason + ' · score ' + (Number.isFinite(score) ? score.toFixed(3) : 'n/a')
          + (item.bm25_rank ? ' · BM25 rank ' + item.bm25_rank : '')
          + (item.dense_similarity !== null && item.dense_similarity !== undefined
            ? ' · dense cosine ' + item.dense_similarity : '')
          + ' · ' + item.kind + (item.project ? ' · ' + item.project : ' · global');
        const body = document.createElement('p'); body.textContent = item.content;
        const trace = document.createElement('small');
        const components = item.score_components || {};
        const scoreDetail = components.graph_seed_weight
          ? ' · graph weight ' + components.graph_seed_weight + ' · seed score ' + components.seed_score
          : ' · title/body hits ' + (components.title_term_hits || 0) + '/' + (components.body_term_hits || 0)
            + ' · confidence ×' + (components.confidence_multiplier || 0)
            + ' · BM25 bonus ' + (components.bm25_rank_bonus || 0);
        trace.textContent = 'Matched: ' + (Array.isArray(item.matched_terms) ? item.matched_terms.join(', ') : '')
          + scoreDetail
          + (item.via_candidate_id ? ' · via ' + item.via_candidate_id + ' (' + item.via_relation + ')' : '');
        card.append(title, meta, body, trace);
        results.append(card);
      }
      status.textContent = 'Найдено активных кандидатов: ' + data.items.length;
      if (!data.items.length) {
        const empty = document.createElement('p'); empty.textContent = 'Подходящих активных записей нет.';
        results.append(empty);
      }
    } catch (error) {
      status.textContent = t('loading_error').replace('{error}', error.message);
    }
  }
  $('cognitive-retrieve').addEventListener('click', debugCognitiveRetrieval);
  $('cognitive-query').addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); debugCognitiveRetrieval(); }
  });
  async function loadCognitiveMemory() {
    const status = $('cognitive-status');
    status.textContent = t('loading');
    try {
      const [candidateData, episodeData] = await Promise.all([
        api('/cognitive-memory/candidates?limit=100'),
        api('/cognitive-memory/episodes?limit=100')
      ]);
      const candidates = $('cognitive-candidates');
      const episodes = $('cognitive-episodes');
      candidates.replaceChildren();
      episodes.replaceChildren();
      const heading = document.createElement('h3');
      heading.textContent = 'Кандидаты знаний';
      candidates.append(heading);
      for (const item of candidateData.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const meta = document.createElement('small');
        meta.textContent = item.kind + ' · ' + item.state + ' · confidence ' + item.confidence + (item.project ? ' · project ' + item.project : ' · global');
        const body = document.createElement('p'); body.textContent = item.content;
        const provenance = document.createElement('small');
        provenance.textContent = 'Источник: ' + (item.provenance.source_ref || item.provenance.source_type || 'не указан');
        card.append(title, meta, body, provenance);
        const graphButton = document.createElement('button');
        graphButton.type = 'button';
        graphButton.textContent = 'Показать связи';
        const graphDetails = document.createElement('div');
        graphDetails.hidden = true;
        graphButton.addEventListener('click', async () => {
          if (!graphDetails.hidden) {
            graphDetails.hidden = true;
            graphButton.textContent = 'Показать связи';
            return;
          }
          graphButton.disabled = true;
          try {
            const graph = await api('/cognitive-memory/candidate-links?candidate_id=' + encodeURIComponent(item.id));
            graphDetails.replaceChildren();
            if (!graph.items.length) {
              const empty = document.createElement('small');
              empty.textContent = 'Связей пока нет.';
              graphDetails.append(empty);
            } else {
              for (const link of graph.items) {
                const line = document.createElement('p');
                const otherId = link.source_id === item.id ? link.target_id : link.source_id;
                const other = candidateData.items.find(candidate => candidate.id === otherId);
                line.textContent = link.relation + ' · ' + (other ? other.title : otherId);
                graphDetails.append(line);
              }
            }
            graphDetails.hidden = false;
            graphButton.textContent = 'Скрыть связи';
          } catch (error) {
            status.textContent = t('loading_error').replace('{error}', error.message);
          } finally {
            graphButton.disabled = false;
          }
        });
        card.append(graphButton, graphDetails);
        if (item.state === 'draft') {
          const reject = document.createElement('button');
          reject.type = 'button';
          reject.textContent = 'Отклонить';
          reject.addEventListener('click', async () => {
            reject.disabled = true;
            try {
              await api('/cognitive-memory/candidates/' + encodeURIComponent(item.id) + '/reject',
                'POST', {reason: 'Отклонено при пользовательской проверке'});
              await loadCognitiveMemory();
            } catch (error) {
              status.textContent = t('loading_error').replace('{error}', error.message);
              reject.disabled = false;
            }
          });
          card.append(reject);
        }
        const forgetCandidate = document.createElement('button');
        forgetCandidate.type = 'button';
        forgetCandidate.textContent = 'Забыть кандидат';
        forgetCandidate.addEventListener('click', async () => {
          if (!confirm('Удалить кандидата, его связи, evaluation artifacts и derived vectors? Источник не будет импортирован повторно.')) return;
          forgetCandidate.disabled = true;
          try {
            await api('/cognitive-memory/candidates/' + encodeURIComponent(item.id) + '/forget',
              'POST', {reason: 'Пользователь запросил удаление из Memory UI'});
            await loadCognitiveMemory();
          } catch (error) {
            status.textContent = t('loading_error').replace('{error}', error.message);
            forgetCandidate.disabled = false;
          }
        });
        card.append(forgetCandidate);
        candidates.append(card);
      }
      if (!candidateData.items.length) {
        const empty = document.createElement('p'); empty.textContent = 'Кандидатов пока нет.'; candidates.append(empty);
      }
      const episodeHeading = document.createElement('h3');
      episodeHeading.textContent = 'Последние эпизоды';
      episodes.append(episodeHeading);
      for (const item of episodeData.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.event_type;
        const meta = document.createElement('small');
        meta.textContent = item.occurred_at + (item.outcome ? ' · ' + item.outcome : '') + (item.links && item.links.length ? ' · links ' + item.links.length : '');
        const body = document.createElement('p');
        const payload = JSON.parse(item.payload_json);
        body.textContent = payload.title || payload.tool_name || payload.task_id || JSON.stringify(payload);
        const forget = document.createElement('button');
        forget.type = 'button';
        forget.textContent = 'Забыть эпизод';
        forget.addEventListener('click', async () => {
          if (!confirm('Удалить эпизод и его связи? Зависимые записи потребуют отдельного удаления.')) return;
          forget.disabled = true;
          try {
            await api('/cognitive-memory/episodes/' + encodeURIComponent(item.id) + '/forget',
              'POST', {reason: 'Пользователь запросил удаление из Memory UI'});
            await loadCognitiveMemory();
          } catch (error) {
            status.textContent = t('loading_error').replace('{error}', error.message);
            forget.disabled = false;
          }
        });
        card.append(title, meta, body, forget); episodes.append(card);
      }
      if (!episodeData.items.length) {
        const empty = document.createElement('p'); empty.textContent = 'Эпизодов пока нет.'; episodes.append(empty);
      }
      status.textContent = 'Черновиков: ' + candidateData.items.length + ' · эпизодов: ' + episodeData.items.length;
    } catch (error) {
      status.textContent = t('loading_error').replace('{error}', error.message);
    }
  }
  $('cognitive-refresh').onclick = loadCognitiveMemory;
  $('learning-filter').onchange = loadLearning;
  $('learning-refresh').onclick = loadLearning;
  $('project-index-refresh').onclick = async () => {
    $('project-index-status').dataset.loaded = 'true';
    const button = $('project-index-refresh'), status = $('project-index-status');
    button.disabled = true; status.textContent = t('loading_project_index');
    try {
      const result = await api('/project/index/refresh', 'POST', {});
      const base = t('files_count').replace('{count}', result.files) + ' · ' + t('chunks_count').replace('{count}', result.chunks);
      const show = s => { status.textContent = base + ' · ' + t('vector_progress').replace('{embedded}', s.embedded).replace('{total}', s.total) +
        (s.state === 'unavailable' ? ' · ' + t('embedding_model_unavailable') : ''); };
      show(result.semantic);
      for (let i=0; i<60 && ['indexing','pending'].includes(result.semantic.state); i++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        const progress = await api('/project/index/status');
        show(progress);
        if (!['indexing','pending'].includes(progress.state)) break;
      }
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  };
  const memoryKinds = {long_term:t('about_user'), project:t('project'), knowledge:t('knowledge'), experience:t('experience')};
  let memoryRequest = 0;
  async function loadMemories(query = $('memory-search').value) {
    const request = ++memoryRequest;
    $('memory-error').textContent = '';
    $('memory-count').textContent = t('loading_records');
    try {
      const kind = $('memory-filter').value;
      const data = await api('/memory?q=' + encodeURIComponent(query) + '&limit=100' + (kind ? '&kind=' + encodeURIComponent(kind) : '') + ($('memory-archived').checked ? '&archived=1' : ''));
      if (request !== memoryRequest) return;
      $('memory-count').textContent = data.items.length ? t('shown_records_count').replace('{count}', data.items.length) : t('no_records_found');
      $('memory-items').replaceChildren();
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title + ' · ' + (memoryKinds[item.kind] || item.kind);
        const content = document.createElement('p'); content.textContent = item.content;
        const source = document.createElement('small'); const locale = document.documentElement.lang || undefined;
        source.textContent = t('source_label').replace('{source}', item.source || t('not_specified')) + (item.project ? ' · ' + t('project_label').replace('{project}', item.project) : '') + ' · ' + t('updated') + ': ' + new Date(item.updated_at).toLocaleString(locale);
        if (item.archived_at) source.textContent += ' · ' + t('archived_label');
        card.append(title, content, source); $('memory-items').append(card);
      }
    } catch (error) { if (request === memoryRequest) { $('memory-count').textContent = ''; $('memory-error').textContent = error.message; } }
  }
  $('memory-filter').onchange = () => loadMemories();
  $('memory-archived').onchange = () => loadMemories();
  $('memory-search').oninput = () => { clearTimeout(window.memorySearchTimer); window.memorySearchTimer = setTimeout(() => loadMemories(), 250); };
  async function loadTasks() {
    try {
      const data = await api('/tasks?limit=100'); $('task-items').replaceChildren();
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const description = document.createElement('p'); description.textContent = item.description || t('no_description');
        const source = document.createElement('small');
        const taskStatus = ({pending:t('step_pending'), running:t('task_running'), blocked:t('task_blocked'), completed:t('task_completed')})[item.status] || item.status;
        source.textContent = `${t('task_status')}: ${taskStatus}${item.project ? ' · ' + t('project') + ': ' + item.project : ''}`;
        const actions = document.createElement('div'); actions.className = 'item-actions';
        const status = document.createElement('button');
        status.textContent = item.status === 'completed' ? t('return_pending') : t('mark_completed');
        status.onclick = async () => {
          try {
            await api('/tasks/' + encodeURIComponent(item.id), 'PATCH',
              {status:item.status === 'completed' ? 'pending' : 'completed'});
            await loadTasks();
          } catch (error) { $('task-error').textContent = error.message; }
        };
        const remove = document.createElement('button'); remove.textContent = t('delete');
        remove.onclick = async () => {
          const prompt = t('confirm_delete_task').replace('{title}', item.title);
          if (!confirm(prompt)) return;
          try { await api('/tasks/' + encodeURIComponent(item.id), 'DELETE'); await loadTasks(); }
          catch (error) { $('task-error').textContent = error.message; }
        };
        const detailPanel = document.createElement('details'); detailPanel.className = 'create-disclosure task-evidence-details';
        const detailTitle = document.createElement('summary'); detailTitle.textContent = t('task_evidence_title');
        const detailContent = document.createElement('div'); detailContent.className = 'task-evidence-content';
        detailPanel.append(detailTitle, detailContent);
        detailPanel.addEventListener('toggle', async () => {
          if (!detailPanel.open || detailPanel.dataset.loaded === 'true') return;
          detailContent.replaceChildren();
          const loading = document.createElement('p'); loading.textContent = t('task_evidence_loading');
          detailContent.append(loading);
          try {
            const base = '/tasks/' + encodeURIComponent(item.id);
            const [stepsData, evidenceData, artifactsData, resultsData] = await Promise.all([
              api(base + '/steps'), api(base + '/evidence'),
              api(base + '/artifacts'), api(base + '/results')
            ]);
            detailContent.replaceChildren();
            const results = resultsData.items || [];
            for (const step of stepsData.items || []) {
              const section = document.createElement('section'); section.className = 'task-evidence-step';
              const heading = document.createElement('strong');
              let stepDetails = null;
              try { stepDetails = JSON.parse(step.instruction); } catch { /* Legacy plain-text step. */ }
              heading.textContent = t('task_step') + ' ' + (step.position + 1) + ' · ' +
                (t('task_step_' + step.status) || step.status);
              const instruction = document.createElement('p');
              instruction.textContent = stepDetails?.instruction || step.instruction;
              section.append(heading, instruction);
              const result = results.find(entry => entry.result.step_position === step.position);
              if (result) {
                const summary = document.createElement('p');
                summary.textContent = result.result.agent_id + ': ' + result.result.summary;
                section.append(summary);
              } else if (typeof step.result === 'string' && step.result) {
                let checkpoint = null;
                try { checkpoint = JSON.parse(step.result); } catch { /* Legacy plain-text checkpoint. */ }
                if (checkpoint?.reply) {
                  const replyLabel = document.createElement('strong'); replyLabel.textContent = t('task_agent_reply');
                  const reply = document.createElement('p'); reply.textContent = checkpoint.reply;
                  section.append(replyLabel, reply);
                }
                if (Array.isArray(checkpoint?.tool_events) && checkpoint.tool_events.length) {
                  const activityLabel = document.createElement('strong'); activityLabel.textContent = t('task_tool_activity');
                  const activity = document.createElement('ul');
                  for (const event of checkpoint.tool_events) {
                    const row = document.createElement('li');
                    row.textContent = [event.tool, event.status, event.error, event.result_summary].filter(Boolean).join(' · ');
                    activity.append(row);
                  }
                  section.append(activityLabel, activity);
                }
              }
              const evidence = (evidenceData.items || []).filter(entry => entry.evidence.step_position === step.position);
              if (evidence.length) {
                const evidenceTitle = document.createElement('strong'); evidenceTitle.textContent = t('task_evidence_sources');
                const list = document.createElement('ul');
                for (const entry of evidence) {
                  const row = document.createElement('li'), ref = entry.evidence;
                  if (ref.kind === 'url' && /^https?:\/\//i.test(ref.uri)) {
                    const link = document.createElement('a'); link.href = ref.uri;
                    link.target = '_blank'; link.rel = 'noopener noreferrer';
                    link.textContent = ref.title || ref.uri; row.append(link);
                  } else row.textContent = ref.title || ref.uri;
                  if (ref.content_hash) {
                    const hash = document.createElement('small'); hash.textContent = ' · SHA-256 ' + ref.content_hash.slice(0, 12);
                    row.append(hash);
                  }
                  list.append(row);
                }
                section.append(evidenceTitle, list);
              }
              const artifacts = (artifactsData.items || []).filter(entry => entry.artifact.step_position === step.position);
              if (artifacts.length) {
                const artifactTitle = document.createElement('strong'); artifactTitle.textContent = t('task_artifacts');
                const list = document.createElement('ul');
                for (const entry of artifacts) {
                  const row = document.createElement('li'), link = document.createElement('a');
                  link.href = base + '/artifacts/' + encodeURIComponent(entry.id);
                  link.textContent = t(entry.artifact.kind === 'test_report' ? 'task_test_report' : entry.artifact.kind === 'review_report' ? 'task_review_report' : entry.artifact.kind === 'diff' ? 'task_diff' : 'task_download') + ' (' + entry.artifact.size_bytes + ' ' + t('bytes') + ')';
                  row.append(link); list.append(row);
                }
                section.append(artifactTitle, list);
              }
              detailContent.append(section);
            }
            if (!stepsData.items?.length) {
              const empty = document.createElement('p'); empty.textContent = t('task_no_steps');
              detailContent.append(empty);
            }
            detailPanel.dataset.loaded = 'true';
          } catch (error) {
            detailContent.replaceChildren();
            const message = document.createElement('p'); message.className = 'panel-error';
            message.textContent = t('task_evidence_error') + ': ' + error.message;
            detailContent.append(message);
          }
        });
        actions.append(status, remove); card.append(title, description, source, actions, detailPanel); $('task-items').append(card);
      }
    } catch (error) { $('task-error').textContent = error.message; }
  }

  async function loadTaskMonitor() {
    const request = ++taskMonitorRequest;
    const statusNode = $('task-monitor-status'), itemsNode = $('task-monitor-items');

    statusNode.textContent = t('task_monitor_loading');
    try {
      const data = await api('/tasks?limit=100');
      const active = data.items.filter(item => ['running', 'blocked'].includes(item.status));
      const snapshots = await Promise.all(active.map(async item => {
        const taskPath = '/tasks/' + encodeURIComponent(item.id);
        const [leaseData, stepData] = await Promise.all([
          api(taskPath + '/lease'), api(taskPath + '/steps')
        ]);
        return {item, lease:leaseData.lease, steps:stepData.items};
      }));
      if (request !== taskMonitorRequest) return;
      itemsNode.replaceChildren();
      if (!snapshots.length) {
        const empty = document.createElement('p');
        empty.className = 'task-monitor-empty';
        empty.textContent = t('task_monitor_empty');
        itemsNode.append(empty);
      }
      for (const snapshot of snapshots) {
        const {item, lease, steps} = snapshot;
        const card = document.createElement('article'); card.className = 'task-monitor-card';
        const heading = document.createElement('div'); heading.className = 'task-monitor-card-heading';
        const title = document.createElement('strong'); title.textContent = item.title;
        const badge = document.createElement('span');
        badge.className = 'task-monitor-state ' + (item.status === 'running' ? 'is-running' : 'is-blocked');
        badge.textContent = item.status === 'running' ? t('task_running') : t('task_blocked');
        heading.append(title, badge);
        const completed = steps.filter(step => step.status === 'completed').length;
        const progress = document.createElement('p'); progress.className = 'task-monitor-progress';
        progress.textContent = t('task_progress')
          .replace('{completed}', String(completed)).replace('{total}', String(steps.length));
        const leaseInfo = document.createElement('p'); leaseInfo.className = 'task-monitor-lease';
        if (lease?.expired) {
          leaseInfo.textContent = t('lease_expired');
        } else if (lease) {
          const locale = document.documentElement.lang || undefined;
          const heartbeat = new Date(lease.heartbeat_at * 1000).toLocaleString(locale);
          const expires = new Date(lease.expires_at * 1000).toLocaleString(locale);
          leaseInfo.textContent = `${t('agent')}: ${lease.agent_id} · ${t('heartbeat')}: ${heartbeat} · ${t('expires')}: ${expires}`;
        } else {
          leaseInfo.textContent = t('lease_missing');
        }
        card.append(heading, progress, leaseInfo);
        if (steps.length) {
          const list = document.createElement('ol'); list.className = 'task-monitor-steps';
          for (const step of steps) {
            const row = document.createElement('li');
            const state = document.createElement('span'); state.className = 'task-monitor-step-state';
            state.textContent = ({pending:t('step_pending'), running:t('step_running'), completed:t('step_completed'), blocked:t('step_blocked')})[step.status] || step.status;
            const instruction = document.createElement('span');
            let stepDetails = null;
            try { stepDetails = JSON.parse(step.instruction); } catch { /* Legacy plain-text step. */ }
            const kind = stepDetails && typeof stepDetails.kind === 'string' ? stepDetails.kind : '';
            const text = stepDetails && typeof stepDetails.instruction === 'string'
              ? stepDetails.instruction : step.instruction;
            instruction.textContent = (kind ? t('kind_' + kind) + ': ' : '') + text;
            row.append(state, instruction); list.append(row);
          }
          card.append(list);
        } else {
          const note = document.createElement('p'); note.className = 'task-monitor-empty';
          note.textContent = t('no_steps');
          card.append(note);
        }
        itemsNode.append(card);
      }
      const locale = document.documentElement.lang || undefined;
      statusNode.textContent = `${t('updated')}: ${new Date().toLocaleTimeString(locale)} · ${t('auto_refresh')}`;
    } catch (error) {
      if (request !== taskMonitorRequest) return;
      statusNode.textContent = t('task_monitor_error') + ': ' + error.message;
    }
  }
  $('task-monitor-refresh').onclick = () => loadTaskMonitor();
  $('task-form').onsubmit = async event => {
    event.preventDefault(); $('task-error').textContent = '';
    try { await api('/tasks', 'POST', {title:$('task-title').value.trim(), description:$('task-description').value.trim(), project:$('task-project').value.trim() || null}); event.target.reset(); await loadTasks(); } catch (error) { $('task-error').textContent = error.message; }
  };
  $('research-form').onsubmit = async event => {
    event.preventDefault(); $('research-error').textContent = t('research_searching'); $('research-items').replaceChildren();
    try {
      const data = await api('/research', 'POST', {query:$('research-query').value.trim()});
      $('research-error').textContent = data.items.length ? t('research_sources_pages').replace('{items}', data.items.length).replace('{pages}', data.pages.length) : t('no_sources');
      for (const item of data.items) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = item.title;
        const snippet = document.createElement('p'); snippet.textContent = item.snippet || t('search_no_snippet');
        const link = document.createElement('a'); link.href = item.url; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = item.url; link.style.color = '#9cc7ff';
        card.append(title, snippet, link); $('research-items').append(card);
      }
      for (const page of data.pages) {
        const card = document.createElement('article'); card.className = 'panel-item';
        const title = document.createElement('strong'); title.textContent = t('research_page_read').replace('{title}', page.title);
        const content = document.createElement('p'); content.textContent = page.content;
        const time = document.createElement('small'); time.textContent = t('retrieved_at').replace('{date}', page.retrieved_at);
        card.append(title, content, time); $('research-items').append(card);
      }
    } catch (error) { $('research-error').textContent = t('research_failed').replace('{error}', error.message); }
  };
  $('open-settings').onclick = () => $('settings').showModal();
  $('close-settings').onclick = () => $('settings').close();
  $('enter-send').onchange = () => {};
  async function loadVoiceDevices() {
    const select = $('voice-device'); select.replaceChildren();
    try {
      const data = await api('/voice/devices');
      for (const device of data.items) { const option = document.createElement('option'); option.value = device.index; option.textContent = `${device.index}: ${device.name}${device.default ? ' · ' + t('system_default_option') : ''}`; select.append(option); }
      if (data.selected_index !== null && data.selected_index !== undefined) select.value = data.selected_index;
      $('voice-device-note').textContent = data.items.length ? t('voice_device_note') : t('no_microphones');
    } catch (error) { $('voice-device-note').textContent = t('devices_unavailable').replace('{error}', error.message); }
  }
  $('open-settings').addEventListener('click', loadVoiceDevices);
  $('save-voice-device').onclick = async () => {
    try { const result = await api('/voice/device', 'POST', {index:Number($('voice-device').value)}); $('voice-device-note').textContent = t('device_saved').replace('{index}', result.index).replace('{selected}', result.selected); }
    catch (error) { $('voice-device-note').textContent = t('device_save_failed').replace('{error}', error.message); }
  };
  $('refresh-status').onclick = async () => {
    $('system-output').dataset.loaded = 'true';
    $('system-output').textContent = t('checking');
    try {
      const [health, system, boboai] = await Promise.all([api('/health'), api('/tools/system/status'), api('/tools/health')]);
      $('model-name').textContent = `${health.model || t('model_unknown')} · ${health.ollama ? t('ollama_available') : t('ollama_unavailable_status')}`;
      $('system-output').textContent = JSON.stringify({computer: system, boboai}, null, 2);
    } catch (error) { $('system-output').textContent = t('check_failed').replace('{error}', error.message); }
  };
  $('refresh-audit').onclick = async () => {
    $('audit-output').dataset.loaded = 'true';
    $('audit-output').textContent = t('loading_audit');
    try {
      const data = await api('/audit?limit=30');
      $('audit-output').textContent = data.items.length ? data.items.map(item => `${item.created_at} · ${item.tool_name} · ${item.status} · поля: ${item.argument_keys.join(', ') || t('no')}${item.status === 'failed' ? ' · ' + item.summary : ''}`).join('\n') : t('no_audit_records');
    } catch (error) { $('audit-output').textContent = t('audit_unavailable').replace('{error}', error.message); }
  };
  async function send() {
    const text = window.boboComposer?.message(input.value.trim()) ?? input.value.trim(); if (!text || busy) return;
    let thread = current();
    if (thread && !Array.isArray(thread.messages)) {
      $('state').textContent = t('wait_conversation');
      return;
    }
    if (!thread) { thread = {id:newLocalId(), title:text.slice(0,52), project:projectInput.value.trim(), messages:[]}; threads.unshift(thread); activeId = thread.id; window.boboCoding?.adopt(thread); }
    thread.messages.push({role:'user', content:text}); thread.updatedAt = new Date().toISOString();
    window.boboComposer?.reset();
    input.value = ''; input.style.height = '26px'; busy = true; $('send').hidden = true; $('stop-chat').hidden = false;
    const started = performance.now();
    const answer = {role:'assistant', content:'', tools:[], durationMs:0, pending:true}; thread.messages.push(answer);
    const answerIndex = thread.messages.length - 1;
    render(); $('state').textContent = t('processing_request');
    window.boboVoice?.begin();
    const controller = new AbortController();
    window.boboCancelChat = () => controller.abort();
    const updateLog = () => {
      if (current() !== thread) return;
      const log = messagesEl.querySelector(`.message.assistant[data-message-index="${answerIndex}"] .work-log`);
      window.boboWorkLog?.update(log, answer.tools, performance.now() - started, true, answer.stage);
    };
    const clock = setInterval(updateLog, 1000);
    let frame = 0, lastPaint = 0;
    const refresh = () => {
      if (frame) return;
      frame = requestAnimationFrame(function paint() {
        if (performance.now() - lastPaint < 80) { frame = requestAnimationFrame(paint); return; }
        lastPaint = performance.now(); frame = 0;
        if (current() !== thread) return;
        const body = messagesEl.querySelector('.message.assistant:last-of-type .body') || [...messagesEl.querySelectorAll('.message.assistant .body')].at(-1);
        if (body) {
          const pinned = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 100;
          body.innerHTML = renderMarkdown(answer.content);
          if (pinned) messagesEl.scrollTop = messagesEl.scrollHeight;
        }
      });
    };
    try {
      await ensureAuth();
      const response = await fetch('/chat', {method:'POST', credentials:'same-origin',
        signal:controller.signal, headers:{'Content-Type':'application/json', 'Accept':'application/x-ndjson'},
        body:JSON.stringify({message:text, conversation_id:thread.conversationId || undefined,
          project:thread.project || undefined, coding:window.boboCoding?.options(thread),
          device_language:window.boboLanguage?.deviceLanguage() || navigator.language || 'en',
          device_languages:window.boboLanguage?.deviceLanguages?.() || navigator.languages || [navigator.language || 'en']})});
      if (!response.ok) {
        const data = await response.json();
        throw new Error(response.status === 404 && data.error === 'conversation_not_found'
          ? t('conversation_unavailable')
          : data.detail || data.error || 'HTTP ' + response.status);
      }
      const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = ''; let done = false;
      const consume = line => {
        if (!line.trim()) return;
        const event = JSON.parse(line);
        if (event.type === 'status') {
          answer.stage = event.text;
          $('state').textContent = event.text;
          updateLog();
        }
        if (event.type === 'token') { answer.stage = t('receiving_response'); window.boboVoice?.push(event.text); answer.content += event.text; $('state').textContent = t('responding'); refresh(); }
        if (event.type === 'tool') { answer.tools.push(event.event); updateLog(); refresh(); }
        if (event.type === 'error') throw new Error(event.error);
        if (event.type === 'done') { window.boboVoice?.finish(); done = true; answer.content = event.reply || answer.content; answer.tools = event.tool_events || []; thread.conversationId = event.conversation_id; if (current() === thread) syncChatUrl(thread, true); }
      };
      while (true) {
        const part = await reader.read();
        buffer += decoder.decode(part.value || new Uint8Array(), {stream:!part.done});
        const lines = buffer.split('\n'); buffer = lines.pop();
        for (const line of lines) consume(line);
        if (part.done) break;
      }
      if (buffer) consume(buffer);
      if (!done) throw new Error(t('response_interrupted'));
    } catch (error) {
      window.boboVoice?.cancel();
      if (error.name !== 'AbortError') answer.content += (answer.content ? '\n\n' : '') + t('operation_failed').replace('{error}', error.message);
    } finally {
      window.boboCancelChat = null;
      clearInterval(clock); answer.durationMs = performance.now() - started; answer.pending = false;
      if (frame) cancelAnimationFrame(frame);
      busy = false; persist(); render(); $('send').hidden = false; $('stop-chat').hidden = true; $('state').textContent = ''; if (!$('chat-view').hidden) input.focus();
    }
  }
  for (const form of document.querySelectorAll('.create-disclosure form')) {
    form.addEventListener('reset', () => { form.closest('details').open = false; });
  }
  $('stop-chat').onclick = () => window.boboCancelChat?.();
  $('composer').addEventListener('submit', event => { event.preventDefault(); send(); });
  input.addEventListener('input', () => { input.style.height = '26px'; input.style.height = Math.min(input.scrollHeight, 200) + 'px'; });
  input.addEventListener('keydown', event => { if ($('enter-send').checked && event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(); } });
  window.boboCoding?.bind(current, persist);
  showView('chat'); render();
  async function loadRemoteHistory() {
    try {
      const data = await api('/conversations?limit=100');
      for (const item of data.items || []) {
        const existing = threads.find(thread => thread.conversationId === item.id);
        if (existing) {
          if ((existing.title === 'Диалог' || existing.title === t('conversation')) && item.title) existing.title = item.title;
          continue;
        }
        threads.push({id:item.id, conversationId:item.id, title:item.title || t('new_chat'), updatedAt:item.updated_at || '', messages:null});
      }
      threads.sort((a, b) => (b.updatedAt || '').localeCompare(a.updatedAt || ''));
      if (!current() && threads.length && !location.hash.startsWith('#chat=')) activeId = threads[0].id;
      persist(); render();
    } catch { /* Existing local history remains available while the API is offline. */ }
  }
  (async () => {
    try {
      await ensureAuth();
      if (location.hash.startsWith('#chat=')) await openChatFromUrl();
      const [, data] = await Promise.all([loadRemoteHistory(), api('/health')]); $('connection').textContent = t('local_model_connected'); $('model-name').textContent = data.model || t('model_unknown');
    } catch (error) { $('connection').textContent = error.message === 'Подключение отменено.' ? t('connection_failed') : t('api_unavailable'); }
  })();
})();
