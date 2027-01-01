/* Hardware inventory for the BoboAI host and browser. */
(() => {
  const $ = id => document.getElementById(id);
  const t = key => window.boboLanguage?.t(key) || key;
  let timer = null, active = false, loading = false, last = null;
  function buildLabels() {
    const labels = {
    computer:t('device_computer'), cpu:t('device_cpu'), memory:t('device_memory'),
    graphics:t('device_graphics'), disks:t('device_disks'), volumes:t('device_volumes'),
    board:t('device_board'), bios:t('device_bios'), os:t('device_os'), audio:t('device_audio'),
    adapters:t('device_adapters'), peripherals:t('device_peripherals'), battery:t('device_battery'),
    cpuPerformance:t('device_cpu_performance'), thermalZones:t('device_thermal_zones'),
    runtime:t('device_runtime'), hardwareSensors:t('device_hardware_sensors'),
    nvidia:t('device_nvidia'), browser:t('device_browser')
  };
    const fields = {
    Name:t('device_name'), Manufacturer:t('device_manufacturer'), Model:t('device_model'),
    SystemType:t('device_system_type'), TotalPhysicalMemory:t('device_total_memory'),
    NumberOfCores:t('device_cores'), NumberOfLogicalProcessors:t('device_threads'),
    MaxClockSpeed:t('device_max_clock'), CurrentClockSpeed:t('device_current_clock'),
    ProcessorFrequency:t('device_frequency'), PercentProcessorUtility:t('device_cpu_load'),
    PercentofMaximumFrequency:t('device_max_frequency_percent'), L2CacheSize:t('device_l2_cache'),
    L3CacheSize:t('device_l3_cache'), Capacity:t('device_capacity'), Size:t('device_size'),
    FreeSpace:t('device_free_space'), Speed:t('device_speed'),
    ConfiguredClockSpeed:t('device_configured_speed'), DriverVersion:t('device_driver'),
    SensorType:t('device_sensor_type'), Value:t('device_value'),
    CurrentTemperature:t('device_acpi_temperature'),
    'temperature.gpu':t('device_gpu_temperature'), 'clocks.current.graphics':t('device_gpu_clock'),
    'clocks.current.memory':t('device_memory_clock'), 'utilization.gpu':t('device_gpu_load'),
    'memory.total':t('device_vram_total'), 'memory.used':t('device_vram_used'),
    'power.draw':t('device_power_draw'), 'power.limit':t('device_power_limit'),
    'fan.speed':t('device_fan_speed'), driver_version:t('device_driver'),
    cpu_percent:t('device_cpu_load'), memory_total_bytes:t('device_total_ram_bytes'),
    memory_available_bytes:t('device_free_ram_bytes'), memory_percent:t('device_ram_load'),
    gpu_memory_total_mb:t('device_total_vram_mb'), gpu_memory_used_mb:t('device_used_vram_mb'),
    gpu_utilization_percent:t('device_gpu_utilization'), inference_active:t('device_inference_active'),
    inference_waiting:t('device_inference_waiting'), inference_active_seconds:t('device_inference_seconds'),
    max_concurrent_inference:t('device_concurrency_limit'), inference_priority:t('device_inference_priority'),
    sampled_at:t('device_sampled_at'), BrowserPlatform:t('device_platform'),
    BrowserLanguage:t('device_language'), BrowserLogicalProcessors:t('device_logical_processors'),
    BrowserMemory:t('device_browser_memory'), BrowserScreen:t('device_screen'),
    BrowserPixelDensity:t('device_pixel_density'), BrowserColorDepth:t('device_color_depth'),
    BrowserName:t('device_browser_name')
  };
    return {labels, fields};
  }
  let {labels, fields} = buildLabels();
  async function browserInfo() {
    const data = {BrowserPlatform:navigator.platform, BrowserLanguage:navigator.language,
      BrowserLogicalProcessors:navigator.hardwareConcurrency || t('device_unavailable'),
      BrowserMemory:navigator.deviceMemory || t('device_unavailable'),
      BrowserScreen:screen.width + ' × ' + screen.height, BrowserPixelDensity:devicePixelRatio,
      BrowserColorDepth:screen.colorDepth, BrowserName:navigator.userAgent};
    if (navigator.userAgentData?.getHighEntropyValues) {
      try { Object.assign(data, await navigator.userAgentData.getHighEntropyValues(
        ['architecture','bitness','platformVersion','model','fullVersionList'])); } catch {}
    }
    return data;
  }
  function format(key, value) {
    if (value == null || value === '') return t('device_unavailable');
    if (['Capacity','Size','FreeSpace','TotalPhysicalMemory','AdapterRAM',
      'memory_total_bytes','memory_available_bytes'].includes(key) && Number.isFinite(+value))
      return (Number(value) / 1073741824).toFixed(2) + ' ' + t('device_gib');
    if (key === 'CurrentTemperature' && Number.isFinite(+value)) return (+value/10-273.15).toFixed(1) + ' °C';
    if (key === 'inference_priority') return Number(value) <= 10 ? t('device_interactive') : t('device_background');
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
    loading = true; $('device-status').textContent = t('device_refreshing');
    try {
      const response = await fetch('/device/specs', {credentials:'same-origin'});
      if (response.status === 404) {
        last = {host:{}, nvidia:[], browser:await browserInfo(),
          notes:[t('device_api_outdated')]};
        if (active) {
          draw(); $('device-notes').textContent = last.notes.join(' ');
          $('device-status').textContent = t('device_browser_only');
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
      const locale = document.documentElement.lang || undefined;
      $('device-status').textContent = t('device_updated').replace('{time}', new Date().toLocaleTimeString(locale));
    } catch (error) { if (active) $('device-status').textContent = t('device_error').replace('{error}', error.message); }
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
  document.addEventListener('boboai:language-changed', () => {
    ({labels, fields} = buildLabels());
    for (const entry of cards.values()) entry.signature = null;
    if (active) { draw(); refresh(); }
  });
  window.boboDevice = {view};
})();
