(() => {
  const catalogs = {
    ru: {
      chat:'Чат', memory:'Память', shared:'Общие знания', tasks:'Задачи',
      research:'Исследовать', learning:'Обучение', vision:'Зрение', device:'Устройство',
      workspace:'Рабочее пространство', new_chat:'＋ Новый чат', settings:'⚙ Настройки',
      settings_title:'Настройки BoboAI', close:'Закрыть', account:'Учётная запись',
      logout:'Выйти', language_section:'Язык и локализация',
      language_label:'Язык интерфейса, ответов и обращений',
      language_device:'Автоматически — язык устройства',
      language_ru:'Русский', language_en:'English', language_ka:'ქართული',
      language_note:'При автоматическом выборе BoboAI использует язык браузера/устройства. Выбор хранится в вашем профиле на сервере и не зависит от кеша сайта.',
      appearance:'Внешний вид', dialogue:'Диалог и ответы', privacy:'Конфиденциальность и общие знания',
      answer_detail:'Подробность ответов', model:'Модель', refresh:'Обновить состояние',
      input_device:'Устройство ввода', save_microphone:'Сохранить микрофон',
      voice_input:'Голос и ввод', read_aloud:'Озвучивать ответы в голосовом режиме',
      enter_send:'Отправлять по Enter', save_preferences:'Сохранить личные настройки',
      message_placeholder:'Напишите сообщение BoboAI'
    },
    en: {
      chat:'Chat', memory:'Memory', shared:'Shared knowledge', tasks:'Tasks',
      research:'Research', learning:'Learning', vision:'Vision', device:'Device',
      workspace:'Workspace', new_chat:'＋ New chat', settings:'⚙ Settings',
      settings_title:'BoboAI settings', close:'Close', account:'Account',
      logout:'Log out', language_section:'Language and localization',
      language_label:'Language for interface, replies and greetings',
      language_device:'Automatic — use device language',
      language_ru:'Russian', language_en:'English', language_ka:'Georgian',
      language_note:'Automatic mode follows your browser/device language. Your choice is stored in your server-side profile and survives website cache clearing.',
      appearance:'Appearance', dialogue:'Conversation and replies', privacy:'Privacy and shared knowledge',
      answer_detail:'Answer detail', model:'Model', refresh:'Refresh status',
      input_device:'Input device', save_microphone:'Save microphone',
      voice_input:'Voice and input', read_aloud:'Read replies aloud in voice mode',
      enter_send:'Send with Enter', save_preferences:'Save personal settings',
      message_placeholder:'Write a message to BoboAI'
    },
    ka: {
      chat:'ჩატი', memory:'მეხსიერება', shared:'საერთო ცოდნა', tasks:'ამოცანები',
      research:'კვლევა', learning:'სწავლა', vision:'ხედვა', device:'მოწყობილობა',
      workspace:'სამუშაო სივრცე', new_chat:'＋ ახალი ჩატი', settings:'⚙ პარამეტრები',
      settings_title:'BoboAI-ის პარამეტრები', close:'დახურვა', account:'ანგარიში',
      logout:'გასვლა', language_section:'ენა და ლოკალიზაცია',
      language_label:'ინტერფეისის, პასუხებისა და მიმართვის ენა',
      language_device:'ავტომატურად — მოწყობილობის ენა',
      language_ru:'რუსული', language_en:'ინგლისური', language_ka:'ქართული',
      language_note:'ავტომატურ რეჟიმში გამოიყენება ბრაუზერის/მოწყობილობის ენა. არჩევანი ინახება თქვენს სერვერულ პროფილში და არ იშლება საიტის ქეშის გასუფთავებისას.',
      appearance:'გარეგნობა', dialogue:'დიალოგი და პასუხები', privacy:'კონფიდენციალურობა და საერთო ცოდნა',
      answer_detail:'პასუხების დეტალურობა', model:'მოდელი', refresh:'მდგომარეობის განახლება',
      input_device:'შეყვანის მოწყობილობა', save_microphone:'მიკროფონის შენახვა',
      voice_input:'ხმა და შეყვანა', read_aloud:'პასუხების გახმოვანება ხმოვან რეჟიმში',
      enter_send:'Enter-ით გაგზავნა', save_preferences:'პირადი პარამეტრების შენახვა',
      message_placeholder:'მისწერეთ BoboAI-ს'
    }
  };
  const supported = new Set(Object.keys(catalogs));
  function deviceLanguage() {
    return (Array.isArray(navigator.languages) && navigator.languages[0]) || navigator.language || 'en';
  }
  function resolve(preference) {
    if (supported.has(preference)) return preference;
    const candidates = Array.isArray(navigator.languages) ? navigator.languages : [navigator.language];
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
    return language;
  }
  window.boboLanguage = {apply, deviceLanguage, resolve};
})();