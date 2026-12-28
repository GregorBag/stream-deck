"use strict";

window.parent.connectSettings(window, panel => {
  const byId = id => document.getElementById(id);
  const colors = [
    ["Звуковая кнопка", [["sound_ready", "Настроена"], ["sound_playing", "Воспроизводится"], ["sound_unassigned", "Не назначена"]]],
    ["Пуск / пауза", [["media_ready", "Обычный цвет"], ["media_pressed", "При нажатии"]]],
    ["Голосовой эффект", [["voice_effect_active", "Активен"], ["voice_effect_ready", "Не активен"]]],
    ["Состояние канала", [["mute_active", "Активен"], ["mute_muted", "Заглушён"], ["mute_unassigned", "Не активен"]]],
    ["Пресет", [["preset_active", "Активен"], ["preset_saved", "Сохранён"], ["preset_empty", "Пустой"]]],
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
    for (const [name, caption] of entries) addColor(fields, group, name, caption);
    row.append(heading, fields);
    byId("palette").append(row);
  }
  function addColor(fields, group, name, caption) {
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
  addColor(byId("perimeter-colors"), "Периметр", "perimeter", "Основной цвет");
  addColor(byId("perimeter-colors"), "Периметр", "perimeter_secondary", "Второй цвет");

  const preview = byId("perimeter-preview");
  let previewKey, visible = false;
  const animations = [];
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    for (const animation of animations) {
      if (visible) animation.play();
      else animation.pause();
    }
  }).observe(preview);

  async function drawPreview(colors, brightness) {
    const key = JSON.stringify([colors.perimeter, colors.perimeter_secondary,
      colors.perimeter_mode, colors.perimeter_speed, brightness]);
    if (key === previewKey) return;
    previewKey = key;
    const [duration, frames] = await panel.preview(colors, brightness);
    if (previewKey !== key) return;
    for (const animation of animations) animation.cancel();
    animations.length = 0;
    Array.from(preview.children).forEach((lamp, i) => {
      const color = frames.map(frame => "rgb(" + frame[i].join(",") + ")");
      lamp.style.color = color[0];
      if (colors.perimeter_mode !== "static" && brightness > 0) {
        const animation = lamp.animate({color}, {duration, iterations: Infinity});
        if (!visible) animation.pause();
        animations.push(animation);
      }
    });
  }

  function renderPerimeter({colors, brightness, use_common}) {
    const mode = byId("perimeter_mode");
    mode.value = colors.perimeter_mode;
    mode.disabled = use_common;
    byId("perimeter-colors").hidden = mode.value === "spectrum";
    byId("perimeter_secondary").hidden = mode.value !== "garland";
    byId("speed-row").hidden = mode.value === "static";
    byId("perimeter_speed").disabled = use_common;
    level("perimeter_speed", colors.perimeter_speed);
    drawPreview(colors, brightness);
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
    input.nextElementSibling.value = value + (id === "perimeter_speed" ? " / 10" : "%");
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
      byId("lighting-use-common-label").hidden = !s.lighting.slot;
      byId("lighting_use_common").checked = s.lighting.use_common;
      renderPerimeter(s.lighting);
      for (const [name, button] of colorFields) {
        const color = s.lighting.colors[name];
        if (color !== undefined) setColor(button, color);
        button.disabled = s.lighting.use_common;
      }
    }
  }
  for (const id of ["port", "input_device", "monitor_device", "microphone_gain", "sound_gain", "brightness", "lighting_slot", "perimeter_mode", "perimeter_speed"]) {
    byId(id).onchange = () => panel.change(id, byId(id).value);
  }
  for (const id of ["microphone_gain", "sound_gain", "brightness", "perimeter_speed"]) {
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
  panel.state_changed.connect(render);
  render();
  document.body.dataset.ready = "true";
});
