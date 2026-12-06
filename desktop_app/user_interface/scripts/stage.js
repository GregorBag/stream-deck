"use strict";

function makeCard(template, container, index, mixer) {
  const card = document.getElementById(template).content.firstElementChild.cloneNode(true);
  card.dataset.index = index;
  for (const button of card.querySelectorAll("[data-action]")) {
    button.addEventListener("click", () => mixer.activate(button.dataset.action, index));
  }
  document.getElementById(container).append(card);
  return card;
}

function addFader(card, number) {
  const fader = document.getElementById("fader-template").content.firstElementChild.cloneNode(true);
  card.querySelector(".reading").after(fader);
  const range = fader.querySelector("input");
  range.setAttribute("aria-label", "Громкость канала " + number);
  return range;
}

function showFaderLevel(card, range, output, value, available, placeholder = "—") {
  range.value = value;
  range.setAttribute("aria-valuetext", available ? value + "%" : "Громкость неизвестна");
  card.style.setProperty("--level", value + "%");
  output.textContent = available ? value : placeholder;
  output.nextElementSibling.hidden = !available;
}

function showPickup(range, hint, pickup, target) {
  hint.hidden = !pickup;
  if (pickup) {
    hint.querySelector("span").textContent = pickup.position + "%";
    const direction = pickup.direction === "up" ? "Поднимите" : "Опустите";
    hint.setAttribute("aria-label", `Положение физического ползунка ${pickup.position}%. ${direction} его до ${target}%.`);
    range.setAttribute("aria-describedby", hint.id);
  } else {
    range.removeAttribute("aria-describedby");
  }
}

function addMute(card, onClick) {
  const mute = document.getElementById("mute-template").content.firstElementChild.cloneNode(true);
  mute.addEventListener("click", onClick);
  card.append(mute);
  return mute;
}

function showMute(mute, muted, channelLabel) {
  const action = muted ? "Включить звук" : "Заглушить";
  mute.querySelector("span").textContent = action;
  mute.setAttribute("aria-pressed", String(Boolean(muted)));
  mute.setAttribute("aria-label", action + ", " + channelLabel);
}

function channelStrip(index, mixer) {
  const card = makeCard("channel-template", "channels", index, mixer);
  const number = index + 1;
  const range = addFader(card, number);
  const kind = card.querySelector("select");
  const output = card.querySelector("output");
  const pickupHint = card.querySelector(".pickup-hint");
  const mute = addMute(card, () => mixer.activate("mute", index));
  const program = card.querySelector(".link");
  let pending = 0;
  let dragging = false;
  let assigned = false;
  let confirmed = 0;
  card.querySelector("small").textContent = "КАНАЛ " + number;
  pickupHint.id = "pickup-hint-" + number;
  kind.setAttribute("aria-label", "Назначение канала " + number);

  function showLevel(value) {
    showFaderLevel(card, range, output, value, assigned);
  }
  function syncLevel() {
    if (!assigned || (!dragging && pending === 0)) showLevel(confirmed);
  }
  range.addEventListener("pointerdown", () => { dragging = true; });
  function endDrag() {
    dragging = false;
    syncLevel();
  }
  range.addEventListener("lostpointercapture", endDrag);
  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", endDrag);
  range.addEventListener("input", () => {
    const value = range.valueAsNumber;
    showLevel(value);
    pending++;
    mixer.set_volume(index, value);
  });
  mixer.volume_confirmed.connect((channelIndex, accepted) => {
    if (channelIndex !== index) return;
    pending--;
    confirmed = accepted;
    syncLevel();
  });
  kind.addEventListener("change", () => {
    const requested = kind.value;
    // Choosing a program can open a native dialog and be cancelled.
    kind.value = mixer.state.channels[index].kind;
    mixer.set_kind(index, requested);
  });
  return channel => {
    assigned = channel.assigned;
    confirmed = channel.volume;
    showPickup(range, pickupHint, channel.pickup, confirmed);
    card.classList.toggle("free", !assigned);
    card.querySelector("h3").textContent = channel.name;
    kind.value = channel.kind;
    program.hidden = !channel.application_enabled;
    program.disabled = !channel.application_enabled;
    range.disabled = mute.disabled = !assigned;
    mute.querySelector("use").setAttribute("href", channel.kind === "microphone" ? "#mic" : "#speaker");
    showMute(mute, channel.muted, "канал " + number);
    card.querySelector(".availability").textContent = channel.availability_text;
    syncLevel();
  };
}

function soundPad(index, mixer) {
  const card = makeCard("sound-template", "sounds", index, mixer);
  const play = card.querySelector("[data-action=play]");
  const soundTitle = play.querySelector(".sound-title");
  const clear = card.querySelector("[data-action=clear]");
  const assignment = card.querySelector(".sound-assignment");
  const number = mixer.state.sounds[index].number;
  const description = card.querySelector("small");
  const indicator = card.querySelector(".playing-label");
  const statusDot = indicator.querySelector(".status-dot");
  const longLabel = indicator.querySelector(".long-label");
  const shortLabel = indicator.querySelector(".short-label");
  clear.setAttribute("aria-label", "Очистить назначение кнопки " + number);
  card.addEventListener("click", event => {
    if (!play.disabled && !event.target.closest("button, select")) play.click();
  });
  assignment.addEventListener("change", () => {
    const kind = assignment.value;
    assignment.value = "";
    if (kind) mixer.import_sound(index, kind);
  });
  return (sound, playing, effectActive) => {
    const active = sound.voice_effect ? effectActive : playing;
    card.classList.toggle("empty", !sound.assigned);
    card.classList.toggle("active", active);
    const kind = sound.voice_effect ? "Голосовой эффект" : "Звук";
    description.textContent = sound.assigned ? kind : "";
    indicator.hidden = !active;
    statusDot.hidden = !sound.voice_effect;
    longLabel.hidden = shortLabel.hidden = sound.voice_effect;
    indicator.setAttribute("aria-label", sound.voice_effect ? "Эффект включён" : "Воспроизводится");
    soundTitle.textContent = sound.name;
    if (sound.voice_effect) {
      play.setAttribute("aria-label", "Переключить эффект голоса: " + sound.name);
      play.setAttribute("aria-pressed", effectActive);
    } else {
      play.setAttribute("aria-label", "Воспроизвести звук " + number + ": " + sound.name);
      play.removeAttribute("aria-pressed");
    }
    play.disabled = clear.disabled = !sound.assigned;
    const label = sound.assigned ? "Заменить" : "Добавить";
    assignment.options[0].text = label;
    assignment.setAttribute("aria-label", label + " назначение кнопки " + number);
  };
}

function presetCard(index, mixer) {
  const card = makeCard("preset-template", "presets", index, mixer);
  const load = card.querySelector("[data-action=load]");
  card.querySelector("small").textContent = "ПРЕСЕТ " + (index + 1);
  card.querySelector("[data-action=edit]").setAttribute("aria-label", "Редактировать пресет " + (index + 1));
  card.addEventListener("click", event => {
    if (!load.disabled && !card.classList.contains("chosen") && !event.target.closest("button")) load.click();
  });
  return preset => {
    card.classList.toggle("empty", !preset.assigned);
    card.classList.toggle("chosen", preset.active);
    card.querySelector(".active-mark").hidden = !preset.active;
    card.querySelector("h3").textContent = preset.name;
    card.querySelector(".summary").textContent = preset.summary;
    for (const button of card.querySelectorAll("button")) button.disabled = !preset.assigned;
    card.querySelector(".actions").hidden = !preset.assigned;
  };
}

function flChannelStrip(index, mixer) {
  const card = makeCard("fl-channel-template", "fl-mixer", index, mixer);
  const number = index + 1;
  const range = addFader(card, number);
  const output = card.querySelector("output");
  const pickupHint = card.querySelector(".pickup-hint");
  const select = card.querySelector("select");
  const mute = addMute(card, () => mixer.set_fl_studio_control("mute", index, 0));
  pickupHint.id = "fl-pickup-hint-" + number;
  card.querySelector("small").textContent = "КАНАЛ " + number;
  select.setAttribute("aria-label", "Назначение канала " + number + " в FL Studio");
  select.replaceChildren(...mixer.state.fl_studio_mixer_tracks.map(track =>
    new Option(track === 0 ? "Master" : "Insert " + track, track)));
  select.addEventListener("change", () => mixer.set_fl_studio_control("mixer_track", index, Number(select.value)));
  range.addEventListener("input", () => {
    showFaderLevel(card, range, output, range.valueAsNumber, true);
    mixer.set_fl_studio_control("volume", index, range.valueAsNumber);
  });
  return ({track, volume, pickup, muted}, midiReady) => {
    select.value = track;
    range.disabled = !midiReady || volume === null;
    mute.disabled = !midiReady || muted === null;
    showFaderLevel(card, range, output, volume ?? 0, midiReady && volume !== null, "…");
    showPickup(range, pickupHint, pickup, volume);
    showMute(mute, muted, select.selectedOptions[0].text);
  };
}

function flNumberCard(container, control, label, index, buttonNumber, mixer) {
  const card = makeCard("fl-number-template", container, index, mixer);
  const input = card.querySelector("input");
  const caption = card.querySelector("label");
  let confirmed;
  input.id = container + "-" + index;
  caption.htmlFor = input.id;
  caption.textContent = label;
  input.setAttribute("aria-label", label + " кнопка " + buttonNumber);
  input.max = mixer.state.fl_studio_max_number;
  input.addEventListener("change", () => {
    if (input.validity.valid) mixer.set_fl_studio_control(control, index, input.valueAsNumber);
    else input.value = confirmed;
  });
  return (value, selected) => {
    if (confirmed !== value) {
      confirmed = value;
      input.value = value;
    }
    if (control === "loop") card.setAttribute("aria-current", String(selected));
  };
}

function connectMixer(channel) {
  const mixer = channel.objects.mixer;
  const strips = mixer.state.channels.map((_, i) => channelStrip(i, mixer));
  const pads = mixer.state.sound_order.map(i => [i, soundPad(i, mixer)]);
  const presets = mixer.state.presets.map((_, i) => presetCard(i, mixer));
  const loops = mixer.state.sound_order.map(i => [i,
    flNumberCard("fl-loops", "loop", "Номер лупа:", i, mixer.state.sounds[i].number, mixer)]);
  const tracks = mixer.state.fl_studio_track_numbers.map((_, i) =>
    flNumberCard("fl-tracks", "track", "Номер дорожки:", i, i + 13, mixer));
  const flStrips = mixer.state.fl_studio_channels.map((_, i) => flChannelStrip(i, mixer));
  const flMixerStatus = document.getElementById("fl-mixer-status");
  const flStudioMode = document.getElementById("fl-studio-mode");
  const save = document.getElementById("save");
  flStudioMode.onclick = () => mixer.activate("fl_studio", 0);

  function render() {
    const state = mixer.state;
    flStudioMode.hidden = !state.has_fl_studio;
    save.hidden = state.fl_studio_enabled;
    document.getElementById("mixer-configuration").hidden = state.fl_studio_enabled;
    document.getElementById("fl-configuration").hidden = !state.fl_studio_enabled;
    flStudioMode.setAttribute("aria-pressed", String(state.fl_studio_enabled));
    flStudioMode.textContent = state.fl_studio_enabled ? "Вернуться в обычный режим" : "Перейти в режим FL Studio";
    loops.forEach(([i, update]) => update(state.fl_studio_loop_numbers[i], state.fl_studio_loop === i));
    tracks.forEach((update, i) => update(state.fl_studio_track_numbers[i]));
    flStrips.forEach((update, i) => update(state.fl_studio_channels[i], state.fl_studio_midi_ready));
    flMixerStatus.hidden = !state.fl_studio_sync_error;
    flMixerStatus.textContent = state.fl_studio_sync_error;
    document.querySelector(".configuration-main").style.setProperty("--pickup-color", state.pickup_color);
    strips.forEach((update, i) => update(state.channels[i]));
    pads.forEach(([i, update]) => update(state.sounds[i], state.playing.includes(i), state.active_voice_effect === i));
    presets.forEach((update, i) => update(state.presets[i]));
  }
  mixer.state_changed.connect(render);
  save.addEventListener("click", () => mixer.activate("save", 0));
  render();
  save.disabled = false;
}

if (typeof QWebChannel === "function" && window.qt?.webChannelTransport) {
  new QWebChannel(qt.webChannelTransport, connectMixer);
} else {
  document.getElementById("connection-error").hidden = false;
}
