/* Hardware inventory for the BoboAI host and browser. */
(() => {
  const $ = id => document.getElementById(id);
  let timer = null, active = false, loading = false, last = null;
  const labels = {computer:'Компьютер',cpu:'Процессор',memory:'Оперативная память',
    graphics:'Графические адаптеры',disks:'Накопители',volumes:'Тома',board:'Материнская плата',
    bios:'BIOS',os:'Операционная система',audio:'Аудиоустройства',adapters:'Сетевые адаптеры',peripherals:'Подключённые устройства',battery:'Батарея',
    cpuPerformance:'Частота и загрузка CPU',thermalZones:'Тепловые зоны ACPI',
    runtime:'BoboAI · диспетчер ресурсов',
    hardwareSensors:'Аппаратные датчики',nvidia:'NVIDIA · текущие показатели',browser:'Браузер пользователя'};
  const fields = {Name:'Название',Manufacturer:'Производитель',Model:'Модель',SystemType:'Тип системы',
    TotalPhysicalMemory:'Объём памяти',NumberOfCores:'Ядра',NumberOfLogicalProcessors:'Потоки',
    MaxClockSpeed:'Максимальная частота, МГц',CurrentClockSpeed:'Частота Windows, МГц',
    ProcessorFrequency:'Частота, МГц',PercentProcessorUtility:'Загрузка, %',PercentofMaximumFrequency:'Частота от максимума, %',
    L2CacheSize:'Кэш L2, КБ',L3CacheSize:'Кэш L3, КБ',Capacity:'Объём',Size:'Размер',FreeSpace:'Свободно',
    Speed:'Скорость, MT/s',ConfiguredClockSpeed:'Настроенная скорость, MT/s',DriverVersion:'Драйвер',
    SensorType:'Тип датчика',Value:'Значение',CurrentTemperature:'Температура ACPI',
    'temperature.gpu':'Температура GPU, °C','clocks.current.graphics':'Частота GPU, МГц',
    'clocks.current.memory':'Частота видеопамяти, МГц','utilization.gpu':'Загрузка GPU, %',
    'memory.total':'Видеопамять, MiB','memory.used':'Занято VRAM, MiB','power.draw':'Мощность, Вт',
    'power.limit':'Лимит мощности, Вт','fan.speed':'Вентилятор, %','driver_version':'Драйвер',
    cpu_percent:'Загрузка CPU, %',memory_total_bytes:'Всего RAM, байт',
    memory_available_bytes:'Свободно RAM, байт',memory_percent:'Загрузка RAM, %',
    gpu_memory_total_mb:'Всего VRAM, МБ',gpu_memory_used_mb:'Занято VRAM, МБ',
    gpu_utilization_percent:'Загрузка GPU, %',inference_active:'Выполняется генерация',
    inference_waiting:'Ожидают генерации',inference_active_seconds:'Время текущей генерации, с',
    max_concurrent_inference:'Лимит параллельных генераций',inference_priority:'Приоритет текущей генерации',
    sampled_at:'Время измерения'};
  async function browserInfo() {
    const data = {Платформа:navigator.platform, Язык:navigator.language,
      'Логические процессоры':navigator.hardwareConcurrency || 'Недоступно',
      'Память, ГБ (оценка браузера)':navigator.deviceMemory || 'Недоступно',
      'Экран':screen.width + ' × ' + screen.height, 'Плотность пикселей':devicePixelRatio,
      'Глубина цвета':screen.colorDepth, 'Браузер':navigator.userAgent};
    if (navigator.userAgentData?.getHighEntropyValues) {
      try { Object.assign(data, await navigator.userAgentData.getHighEntropyValues(
        ['architecture','bitness','platformVersion','model','fullVersionList'])); } catch {}
    }
    return data;
  }
  function format(key, value) {
    if (value == null || value === '') return 'Недоступно';
    if (['Capacity','Size','FreeSpace','TotalPhysicalMemory','AdapterRAM',
      'memory_total_bytes','memory_available_bytes'].includes(key) && Number.isFinite(+value))
      return (Number(value) / 1073741824).toFixed(2) + ' ГиБ';
    if (key === 'CurrentTemperature' && Number.isFinite(+value)) return (+value/10-273.15).toFixed(1) + ' °C';
    if (key === 'inference_priority') return Number(value) <= 10 ? 'Интерактивная задача' : 'Фоновая задача';
    return typeof value === 'object' ? JSON.stringify(value) : String(value);
  }
  const cards = new Map();
  function draw() {
    if (!last) return;
    const root = $('device-items'), filter = $('device-filter').value.trim().toLocaleLowerCase();
    const groups = {...last.host, nvidia:last.nvidia, runtime:last.runtime, browser:last.browser};
    const visible = new Set();
    let position = 0;
    for (const [key, value] of Object.entries(groups)) {
      const rows = Array.isArray(value) ? value : [value];
      if (!rows.some(Boolean)) continue;
      if (filter && !JSON.stringify([labels[key],value]).toLocaleLowerCase().includes(filter)) continue;
      visible.add(key);
      let entry = cards.get(key);
      if (!entry) {
        const card = document.createElement('details'); card.className = 'device-card'; card.dataset.group = key;
        const heading = document.createElement('summary');
        const label = document.createElement('span'); label.textContent = labels[key] || key;
        const arrow = document.createElement('span'); arrow.className = 'device-chevron'; arrow.textContent = '⌄'; arrow.setAttribute('aria-hidden','true');
        heading.append(label, arrow); card.append(heading);
        const content = document.createElement('div'); content.className = 'device-content'; card.append(content);
        entry = {card, content, signature:null}; cards.set(key, entry);
      }
      const signature = JSON.stringify(value);
      if (signature !== entry.signature) {
        const fragment = document.createDocumentFragment();
        for (const row of rows) {
          if (!row || typeof row !== 'object') continue;
          const dl = document.createElement('dl');
          for (const [field, val] of Object.entries(row)) {
            if (['CimClass','CimInstanceProperties','CimSystemProperties'].includes(field)) continue;
            const dt = document.createElement('dt'), dd = document.createElement('dd');
            dt.textContent = labels[field] || fields[field] || field;
            dd.textContent = format(field,val); dl.append(dt,dd);
          }
          fragment.append(dl);
        }
        entry.content.replaceChildren(fragment); entry.signature = signature;
      }
      if (root.children[position] !== entry.card) root.insertBefore(entry.card, root.children[position] || null);
      position++;
    }
    for (const [key, entry] of cards) if (!visible.has(key)) {
      entry.card.remove();
      // Retain the expanded state while filtering, discard obsolete groups after refresh.
      if (!(key in groups)) cards.delete(key);
    }
    $('device-empty').hidden = visible.size !== 0;
  }
  async function refresh() {
    if (!active || loading) return;
    loading = true; $('device-status').textContent = 'Обновляю показатели…';
    try {
      const response = await fetch('/device/specs', {credentials:'same-origin'});
      if (response.status === 404) {
        last = {host:{}, nvidia:[], browser:await browserInfo(),
          notes:['Маршрут характеристик отсутствует в работающем API. Обновите процесс BoboAI до текущей версии.']};
        if (active) {
          draw(); $('device-notes').textContent = last.notes.join(' ');
          $('device-status').textContent = 'Доступны только сведения браузера';
        }
        return;
      }
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const data = await response.json();
      try {
        const runtimeResponse = await fetch('/system/resources', {credentials:'same-origin'});
        data.runtime = runtimeResponse.ok ? await runtimeResponse.json() : null;
      } catch { data.runtime = null; }
      data.browser = await browserInfo(); last = data;
      if (!active) return;
      draw(); $('device-notes').textContent = (data.notes || []).join(' ');
      $('device-status').textContent = 'Обновлено ' + new Date().toLocaleTimeString();
    } catch (error) { if (active) $('device-status').textContent = 'Ошибка: ' + error.message; }
    finally { loading = false; }
  }
  function view(name) {
    active = name === 'device'; clearInterval(timer); timer = null;
    if (active) { refresh(); timer = setInterval(refresh, 10000); }
  }
  document.addEventListener('DOMContentLoaded', () => {
    $('device-refresh').onclick = refresh; $('device-filter').oninput = draw;
    $('device-export').onclick = () => {
      if (!last) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(last,null,2)], {type:'application/json'}));
      const a = document.createElement('a'); a.href=url; a.download='boboai-device-specs.json'; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    };
    window.addEventListener('pagehide', () => clearInterval(timer));
  });
  window.boboDevice = {view};
})();
