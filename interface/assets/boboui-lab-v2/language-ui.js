(() => {
  const catalogs = {
    ru: {
      app_title:'BoboAI — чат', settings_saved:'Личные настройки сохранены.', page_device:'Характеристики устройства',
      chat:'Чат', memory:'Память', shared:'Общие знания', tasks:'Задачи',
      research:'Исследовать', learning:'Обучение', vision:'Зрение', device:'Устройство',
      workspace:'Рабочее пространство', new_chat:'＋ Новый чат', settings:'⚙ Настройки',
      settings_title:'Настройки BoboAI', close:'Закрыть', account:'Учётная запись',
      logout:'Выйти', language_section:'Язык и локализация',
      language_label:'Язык интерфейса, ответов и обращений',
      language_device:'Автоматически — язык устройства',
      language_ru:'Русский', language_en:'English', language_ka:'ქართული',
      language_note:'При автоматическом выборе BoboAI использует язык браузера/устройства. Выбор хранится в вашем профиле на сервере и не зависит от кеша сайта.',
      appearance:'Внешний вид', theme_label:'Тема', accent_label:'Акцент', density_label:'Плотность', dark:'Тёмная', light:'Светлая', system:'Системная', blue:'Голубой', violet:'Фиолетовый', green:'Зелёный', comfortable:'Обычная', compact:'Компактная', shared_context:'Использовать общие публикации в ответах', show_author:'Предлагать имя профиля при публикации', shared_note:'Импорт создаёт личную копию. Удаление публикации не удаляет импортированные копии.', personal_note:'Личные чаты автоматически не публикуются. Перед публикацией можно изменить текст и подпись.', dev_code:'Код разработчика', activate_developer:'Включить профиль разработчика', dialogue:'Диалог и ответы', privacy:'Конфиденциальность и общие знания',
      answer_detail:'Подробность ответов', model:'Модель', refresh:'Обновить состояние',
      input_device:'Устройство ввода', save_microphone:'Сохранить микрофон',
      voice_input:'Голос и ввод', read_aloud:'Озвучивать ответы в голосовом режиме',
      enter_send:'Отправлять по Enter', save_preferences:'Сохранить личные настройки',
      task_evidence_title:'Этапы, доказательства и результаты', task_evidence_loading:'Загружаю проверяемые результаты…',
      task_step:'Шаг', task_step_pending:'Ожидает', task_step_running:'Выполняется',
      task_step_completed:'Завершён', task_step_blocked:'Требует проверки',
      task_evidence_sources:'Источники и доказательства', task_artifacts:'Артефакты',
      task_download:'Скачать результат', task_test_report:'Отчёт проверки', task_review_report:'Отчёт независимой проверки', task_diff:'Git diff', bytes:'байт', task_no_steps:'Для этой задачи пока нет сохранённых шагов.',
      task_evidence_error:'Не удалось загрузить доказательства', task_agent_reply:'Ответ агента', task_tool_activity:'Вызовы инструментов', checking_model:'Проверяю модель…', model_installed:'установлена', model_missing:'не установлена. Выполните ollama pull', ollama_unavailable:'Ollama недоступна', reviewer_model:'Модель независимой проверки', docs_not_installed:'Справочники ещё не установлены',
      message_placeholder:'Напишите сообщение BoboAI', task_monitor_title:'Инженерные процессы',
      task_monitor_refresh:'Обновить', task_monitor_loading:'Обновляю состояние инженерных задач…',
      task_monitor_empty:'Нет активных или заблокированных инженерных задач.',
      task_running:'Выполняется', task_blocked:'Заблокирована', task_steps:'Шаги',
      task_completed:'завершено', lease_expired:'Аренда истекла — задаче требуется проверка перед повторным запуском.',
      lease_missing:'Активная аренда не найдена. Проверьте состояние задачи перед продолжением.',
      no_steps:'Сохранённые шаги плана отсутствуют.', step_pending:'Ожидает',
      step_running:'Выполняется', step_completed:'Готово', step_blocked:'Требует проверки',
      agent:'Агент', heartbeat:'Heartbeat', expires:'Истекает',
      updated:'Обновлено', auto_refresh:'автообновление каждые 5 секунд',
      title_tasks:'Задачи', title_chat:'Чат', title_memory:'Память',
      title_shared:'Общие знания', title_research:'Исследование',
      title_device:'Устройство', title_learning:'Обучение', title_vision:'Зрение'
    },
    en: {
      app_title:'BoboAI — chat', settings_saved:'Personal settings saved.', page_device:'Device specifications',
      chat:'Chat', memory:'Memory', shared:'Shared knowledge', tasks:'Tasks',
      research:'Research', learning:'Learning', vision:'Vision', device:'Device',
      workspace:'Workspace', new_chat:'＋ New chat', settings:'⚙ Settings',
      settings_title:'BoboAI settings', close:'Close', account:'Account',
      logout:'Log out', language_section:'Language and localization',
      language_label:'Language for interface, replies and greetings',
      language_device:'Automatic — use device language',
      language_ru:'Russian', language_en:'English', language_ka:'Georgian',
      language_note:'Automatic mode follows your browser/device language. Your choice is stored in your server-side profile and survives website cache clearing.',
      appearance:'Appearance', theme_label:'Theme', accent_label:'Accent', density_label:'Density', dark:'Dark', light:'Light', system:'System', blue:'Blue', violet:'Violet', green:'Green', comfortable:'Comfortable', compact:'Compact', shared_context:'Use shared publications in replies', show_author:'Suggest your profile name when publishing', shared_note:'Import creates a personal copy. Removing a publication does not remove imported copies.', personal_note:'Private chats are never published automatically. You can edit the text and attribution before publishing.', dev_code:'Developer code', activate_developer:'Enable developer profile', dialogue:'Conversation and replies', privacy:'Privacy and shared knowledge',
      answer_detail:'Answer detail', model:'Model', refresh:'Refresh status',
      input_device:'Input device', save_microphone:'Save microphone',
      voice_input:'Voice and input', read_aloud:'Read replies aloud in voice mode',
      enter_send:'Send with Enter', save_preferences:'Save personal settings',
      task_evidence_title:'Steps, evidence and results', task_evidence_loading:'Loading verifiable results…',
      task_step:'Step', task_step_pending:'Pending', task_step_running:'Running',
      task_step_completed:'Completed', task_step_blocked:'Needs review',
      task_evidence_sources:'Sources and evidence', task_artifacts:'Artifacts',
      task_download:'Download result', task_test_report:'Verification report', task_review_report:'Independent review report', task_diff:'Git diff', bytes:'bytes', task_no_steps:'No saved steps for this task yet.',
      task_evidence_error:'Could not load task evidence', task_agent_reply:'Agent response', task_tool_activity:'Tool activity', checking_model:'Checking model…', model_installed:'installed', model_missing:'not installed. Run ollama pull', ollama_unavailable:'Ollama unavailable', reviewer_model:'Independent reviewer model', docs_not_installed:'Reference packs are not installed',
      message_placeholder:'Write a message to BoboAI', task_monitor_title:'Engineering tasks',
      task_monitor_refresh:'Refresh', task_monitor_loading:'Refreshing engineering task status…',
      task_monitor_empty:'No running or blocked engineering tasks.',
      task_running:'Running', task_blocked:'Blocked', task_steps:'Steps',
      task_completed:'completed', lease_expired:'Lease expired — review this task before running it again.',
      lease_missing:'No active lease found. Review the task before continuing.',
      no_steps:'No saved plan steps.', step_pending:'Pending',
      step_running:'Running', step_completed:'Done', step_blocked:'Needs review',
      agent:'Agent', heartbeat:'Heartbeat', expires:'Expires',
      updated:'Updated', auto_refresh:'auto-refresh every 5 seconds',
      title_tasks:'Tasks', title_chat:'Chat', title_memory:'Memory',
      title_shared:'Shared knowledge', title_research:'Research',
      title_device:'Device', title_learning:'Learning', title_vision:'Vision'
    },
    ka: {
      app_title:'BoboAI — ჩატი', settings_saved:'პირადი პარამეტრები შენახულია.', page_device:'მოწყობილობის მახასიათებლები',
      chat:'ჩატი', memory:'მეხსიერება', shared:'საერთო ცოდნა', tasks:'ამოცანები',
      research:'კვლევა', learning:'სწავლა', vision:'ხედვა', device:'მოწყობილობა',
      workspace:'სამუშაო სივრცე', new_chat:'＋ ახალი ჩატი', settings:'⚙ პარამეტრები',
      settings_title:'BoboAI-ის პარამეტრები', close:'დახურვა', account:'ანგარიში',
      logout:'გასვლა', language_section:'ენა და ლოკალიზაცია',
      language_label:'ინტერფეისის, პასუხებისა და მიმართვის ენა',
      language_device:'ავტომატურად — მოწყობილობის ენა',
      language_ru:'რუსული', language_en:'ინგლისური', language_ka:'ქართული',
      language_note:'ავტომატურ რეჟიმში გამოიყენება ბრაუზერის/მოწყობილობის ენა. არჩევანი ინახება თქვენს სერვერულ პროფილში და არ იშლება საიტის ქეშის გასუფთავებისას.',
      appearance:'გარეგნობა', theme_label:'თემა', accent_label:'აქცენტი', density_label:'სიმჭიდროვე', dark:'მუქი', light:'ღია', system:'სისტემური', blue:'ლურჯი', violet:'იისფერი', green:'მწვანე', comfortable:'ჩვეულებრივი', compact:'კომპაქტური', shared_context:'საერთო პუბლიკაციების გამოყენება პასუხებში', show_author:'პუბლიკაციისას პროფილის სახელის შეთავაზება', shared_note:'იმპორტი ქმნის პირად ასლს. პუბლიკაციის წაშლა იმპორტირებულ ასლებს არ შლის.', personal_note:'პირადი ჩატები ავტომატურად არ ქვეყნდება. გამოქვეყნებამდე ტექსტისა და ავტორის შეცვლა შეგიძლიათ.', dev_code:'დეველოპერის კოდი', activate_developer:'დეველოპერის პროფილის ჩართვა', dialogue:'დიალოგი და პასუხები', privacy:'კონფიდენციალურობა და საერთო ცოდნა',
      answer_detail:'პასუხების დეტალურობა', model:'მოდელი', refresh:'მდგომარეობის განახლება',
      input_device:'შეყვანის მოწყობილობა', save_microphone:'მიკროფონის შენახვა',
      voice_input:'ხმა და შეყვანა', read_aloud:'პასუხების გახმოვანება ხმოვან რეჟიმში',
      enter_send:'Enter-ით გაგზავნა', save_preferences:'პირადი პარამეტრების შენახვა',
      task_evidence_title:'ნაბიჯები, მტკიცებულებები და შედეგები', task_evidence_loading:'შემოწმებადი შედეგების ჩატვირთვა…',
      task_step:'ნაბიჯი', task_step_pending:'ელოდება', task_step_running:'მიმდინარეობს',
      task_step_completed:'დასრულებულია', task_step_blocked:'შემოწმებას საჭიროებს',
      task_evidence_sources:'წყაროები და მტკიცებულებები', task_artifacts:'არტეფაქტები',
      task_download:'შედეგის ჩამოტვირთვა', task_test_report:'შემოწმების ანგარიში', task_review_report:'დამოუკიდებელი შემოწმების ანგარიში', task_diff:'Git diff', bytes:'ბაიტი', task_no_steps:'ამ ამოცანისთვის შენახული ნაბიჯები ჯერ არ არის.',
      task_evidence_error:'მტკიცებულებების ჩატვირთვა ვერ მოხერხდა', task_agent_reply:'აგენტის პასუხი', task_tool_activity:'ინსტრუმენტების მოქმედებები', checking_model:'მოდელის შემოწმება…', model_installed:'დაყენებულია', model_missing:'არ არის დაყენებული. გაუშვით ollama pull', ollama_unavailable:'Ollama მიუწვდომელია', reviewer_model:'დამოუკიდებელი შემმოწმებლის მოდელი', docs_not_installed:'საცნობარო პაკეტები დაყენებული არ არის',
      message_placeholder:'მისწერეთ BoboAI-ს', task_monitor_title:'საინჟინრო ამოცანები',
      task_monitor_refresh:'განახლება', task_monitor_loading:'საინჟინრო ამოცანების მდგომარეობის განახლება…',
      task_monitor_empty:'აქტიური ან დაბლოკილი საინჟინრო ამოცანები არ არის.',
      task_running:'მიმდინარეობს', task_blocked:'დაბლოკილია', task_steps:'ნაბიჯები',
      task_completed:'დასრულებულია', lease_expired:'იჯარის ვადა ამოიწურა — ხელახლა გაშვებამდე საჭიროა შემოწმება.',
      lease_missing:'აქტიური იჯარა ვერ მოიძებნა. გაგრძელებამდე შეამოწმეთ ამოცანა.',
      no_steps:'გეგმის შენახული ნაბიჯები არ არის.', step_pending:'ელოდება',
      step_running:'მიმდინარეობს', step_completed:'მზადაა', step_blocked:'შემოწმებას საჭიროებს',
      agent:'აგენტის ID', heartbeat:'Heartbeat', expires:'იწურება',
      updated:'განახლდა', auto_refresh:'ავტომატური განახლება ყოველ 5 წამში',
      title_tasks:'ამოცანები', title_chat:'ჩატი', title_memory:'მეხსიერება',
      title_shared:'საერთო ცოდნა', title_research:'კვლევა',
      title_device:'მოწყობილობა', title_learning:'სწავლა', title_vision:'ხედვა'
    }
  };
  const supported = new Set(Object.keys(catalogs));
  function deviceLanguage() {
    return (Array.isArray(navigator.languages) && navigator.languages[0]) || navigator.language || 'en';
  }
  function resolve(preference) {
    if (supported.has(preference)) return preference;
    const candidates = Array.isArray(navigator.languages) && navigator.languages.length
      ? navigator.languages : [navigator.language];
    for (const candidate of candidates) {
      const base = String(candidate || '').replace('_','-').split('-')[0].toLowerCase();
      if (supported.has(base)) return base;
    }
    return 'en';
  }
  function apply(preference) {
    const language = resolve(preference);
    const catalog = catalogs[language];
    document.documentElement.lang = language === 'ru' ? 'ru-RU' : language;
    document.documentElement.dataset.language = language;
    document.title = catalog.app_title;
    document.querySelectorAll('[data-i18n]').forEach(element => {
      const value = catalog[element.dataset.i18n];
      if (value !== undefined) element.textContent = value;
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(element => {
      const value = catalog[element.dataset.i18nPlaceholder];
      if (value !== undefined) element.placeholder = value;
    });
    document.querySelectorAll('[data-i18n-aria-label]').forEach(element => {
      const value = catalog[element.dataset.i18nAriaLabel];
      if (value !== undefined) element.setAttribute('aria-label', value);
    });
    document.querySelectorAll('[data-i18n-title]').forEach(element => {
      const value = catalog[element.dataset.i18nTitle];
      if (value !== undefined) element.title = value;
    });
    document.dispatchEvent(new Event('bobo-language-changed'));
    return language;
  }
  function t(key) {
    const language = document.documentElement.dataset.language || 'en';
    return catalogs[language]?.[key] ?? catalogs.en[key] ?? key;
  }
  function viewTitle(name) {
    const keys = {chat:'title_chat',memory:'title_memory',shared:'title_shared',tasks:'title_tasks',
      research:'title_research',device:'title_device',learning:'title_learning',vision:'title_vision'};
    return t(keys[name] || name);
  }
  window.boboLanguage = {apply, deviceLanguage, resolve, t, viewTitle};
  apply('device');
})();