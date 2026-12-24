/**
 * Tabloza MidiExpander — Touch Kiosk Logic (display 4.3" / mobile)
 */

document.addEventListener("DOMContentLoaded", () => {
  let currentTab = 0;
  const slider = document.getElementById("kiosk-slider");
  const tabBtns = document.querySelectorAll(".kiosk-tab-btn");

  // Track adjustments so polling doesn't override sliders during drag
  let sf2GainAdjusting = false;
  let reverbAdjusting = false;
  let chorusAdjusting = false;

  // --- TAB NAVIGATION & SWIPE ---

  function goToTab(tabIndex) {
    if (tabIndex < 0 || tabIndex > 2) return;
    currentTab = tabIndex;
    slider.style.transform = `translateX(-${currentTab * 100}vw)`;

    tabBtns.forEach((btn, idx) => {
      if (idx === currentTab) {
        btn.classList.add("active");
      } else {
        btn.classList.remove("active");
      }
    });
  }

  tabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const tabIdx = parseInt(btn.getAttribute("data-tab"), 10);
      goToTab(tabIdx);
    });
  });

  // --- API HELPER ---

  // Unico punto di accesso al server: lancia un Error con il messaggio `error`
  // della risposta, così 401/500 non vengono mai presentati come successo.
  async function api(path, options = {}) {
    const init = { method: options.method || "GET", credentials: "same-origin" };
    if (options.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(options.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch {
      throw new Error(t("kioskNetworkError"));
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const err = new Error((data && data.error) || t("errorGeneric", { code: res.status }));
      err.status = res.status;
      throw err;
    }
    return data || {};
  }

  // --- TOAST ---

  const toast = document.getElementById("kiosk-toast");
  let toastTimeout = null;

  function showToast(message, type = "success") {
    if (!toast) return;
    clearTimeout(toastTimeout);
    toast.textContent = message;
    toast.className = `kiosk-toast visible ${type}`;
    toastTimeout = setTimeout(() => {
      toast.className = "kiosk-toast";
      toast.textContent = "";
    }, type === "error" ? 5000 : 3000);
  }

  function showError(err) {
    clearKioskNotification();
    showToast((err && err.message) || t("kioskNetworkError"), "error");
  }

  // --- CONFIRM MODAL ---

  const confirmModal = document.getElementById("kiosk-confirm-modal");
  const confirmTitle = document.getElementById("kiosk-confirm-title");
  const confirmBody = document.getElementById("kiosk-confirm-body");
  const confirmCancel = document.getElementById("kiosk-confirm-cancel");
  const confirmOk = document.getElementById("kiosk-confirm-ok");
  let confirmResolve = null;
  let confirmOpener = null;

  function closeConfirm(result) {
    if (!confirmResolve) return;
    const resolve = confirmResolve;
    confirmResolve = null;
    confirmModal.classList.add("hidden");
    if (confirmOpener && confirmOpener.isConnected) confirmOpener.focus({ preventScroll: true });
    resolve(result);
  }

  function askConfirm({ title, body, confirmLabel, danger = true }) {
    closeConfirm(false);
    confirmOpener = document.activeElement;
    confirmTitle.textContent = title;
    confirmBody.textContent = body;
    confirmCancel.textContent = t("kioskModalCancel");
    confirmOk.textContent = confirmLabel;
    confirmOk.className = `kiosk-btn ${danger ? "kiosk-btn-danger" : "kiosk-btn-primary"}`;
    confirmModal.classList.remove("hidden");
    confirmCancel.focus({ preventScroll: true });
    return new Promise((resolve) => { confirmResolve = resolve; });
  }

  confirmCancel.addEventListener("click", () => closeConfirm(false));
  confirmOk.addEventListener("click", () => closeConfirm(true));
  confirmModal.addEventListener("click", (e) => {
    if (e.target === confirmModal) closeConfirm(false);
  });

  document.addEventListener("keydown", (e) => {
    if (confirmResolve) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeConfirm(false);
      } else if (e.key === "Tab") {
        // Il focus resta tra i due pulsanti della modale
        e.preventDefault();
        (document.activeElement === confirmCancel ? confirmOk : confirmCancel).focus();
      }
    } else if (e.key === "Escape") {
      document.getElementById("conn-wizard-modal")?.classList.add("hidden");
    }
  });

  // --- TOUCH GESTURES (swipe tra pagine e pull-to-refresh) ---

  const GESTURE_IGNORE = "input, select, textarea, button, label, [role='slider'], .kiosk-modal-overlay";
  const PULL_THRESHOLD = 130;

  const pullIndicator = document.getElementById("kiosk-pull-indicator");
  const pullIcon = document.getElementById("pull-icon");
  const pullText = document.getElementById("pull-text");
  let isRefreshing = false;
  let gesture = null;

  // Vero solo se ogni contenitore scorrevole sotto il dito è in cima
  function scrollersAtTop(target) {
    for (let el = target; el && el !== document.documentElement; el = el.parentElement) {
      if (el.scrollHeight > el.clientHeight + 1 && el.scrollTop > 0) {
        const overflow = getComputedStyle(el).overflowY;
        if (overflow === "auto" || overflow === "scroll") return false;
      }
    }
    return window.scrollY <= 0;
  }

  function hidePullIndicator() {
    if (pullIndicator && !isRefreshing) pullIndicator.classList.remove("visible");
  }

  // Icona Phosphor dallo sprite /static/icons.svg
  function kioskIcon(name) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(NS, "use");
    use.setAttribute("href", `/static/icons.svg#i-${name}`);
    svg.append(use);
    return svg;
  }

  function setPullState(icon, text) {
    if (pullIcon) pullIcon.replaceChildren(kioskIcon(icon));
    if (pullText) pullText.textContent = text;
  }

  document.addEventListener("touchstart", (e) => {
    const el = e.target instanceof Element ? e.target : e.target.parentElement;
    const modalOpen = !!document.querySelector(".kiosk-modal-overlay:not(.hidden)");
    if (e.touches.length !== 1 || modalOpen || !el || el.closest(GESTURE_IGNORE)) {
      gesture = null;
      hidePullIndicator();
      return;
    }
    const { clientX, clientY } = e.touches[0];
    gesture = { x: clientX, y: clientY, dx: 0, dy: 0, axis: null, canPull: scrollersAtTop(el) };
  }, { passive: true });

  document.addEventListener("touchmove", (e) => {
    if (!gesture) return;
    gesture.dx = e.touches[0].clientX - gesture.x;
    gesture.dy = e.touches[0].clientY - gesture.y;

    // La direzione si decide al primo movimento netto e poi non cambia
    if (!gesture.axis && Math.max(Math.abs(gesture.dx), Math.abs(gesture.dy)) > 12) {
      if (Math.abs(gesture.dx) > Math.abs(gesture.dy) * 1.5) gesture.axis = "x";
      else if (gesture.dy > Math.abs(gesture.dx) * 2) gesture.axis = "down";
      else gesture.axis = "other";
    }

    if (gesture.axis !== "down" || !gesture.canPull || isRefreshing) return;
    if (gesture.dy > 60) {
      if (pullIndicator) pullIndicator.classList.add("visible");
      if (gesture.dy > PULL_THRESHOLD) setPullState("arrow-up", t("kioskPullRelease"));
      else setPullState("arrow-down", t("kioskPullDrag"));
    } else {
      hidePullIndicator();
    }
  }, { passive: true });

  document.addEventListener("touchcancel", () => {
    gesture = null;
    hidePullIndicator();
  });

  document.addEventListener("touchend", () => {
    const g = gesture;
    gesture = null;
    if (!g) return;

    if (g.axis === "x" && Math.abs(g.dx) > 60 && Math.abs(g.dx) > Math.abs(g.dy) * 1.5) {
      goToTab(currentTab + (g.dx < 0 ? 1 : -1));
    } else if (g.axis === "down" && g.canPull && g.dy > PULL_THRESHOLD && !isRefreshing) {
      refreshAll();
    } else {
      hidePullIndicator();
    }
  });

  async function refreshAll() {
    isRefreshing = true;
    setPullState("refresh", t("kioskPullRefreshing"));
    if (pullIcon) pullIcon.classList.add("spin-icon");
    if (pullIndicator) pullIndicator.classList.add("visible");

    const results = await Promise.all([
      fetchStatus(),
      fetchSoundfonts(),
      fetchAudioDevices(),
      fetchDeviceStats(),
    ]);
    setPullState("refresh", t(results.every(Boolean) ? "kioskPullDone" : "kioskPullError"));
    if (pullIcon) pullIcon.classList.remove("spin-icon");
    setTimeout(() => {
      isRefreshing = false;
      hidePullIndicator();
    }, 800);
  }

  // --- NETWORK MODE FORMATTING ---

  function formatNetworkMode(mode, net = {}) {
    const wifi = net.wifi_connection || "";
    switch (mode) {
      case "hotspot": return "Hotspot";
      case "client": return wifi ? `Wi-Fi (${wifi})` : "Wi-Fi";
      case "ethernet": return "Ethernet";
      case "lan_wifi": return wifi ? `Ethernet + Wi-Fi (${wifi})` : "Ethernet + Wi-Fi";
      case "lan_direct": return t("kioskNetLanDirect");
      case "offline": return "Offline";
      default: return "—";
    }
  }

  // --- DYNAMIC TOP-RIGHT NOTIFICATION AREA ---
  let notificationTimeout = null;

  function showKioskNotification(text, icon = "info", durationMs = 2800, dotState = "ready") {
    const dot = document.getElementById("status-dot-indicator");
    const label = document.getElementById("status-label-text");
    if (!label || !dot) return;

    if (notificationTimeout) {
      clearTimeout(notificationTimeout);
    }

    dot.className = `status-dot ${dotState}`;
    const iconEl = document.createElement("span");
    iconEl.className = "status-icon";
    iconEl.append(kioskIcon(icon));
    label.replaceChildren(iconEl, text);

    notificationTimeout = setTimeout(() => {
      notificationTimeout = null;
      fetchStatus();
    }, durationMs);
  }

  function clearKioskNotification() {
    clearTimeout(notificationTimeout);
    notificationTimeout = null;
  }

  // --- API STATUS & POLLING ---

  let authWarned = false;

  async function fetchStatus() {
    try {
      updateUI(await api("/api/status"));
      authWarned = false;
      return true;
    } catch (err) {
      if (!notificationTimeout) {
        const dot = document.getElementById("status-dot-indicator");
        const label = document.getElementById("status-label-text");
        if (dot) dot.className = "status-dot startup";
        if (label) label.textContent = t("kioskStatusStarting");
      }
      // Il polling resta silenzioso, ma la sessione scaduta va detta (una volta)
      if (err.status === 401 && !authWarned) {
        authWarned = true;
        showToast(err.message, "error");
      }
      return false;
    }
  }

  function updateUI(data) {
    const engineRunning = !!(data.synth && data.synth.engine_running);
    const midiReady = !!(data.synth && data.synth.midi_ready);
    const starting = !!(data.synth && data.synth.starting);
    const sfLoaded = !!(data.soundfont && data.soundfont.loaded);
    const sfLoading = !!(data.soundfont && data.soundfont.loading);

    // Header Status Dot: Grigio (Avvio...), Giallo (Caricamento...), Verde (Pronto)
    const dot = document.getElementById("status-dot-indicator");
    const label = document.getElementById("status-label-text");

    let sysState = "startup";
    let sysText = t("kioskStatusStarting");

    if (sfLoading || starting || (engineRunning && !midiReady)) {
      sysState = "loading";
      sysText = t("kioskStatusLoading");
    } else if (engineRunning && midiReady) {
      sysState = "ready";
      sysText = t("kioskStatusReady");
    }

    if (!notificationTimeout) {
      if (dot) dot.className = `status-dot ${sysState}`;
      if (label) label.innerText = sysText;
    }

    // Active SoundFont Display Name Under Activity LEDs
    const activeSf2Display = document.getElementById("kiosk-active-sf2-display");
    if (activeSf2Display) {
      let sfText = t("kioskActiveSf2None");
      if (sfLoading) sfText = t("kioskStatusLoading");
      else if (data.soundfont && data.soundfont.loaded) sfText = data.soundfont.loaded;
      activeSf2Display.textContent = `${t("kioskActiveSf2Label")}: ${sfText}`;
    }

    // Host, IP & Network Mode
    if (data.hostname) {
      const hostEl = document.getElementById("kiosk-hostname");
      const netMdns = document.getElementById("net-mdns");
      if (hostEl) hostEl.innerText = data.hostname;
      if (netMdns) netMdns.innerText = data.hostname;
    }
    if (data.ip || data.network) {
      const ipEl = document.getElementById("kiosk-ip");
      const netIp = document.getElementById("net-ip");
      const ipStr = data.ip || (data.network ? (data.network.eth_ip || data.network.wifi_ip) : "---");
      if (ipEl) ipEl.innerText = `IP: ${ipStr}`;
      if (netIp) netIp.innerText = ipStr || "---";
    }

    const netModeLabel = document.getElementById("net-mode-label");
    if (netModeLabel) {
      netModeLabel.innerText = formatNetworkMode(data.network_mode || (data.network ? data.network.network_mode : ""), data.network);
    }

    // Version
    if (data.version) {
      const verText = document.getElementById("kiosk-version-text");
      if (verText) verText.textContent = `v${data.version}`;
    }

    // Master Volume
    if (data.volume !== undefined) {
      const sliderEl = document.getElementById("vol-slider");
      const volText = document.getElementById("vol-val-text");
      if (sliderEl && document.activeElement !== sliderEl) sliderEl.value = data.volume;
      if (volText) volText.innerText = `${data.volume}%`;
    }

    // SF2 Gain Volume
    if (data.synth_gain !== undefined && !sf2GainAdjusting) {
      const sf2GainSlider = document.getElementById("sf2-gain-slider");
      const sf2GainText = document.getElementById("sf2-gain-text");
      const gainVal = Number(data.synth_gain);
      if (sf2GainSlider && document.activeElement !== sf2GainSlider) {
        sf2GainSlider.value = Math.round(gainVal * 100);
      }
      if (sf2GainText) {
        sf2GainText.innerText = `${(Math.round(gainVal * 10) / 10).toFixed(1)}×`;
      }
    }

    // Activity LED Dots
    const setDot = (id, state) => {
      const d = document.getElementById(id);
      if (d) d.className = `act-dot ${state || "inactive"}`;
    };

    let synthDotState = "inactive";
    if (starting || (engineRunning && !midiReady)) {
      synthDotState = "loading";
    } else if (engineRunning && midiReady) {
      synthDotState = "ready";
    }
    setDot("dot-synth", synthDotState);

    let sfState = "inactive";
    if (sfLoading) {
      sfState = "loading";
    } else if (sfLoaded) {
      sfState = "ready";
    }
    setDot("dot-sf2", sfState);

    const midiAct = data.activity?.midi || {};
    const midiReceiving = !!midiAct.receiving;
    let midiDotState = "inactive";
    if (midiReceiving) {
      midiDotState = "live";
    } else if (starting || (engineRunning && !midiReady)) {
      midiDotState = "loading";
    } else if (midiReady) {
      midiDotState = "ready";
    }
    setDot("dot-midi", midiDotState);

    const audioAct = data.activity?.audio || {};
    const audioPlaying = !!audioAct.output_active;
    let audioDotState = "inactive";
    if (audioPlaying) {
      audioDotState = "live";
    } else if (sfLoading || starting || (engineRunning && !sfLoaded)) {
      audioDotState = "loading";
    } else if (engineRunning && sfLoaded) {
      audioDotState = "ready";
    }
    setDot("dot-audio", audioDotState);

    // Connessioni MIDI: data.midi.sources = [{type, name, status, port_count, ws_port, ws_clients}]
    renderMidiSources(data.midi);

    if (data.synth_settings) {
      syncSynthEffectsUI(data.synth_settings);
    }
  }

  function renderMidiSources(midi) {
    const container = document.getElementById("kiosk-midi-inputs");
    if (!container || !midi) return;

    const lines = (midi.sources || []).map((src) => {
      let title = `USB: ${src.name}`;
      let detail = t(src.status === "connected" ? "kioskMidiConnected"
        : src.status === "offline" ? "kioskMidiOffline" : "kioskMidiAvailable");
      if (src.type === "sing_ws") {
        title = `${src.name} (WSS :${src.ws_port || 8765})`;
        detail += ` · ${t("kioskMidiClients", { n: src.ws_clients || 0 })}`;
      } else if (src.type === "rtpmidi") {
        title = "RTP AppleMIDI";
        detail += ` · ${t("kioskMidiPorts", { n: src.port_count || 0 })}`;
      }
      return { title, detail };
    });

    if (!lines.length) {
      container.textContent = t("kioskMidiNone");
      return;
    }
    container.replaceChildren(...lines.map((line) => {
      const row = document.createElement("div");
      row.className = "midi-source-row";
      const title = document.createElement("strong");
      title.textContent = line.title;
      row.append(title, ` — ${line.detail}`);
      return row;
    }));
  }

  function syncSynthEffectsUI(settings) {
    if (!settings) return;

    if (!reverbAdjusting) {
      const revToggle = document.getElementById("kiosk-reverb-toggle");
      const revLevel = document.getElementById("kiosk-reverb-level");
      const revText = document.getElementById("reverb-val-text");
      if (revToggle) revToggle.checked = !!settings.reverb;
      if (settings.reverb_effect && settings.reverb_effect.level !== undefined) {
        const l = Number(settings.reverb_effect.level);
        if (revLevel && document.activeElement !== revLevel) revLevel.value = l;
        if (revText) revText.innerText = l.toFixed(2);
      }
    }

    if (!chorusAdjusting) {
      const choToggle = document.getElementById("kiosk-chorus-toggle");
      const choLevel = document.getElementById("kiosk-chorus-level");
      const choText = document.getElementById("chorus-val-text");
      if (choToggle) choToggle.checked = !!settings.chorus;
      if (settings.chorus_effect && settings.chorus_effect.level !== undefined) {
        const l = Number(settings.chorus_effect.level);
        if (choLevel && document.activeElement !== choLevel) choLevel.value = l;
        if (choText) choText.innerText = l.toFixed(2);
      }
    }
  }

  // --- DEVICE STATS (CPU & RAM) ---

  async function fetchDeviceStats() {
    try {
      const data = await api("/api/device/stats");

      const cpuVal = document.getElementById("stat-cpu-val");
      const cpuFill = document.getElementById("stat-cpu-fill");
      const ramVal = document.getElementById("stat-ram-val");
      const ramFill = document.getElementById("stat-ram-fill");
      const tempVal = document.getElementById("stat-temp-val");

      const cpuPct = data.percent !== undefined && data.percent !== null ? data.percent : 0;
      const ramPct = data.used_percent !== undefined && data.used_percent !== null ? data.used_percent : 0;

      if (cpuVal) cpuVal.innerText = `${cpuPct}%`;
      if (cpuFill) cpuFill.style.width = `${Math.min(100, Math.max(0, cpuPct))}%`;

      if (ramVal) ramVal.innerText = `${ramPct}%`;
      if (ramFill) ramFill.style.width = `${Math.min(100, Math.max(0, ramPct))}%`;

      if (tempVal && data.temperature_c !== undefined) {
        tempVal.innerText = data.temperature_c ? `${data.temperature_c} °C` : "-- °C";
      }
      return true;
    } catch {
      return false; // polling: il prossimo giro riprova
    }
  }

  // --- AUDIO DEVICES FETCH & SELECT ---

  async function fetchAudioDevices() {
    try {
      const data = await api("/api/audio/devices");
      renderAudioDevicesSelect(data.devices || [], data.current || "");
      return true;
    } catch {
      return false;
    }
  }

  function renderAudioDevicesSelect(devices, currentId) {
    const select = document.getElementById("kiosk-audio-device-select");
    if (!select) return;

    if (!devices.length) {
      select.replaceChildren(new Option(t("kioskNoAudioDevices"), ""));
      return;
    }

    select.replaceChildren(...devices.map((dev) => {
      const isSelected = dev.id === currentId || !!dev.active;
      return new Option(dev.label || dev.id, dev.id, isSelected, isSelected);
    }));
  }

  const audioSelect = document.getElementById("kiosk-audio-device-select");
  if (audioSelect) {
    audioSelect.addEventListener("change", async (e) => {
      const devId = e.target.value;
      if (!devId) return;
      showKioskNotification(t("kioskAudioChanging"), "speaker", 60000, "loading");
      audioSelect.disabled = true;
      try {
        await api("/api/audio/select", { method: "POST", body: { device: devId } });
        showKioskNotification(t("kioskAudioChanged"), "speaker", 2500, "ready");
      } catch (err) {
        showError(err);
        await fetchAudioDevices();
      } finally {
        audioSelect.disabled = false;
        fetchStatus();
      }
    });
  }

  // --- SOUNDFONT LIST FETCH & SELECT WITH STAR BUTTON ---

  async function fetchSoundfonts() {
    try {
      const data = await api("/api/soundfonts");
      renderSf2List(data.soundfonts || [], data.active || data.loaded || "", data.default || "");
      return true;
    } catch {
      return false;
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderSf2List(soundfonts, activeSf2, defaultSf2) {
    const container = document.getElementById("sf2-list-container");
    if (!container) return;

    if (soundfonts.length === 0) {
      container.replaceChildren(el("div", "list-empty", t("kioskNoSoundfonts")));
      return;
    }

    container.replaceChildren(...soundfonts.map((sf) => {
      const sfName = sf.name || sf.filename;
      const isSelected = sfName === activeSf2 || !!sf.active || !!sf.loaded;
      const isDefault = sfName === defaultSf2 || !!sf.default;

      const meta = el("div", "sf2-item-meta", sf.size ? `${Math.round(sf.size / (1024 * 1024))} MB` : "");
      if (isSelected) meta.append(" · ", el("span", "sf2-active-mark", t("kioskSf2Active")));

      const info = el("div", "sf2-item-info");
      info.append(el("div", "sf2-item-title", sfName), meta);

      const loadBtn = el("button", `sf2-btn-sm btn-sf2-load${isSelected ? " active-load" : ""}`,
        isSelected ? t("kioskSf2Active") : t("kioskLoadSf2"));
      loadBtn.type = "button";
      loadBtn.addEventListener("click", () => loadSoundfont(sfName, loadBtn));

      const starBtn = el("button", `sf2-btn-star btn-sf2-default${isDefault ? " is-default" : ""}`);
      starBtn.append(kioskIcon(isDefault ? "star-fill" : "star"));
      starBtn.type = "button";
      starBtn.title = t(isDefault ? "kioskSf2IsDefault" : "kioskSf2MakeDefault");
      starBtn.setAttribute("aria-label", starBtn.title);
      starBtn.addEventListener("click", () => toggleDefaultSoundfont(sfName, isDefault, starBtn));

      const actions = el("div", "sf2-action-btns");
      actions.append(loadBtn, starBtn);

      const item = el("div", `sf2-item-btn${isSelected ? " active" : ""}`);
      item.append(info, actions);
      return item;
    }));
  }

  async function loadSoundfont(name, btn) {
    const previousText = btn.textContent;
    btn.textContent = t("kioskStatusLoading");
    btn.disabled = true;
    showKioskNotification(t("kioskSf2Loading"), "music", 3500, "loading");
    try {
      await api("/api/soundfonts/select", { method: "POST", body: { name } });
      fetchSoundfonts();
      fetchStatus();
    } catch (err) {
      btn.textContent = previousText;
      btn.disabled = false;
      showError(err);
    }
  }

  async function toggleDefaultSoundfont(name, isDefault, btn) {
    btn.disabled = true;
    try {
      if (isDefault) {
        await api("/api/soundfonts/default", { method: "DELETE" });
      } else {
        await api("/api/soundfonts/default", { method: "POST", body: { name } });
      }
      showKioskNotification(t(isDefault ? "kioskDefaultRemoved" : "kioskDefaultSet"), "star", 2500, "ready");
      fetchSoundfonts();
      fetchStatus();
    } catch (err) {
      btn.disabled = false;
      showError(err);
    }
  }

  // --- CONTROLS & SLIDERS ---

  // Riporta i controlli allo stato del server dopo un errore
  function revertControl(control) {
    control?.blur();
    fetchStatus();
  }

  // Master Volume
  const volSlider = document.getElementById("vol-slider");
  if (volSlider) {
    volSlider.addEventListener("input", (e) => {
      const volText = document.getElementById("vol-val-text");
      if (volText) volText.textContent = `${e.target.value}%`;
    });
    volSlider.addEventListener("change", async (e) => {
      const val = parseInt(e.target.value, 10);
      try {
        await api("/api/volume", { method: "POST", body: { volume: val } });
        showKioskNotification(`Volume: ${val}%`, "speaker", 2000, "ready");
      } catch (err) {
        showError(err);
        revertControl(volSlider);
      }
    });
  }

  // SoundFont Volume (SF2 Gain)
  const formatGain = (gain) => `${(Math.round(gain * 10) / 10).toFixed(1)}×`;
  const sf2GainSlider = document.getElementById("sf2-gain-slider");
  if (sf2GainSlider) {
    sf2GainSlider.addEventListener("pointerdown", () => { sf2GainAdjusting = true; });
    sf2GainSlider.addEventListener("pointercancel", () => { sf2GainAdjusting = false; });
    sf2GainSlider.addEventListener("input", (e) => {
      sf2GainAdjusting = true;
      const textEl = document.getElementById("sf2-gain-text");
      if (textEl) textEl.textContent = formatGain(parseInt(e.target.value, 10) / 100);
    });
    sf2GainSlider.addEventListener("change", async (e) => {
      const gain = parseInt(e.target.value, 10) / 100;
      try {
        await api("/api/synth-gain", { method: "POST", body: { gain } });
        sf2GainAdjusting = false;
        showKioskNotification(`Gain SF2: ${formatGain(gain)}`, "sliders", 2000, "ready");
      } catch (err) {
        sf2GainAdjusting = false;
        showError(err);
        revertControl(sf2GainSlider);
      }
    });
  }

  async function postSynthSettings(body, message, icon, control) {
    try {
      await api("/api/synth/settings", { method: "POST", body });
      showKioskNotification(message, icon, 2000, "ready");
      return true;
    } catch (err) {
      reverbAdjusting = false;
      chorusAdjusting = false;
      showError(err);
      revertControl(control);
      return false;
    }
  }

  // Reverb Level & Toggle
  const revSlider = document.getElementById("kiosk-reverb-level");
  const revToggle = document.getElementById("kiosk-reverb-toggle");
  if (revSlider) {
    revSlider.addEventListener("pointerdown", () => { reverbAdjusting = true; });
    revSlider.addEventListener("pointercancel", () => { reverbAdjusting = false; });
    revSlider.addEventListener("input", (e) => {
      reverbAdjusting = true;
      const revText = document.getElementById("reverb-val-text");
      if (revText) revText.textContent = Number(e.target.value).toFixed(2);
    });
    revSlider.addEventListener("change", async (e) => {
      const level = parseFloat(e.target.value);
      await postSynthSettings(
        { reverb: revToggle ? revToggle.checked : true, reverb_effect: { level } },
        `${t("kioskReverb")}: ${level.toFixed(2)}`, "waveform", revSlider);
      reverbAdjusting = false;
    });
  }
  if (revToggle) {
    revToggle.addEventListener("change", () => {
      const level = revSlider ? parseFloat(revSlider.value) : 0.5;
      postSynthSettings(
        { reverb: revToggle.checked, reverb_effect: { level } },
        t(revToggle.checked ? "kioskReverbOn" : "kioskReverbOff"), "waveform", revToggle);
    });
  }

  // Chorus Level & Toggle
  const choSlider = document.getElementById("kiosk-chorus-level");
  const choToggle = document.getElementById("kiosk-chorus-toggle");
  if (choSlider) {
    choSlider.addEventListener("pointerdown", () => { chorusAdjusting = true; });
    choSlider.addEventListener("pointercancel", () => { chorusAdjusting = false; });
    choSlider.addEventListener("input", (e) => {
      chorusAdjusting = true;
      const choText = document.getElementById("chorus-val-text");
      if (choText) choText.textContent = Number(e.target.value).toFixed(2);
    });
    choSlider.addEventListener("change", async (e) => {
      const level = parseFloat(e.target.value);
      await postSynthSettings(
        { chorus: choToggle ? choToggle.checked : true, chorus_effect: { level } },
        `${t("kioskChorus")}: ${level.toFixed(2)}`, "sparkle", choSlider);
      chorusAdjusting = false;
    });
  }
  if (choToggle) {
    choToggle.addEventListener("change", () => {
      const level = choSlider ? parseFloat(choSlider.value) : 0.6;
      postSynthSettings(
        { chorus: choToggle.checked, chorus_effect: { level } },
        t(choToggle.checked ? "kioskChorusOn" : "kioskChorusOff"), "sparkle", choToggle);
    });
  }

  // Reset Effects Button
  const btnResetEffects = document.getElementById("btn-kiosk-reset-effects");
  if (btnResetEffects) {
    btnResetEffects.addEventListener("click", async () => {
      const ok = await postSynthSettings(
        { reverb: true, chorus: true, reverb_effect: { level: 0.5 }, chorus_effect: { level: 0.6 } },
        t("kioskEffectsReset"), "gear", null);
      if (!ok) return;
      reverbAdjusting = false;
      chorusAdjusting = false;
      if (revSlider) revSlider.value = 0.5;
      if (revToggle) revToggle.checked = true;
      if (choSlider) choSlider.value = 0.6;
      if (choToggle) choToggle.checked = true;
      const revText = document.getElementById("reverb-val-text");
      const choText = document.getElementById("chorus-val-text");
      if (revText) revText.textContent = "0.50";
      if (choText) choText.textContent = "0.60";
    });
  }

  // PANIC Button (Stop notes + reset controllers)
  const btnPanic = document.getElementById("btn-panic-stop");
  if (btnPanic) {
    let panicTimeout = null;
    btnPanic.addEventListener("click", async () => {
      const btnText = document.getElementById("panic-btn-text");
      clearTimeout(panicTimeout);
      btnPanic.classList.remove("success");
      if (btnText) btnText.textContent = t("kioskSending");
      try {
        await api("/api/synth/stop-notes", { method: "POST" });
        btnPanic.classList.add("success");
        if (btnText) btnText.textContent = t("kioskPanicDone");
        showKioskNotification(t("kioskPanicDone"), "stop", 2500, "ready");
      } catch (err) {
        if (btnText) btnText.textContent = t("kioskPanicError");
        showError(err);
      }
      panicTimeout = setTimeout(() => {
        btnPanic.classList.remove("success");
        if (btnText) btnText.textContent = t("kioskPanic");
      }, 2500);
    });
  }

  // Sound Test Button
  const btnSoundTest = document.getElementById("btn-sound-test");
  if (btnSoundTest) {
    btnSoundTest.addEventListener("click", async () => {
      btnSoundTest.textContent = t("kioskSoundTestPlaying");
      btnSoundTest.disabled = true;
      const restore = () => {
        btnSoundTest.textContent = t("kioskSoundTest");
        btnSoundTest.disabled = false;
        fetchStatus();
      };
      try {
        await api("/api/audio/test", { method: "POST" });
        const audioDot = document.getElementById("dot-audio");
        if (audioDot) audioDot.className = "act-dot live";
        showKioskNotification(t("kioskSoundTestSent"), "speaker", 2200, "ready");
        setTimeout(restore, 1800);
      } catch (err) {
        showError(err);
        restore();
      }
    });
  }

  // Restart Software Button
  const btnRestartSoftware = document.getElementById("btn-kiosk-restart-software");
  if (btnRestartSoftware) {
    btnRestartSoftware.addEventListener("click", async () => {
      const ok = await askConfirm({
        title: t("kioskRestartSwTitle"),
        body: t("kioskRestartSwBody"),
        confirmLabel: t("restartSoftware"),
      });
      if (!ok) return;
      btnRestartSoftware.textContent = t("kioskRestarting");
      btnRestartSoftware.disabled = true;
      const restore = () => {
        btnRestartSoftware.textContent = t("restartSoftware");
        btnRestartSoftware.disabled = false;
        fetchStatus();
      };
      try {
        await api("/api/synth/restart-software", { method: "POST" });
        showKioskNotification(t("kioskRestarting"), "refresh", 3500, "loading");
        setTimeout(restore, 3000);
      } catch (err) {
        showError(err);
        restore();
      }
    });
  }

  // Reboot Button
  const btnReboot = document.getElementById("btn-open-reboot-modal");
  if (btnReboot) {
    btnReboot.addEventListener("click", async () => {
      const ok = await askConfirm({
        title: t("kioskRebootModalTitle"),
        body: t("kioskRebootModalBody"),
        confirmLabel: t("kioskModalConfirm"),
      });
      if (!ok) return;
      btnReboot.disabled = true;
      try {
        await api("/api/device/reboot", { method: "POST" });
        showToast(t("rebootWorking"));
        setTimeout(() => { btnReboot.disabled = false; }, 60000);
      } catch (err) {
        btnReboot.disabled = false;
        showError(err);
      }
    });
  }

  // --- CONNECTION WIZARD MODAL LOGIC ---
  const connWizardModal = document.getElementById("conn-wizard-modal");
  const btnOpenConnWizard = document.getElementById("btn-open-conn-wizard");
  const btnWizardBack = document.getElementById("btn-wizard-back");
  const btnWizardClose = document.getElementById("btn-wizard-close");
  const wizardStepIndicator = document.getElementById("wizard-step-indicator");
  const wizardContentArea = document.getElementById("wizard-content-area");

  // Scarta le risposte arrivate dopo che l'utente ha cambiato passo
  let wizardRender = 0;

  function closeWizard() {
    connWizardModal.classList.add("hidden");
  }

  if (btnOpenConnWizard && connWizardModal) {
    btnOpenConnWizard.addEventListener("click", () => {
      connWizardModal.classList.remove("hidden");
      showWizardStep1();
      btnWizardClose?.focus({ preventScroll: true });
    });
  }

  btnWizardClose?.addEventListener("click", closeWizard);
  btnWizardBack?.addEventListener("click", () => showWizardStep1());

  function wizardButton(label, onClick, variant = "") {
    const btn = el("button", `kiosk-btn wizard-btn ${variant}`.trim(), label);
    btn.type = "button";
    btn.addEventListener("click", () => onClick(btn));
    return btn;
  }

  function setWizardStep(stepKey, showBack) {
    wizardRender += 1;
    btnWizardBack?.classList.toggle("hidden", !showBack);
    if (wizardStepIndicator) wizardStepIndicator.textContent = t(stepKey);
  }

  // Azione di rete: conferma (se richiesta), chiamata, toast con l'esito
  async function runNetworkAction(btn, { confirm: ask, path, body, success }) {
    if (ask && !(await askConfirm(ask))) return;
    const label = btn.textContent;
    const buttons = wizardContentArea.querySelectorAll("button");
    buttons.forEach((b) => { b.disabled = true; });
    btn.textContent = t("connecting");
    try {
      await api(path, { method: "POST", body });
      closeWizard();
      showToast(success);
      fetchStatus();
    } catch (err) {
      showError(err);
    } finally {
      btn.textContent = label;
      buttons.forEach((b) => { b.disabled = false; });
    }
  }

  function showWizardStep1() {
    if (!wizardContentArea) return;
    setWizardStep("kioskConnWizardStep1", false);
    const list = el("div", "wizard-list");
    list.append(
      wizardButton(t("kioskConnWifiOption"), showWizardStep2Wifi, "kiosk-btn-primary wizard-btn-lg"),
      wizardButton(t("kioskConnLanOption"), showWizardStep2Lan, "wizard-btn-lg"),
    );
    wizardContentArea.replaceChildren(list);
  }

  async function showWizardStep2Wifi() {
    if (!wizardContentArea) return;
    setWizardStep("kioskConnWizardStep2Wifi", true);
    const render = wizardRender;
    wizardContentArea.replaceChildren(el("div", "list-empty", t("kioskWifiSavedLoading")));

    let saved = [];
    let loadError = null;
    try {
      saved = (await api("/api/wifi/saved")).saved || [];
    } catch (err) {
      loadError = err;
    }
    if (render !== wizardRender) return;

    const list = el("div", "wizard-list");
    if (loadError) {
      list.append(el("div", "list-error", loadError.message));
    } else if (!saved.length) {
      list.append(el("div", "list-empty", t("kioskWifiNoSaved")));
    } else {
      list.append(el("div", "wizard-list-title", t("kioskWifiSaved")));
      saved.forEach((net) => {
        const name = net.name;
        const ssid = net.ssid || net.name;
        list.append(wizardButton(`${t("connectTo")} "${ssid}"`, (btn) => runNetworkAction(btn, {
          confirm: {
            title: t("kioskWifiConnectTitle"),
            body: t("kioskWifiConnectBody", { ssid }),
            confirmLabel: t("connect"),
            danger: false,
          },
          path: "/api/wifi/saved/connect",
          body: { name },
          success: t("kioskWifiConnected", { ssid }),
        })));
      });
    }

    list.append(
      el("hr", "wizard-sep"),
      wizardButton(t("kioskHotspotStart"), (btn) => runNetworkAction(btn, {
        confirm: {
          title: t("kioskHotspotTitle"),
          body: t("kioskHotspotBody"),
          confirmLabel: t("kioskHotspotConfirm"),
        },
        path: "/api/wifi/hotspot/start",
        success: t("kioskHotspotStarted"),
      })),
      wizardButton(t("kioskWifiOff"), (btn) => runNetworkAction(btn, {
        confirm: {
          title: t("kioskWifiOffTitle"),
          body: t("kioskWifiOffBody"),
          confirmLabel: t("kioskWifiOff"),
        },
        path: "/api/wifi/disable",
        success: t("kioskWifiOffDone"),
      }), "kiosk-btn-danger"),
    );
    wizardContentArea.replaceChildren(list);
  }

  function showWizardStep2Lan() {
    if (!wizardContentArea) return;
    setWizardStep("kioskConnWizardStep2Lan", true);
    const list = el("div", "wizard-list");
    list.append(
      wizardButton(t("kioskLanDhcp"), (btn) => runNetworkAction(btn, {
        confirm: {
          title: t("kioskLanDhcpTitle"),
          body: t("kioskLanDhcpBody"),
          confirmLabel: t("kioskLanDhcpConfirm"),
        },
        path: "/api/network/lan-direct/stop",
        success: t("kioskLanDhcpDone"),
      }), "kiosk-btn-primary wizard-btn-lg"),
      wizardButton(t("kioskLanDirect"), (btn) => runNetworkAction(btn, {
        confirm: {
          title: t("kioskLanDirectTitle"),
          body: t("kioskLanDirectBody"),
          confirmLabel: t("kioskLanDirectConfirm"),
        },
        path: "/api/network/lan-direct/start",
        success: t("kioskLanDirectDone"),
      }), "wizard-btn-lg"),
    );
    wizardContentArea.replaceChildren(list);
  }

  // --- VERSION ---

  async function fetchVersion() {
    try {
      const { version } = await api("/api/version");
      const verText = document.getElementById("kiosk-version-text");
      if (verText && version) verText.textContent = `v${version}`;
    } catch {
      /* resta il segnaposto */
    }
  }

  // --- INITIAL STARTUP & POLLING ---
  document.documentElement.lang = getLang();
  applyI18n();
  if (btnSoundTest) btnSoundTest.textContent = t("kioskSoundTest");
  if (btnRestartSoftware) btnRestartSoftware.textContent = t("restartSoftware");
  fetchVersion();
  fetchStatus();
  fetchSoundfonts();
  fetchAudioDevices();
  fetchDeviceStats();

  setInterval(fetchStatus, 3000);
  setInterval(fetchDeviceStats, 3000);
});
