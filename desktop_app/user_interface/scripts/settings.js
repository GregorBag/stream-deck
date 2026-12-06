"use strict";

new QWebChannel(qt.webChannelTransport, ({objects: {panel}}) => {
  const byId = id => document.getElementById(id);
  const colors = [
    ["Звуковая кнопка", [["sound_ready", "Настроена"], ["sound_playing", "Воспроизводится"], ["sound_unassigned", "Не назначена"]]],
    ["Голосовой эффект", [["voice_effect_active", "Активен"], ["voice_effect_ready", "Не активен"]]],
    ["Состояние канала", [["mute_active", "Активен"], ["mute_muted", "Заглушён"], ["mute_unassigned", "Не активен"],
      ["fader_pickup", "Ползунок не совпадает"]]],
    ["Пресет", [["preset_active", "Активен"], ["preset_saved", "Сохранён"], ["preset_empty", "Пустой"]]],
    ["Периметр", [["perimeter", "Постоянный цвет"]]],
    ["Луп", [["fl_loop_selected", "Выбран"], ["fl_loop_ready", "Доступен"]]],
    ["Дорожка", [["fl_track_active", "Активна"]]],
    ["Состояние канала", [["fl_channel_active", "Активен"], ["fl_channel_muted", "Заглушён"],
      ["fl_fader_pickup", "Ползунок не совпадает"]]],
    ["Периметр", [["fl_perimeter", "Постоянный цвет"]]],
  ];
  const colorFields = new Map();
  function setColor(button, value) {
    button.value = value;
    button.style.setProperty("--swatch", value);
  }
  for (const [group, entries] of colors) {
    const row = document.createElement("div");
    row.className = "color-group";
    row.setAttribute("role", "group");
    const heading = document.createElement("h4");
    heading.id = "colors-" + entries[0][0];
    heading.textContent = group;
    row.setAttribute("aria-labelledby", heading.id);
    const fields = document.createElement("div");
    fields.className = "colors";
    for (const [name, caption] of entries) {
      const button = document.createElement("button");
      button.id = name;
      button.className = "color";
      const label = document.createElement("span");
      label.textContent = caption;
      button.append(label);
      button.setAttribute("aria-label", group + " — " + caption);
      button.onclick = () => panel.choose_color(name);
      colorFields.set(name, button);
      fields.append(button);
    }
    if (entries[0][0] === "perimeter") {
      fields.append(byId("lighting-use-common-label"));
    }
    row.append(heading, fields);
    byId(entries[0][0].startsWith("fl_") ? "fl-palette" : "palette").append(row);
  }
  function options(id, items, selected) {
    const select = byId(id);
    const key = JSON.stringify(items);
    if (select.dataset.options !== key) {
      select.replaceChildren(...items.map(item => new Option(item.text, item.value)));
      select.dataset.options = key;
    }
    select.value = selected;
  }
  function level(id, value) {
    const input = byId(id);
    input.value = value;
    updateSliderProgress(input);
    input.nextElementSibling.value = value + "%";
  }
  let revision = -1;
  const calibrationSteps = {
    START: ["Начать калибровку", ""],
    LOW: ["Запомнить минимум", "Опустите все четыре ползунка вниз до упора."],
    HIGH: ["Запомнить максимум", "Поднимите все четыре ползунка вверх до упора."],
  };
  function render() {
    const s = panel.state;
    byId("autostart").checked = s.autostart;
    byId("connection").hidden = !s.has_panel;
    byId("calibration").hidden = !s.has_panel;
    const [caption, instructions] = calibrationSteps[s.calibration_step];
    const action = byId("calibration-action");
    action.textContent = caption;
    action.disabled = !s.calibration_available || s.calibration_busy;
    const calibrationInstructions = byId("calibration-instructions");
    calibrationInstructions.hidden = !instructions;
    calibrationInstructions.textContent = instructions;
    const cancel = byId("calibration-cancel");
    cancel.hidden = s.calibration_step === "START";
    cancel.disabled = s.calibration_busy;
    const calibrationStatus = byId("calibration-status");
    calibrationStatus.hidden = !s.calibration_message;
    calibrationStatus.textContent = s.calibration_message;
    options("port", s.ports, s.port);
    byId("disconnect").disabled = !s.disconnect;
    byId("panel-status").textContent = s.connection;
    byId("routing").hidden = s.fl_studio_enabled || !s.routing;
    byId("startup").hidden = s.fl_studio_enabled;
    byId("fl-script").hidden = !s.fl_script;
    if (s.fl_script) {
      byId("fl-script-status").textContent = s.fl_script.message;
      byId("fl_script_install").disabled = !s.fl_script.can_install;
    }
    if (s.routing) {
      options("input_device", s.routing.inputs, s.routing.input_device);
      options("monitor_device", s.routing.monitors, s.routing.monitor_device);
      for (const id of ["microphone_gain", "sound_gain"]) {
        if (!byId(id).matches(":active")) level(id, s.routing[id]);
      }
    }
    byId("microphone-status").textContent = s.microphone;
    byId("lighting").hidden = !s.lighting;
    if (s.lighting && revision !== s.revision) {
      revision = s.revision;
      const unlocked = s.lighting.unlocked;
      const lock = byId("brightness-lock");
      lock.setAttribute("aria-pressed", String(unlocked));
      lock.title = unlocked ? "Ограничить яркость до 50%" : "Разрешить яркость до 100%";
      byId("brightness").max = unlocked ? 100 : 50;
      level("brightness", s.lighting.brightness);
      options("lighting_slot", s.lighting.options, s.lighting.slot);
      byId("lighting-palette-row").hidden = s.fl_studio_enabled;
      byId("palette").hidden = s.fl_studio_enabled;
      byId("fl-palette").hidden = !s.fl_studio_enabled;
      byId("lighting-use-common-label").hidden = s.fl_studio_enabled || !s.lighting.slot;
      byId("lighting_use_common").checked = s.lighting.use_common;
      for (const [name, button] of colorFields) {
        const color = s.lighting.colors[name];
        if (color !== undefined) setColor(button, color);
        button.disabled = s.lighting.use_common;
      }
    }
  }
  for (const id of ["port", "input_device", "monitor_device", "microphone_gain", "sound_gain", "brightness", "lighting_slot"]) {
    byId(id).onchange = () => panel.change(id, byId(id).value);
  }
  for (const id of ["microphone_gain", "sound_gain", "brightness"]) {
    byId(id).oninput = () => {
      level(id, byId(id).valueAsNumber);
    };
  }
  for (const id of ["connect", "disconnect", "refresh"]) {
    byId(id).onclick = () => panel.change(id, id === "connect" ? byId("port").value : "");
  }
  byId("autostart").onchange = () => panel.change("autostart", String(byId("autostart").checked));
  byId("lighting_use_common").onchange = () => panel.change("lighting_use_common", String(byId("lighting_use_common").checked));
  byId("calibration-action").onclick = () => panel.change("calibration", panel.state.calibration_step);
  byId("calibration-cancel").onclick = () => panel.change("calibration", "CANCEL");
  byId("brightness-lock").onclick = () => panel.change("brightness_lock", "");
  for (const id of ["fl_script_directory", "fl_script_install"]) {
    byId(id).onclick = () => panel.change(id, "");
  }
  panel.state_changed.connect(render);
  render();
  document.body.dataset.ready = "true";
});
