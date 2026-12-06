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

function channelStrip(index, mixer) {
  const card = makeCard("channel-template", "channels", index, mixer);
  const number = index + 1;
  const range = card.querySelector("input");
  const kind = card.querySelector("select");
  const output = card.querySelector("output");
  const pickupHint = card.querySelector(".pickup-hint");
  const pickupPosition = pickupHint.querySelector("span");
  const mute = card.querySelector(".mute");
  const program = card.querySelector(".link");
  let pending = 0;
  let dragging = false;
  let assigned = false;
  let confirmed = 0;
  card.querySelector("small").textContent = "КАНАЛ " + number;
  range.setAttribute("aria-label", "Громкость канала " + number);
  pickupHint.id = "pickup-hint-" + number;
  kind.setAttribute("aria-label", "Назначение канала " + number);

  function showLevel(value) {
    range.value = value;
    range.setAttribute("aria-valuetext", value + "%");
    card.style.setProperty("--level", value + "%");
    output.textContent = assigned ? value : "—";
    output.nextElementSibling.hidden = !assigned;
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
    const pickup = channel.pickup;
    pickupHint.hidden = !pickup;
    if (pickup) {
      const up = pickup.direction === "up";
      pickupPosition.textContent = pickup.position + "%";
      pickupHint.setAttribute("aria-label", "Положение физического ползунка " + pickup.position + "%. "
        + (up ? "Поднимите" : "Опустите") + " его до " + confirmed + "%.");
      range.setAttribute("aria-describedby", pickupHint.id);
    } else {
      range.removeAttribute("aria-describedby");
    }
    card.classList.toggle("free", !assigned);
    card.querySelector("h3").textContent = channel.name;
    kind.value = channel.kind;
    program.hidden = !channel.application_enabled;
    program.disabled = !channel.application_enabled;
    range.disabled = mute.disabled = !assigned;
    const muteAction = channel.muted ? "Включить звук" : "Заглушить";
    mute.querySelector("span").textContent = muteAction;
    mute.querySelector("use").setAttribute("href", channel.kind === "microphone" ? "#mic" : "#speaker");
    mute.setAttribute("aria-pressed", String(channel.muted));
    mute.setAttribute("aria-label", muteAction + ", канал " + number);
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

function connectMixer(channel) {
  const mixer = channel.objects.mixer;
  const strips = mixer.state.channels.map((_, i) => channelStrip(i, mixer));
  const pads = mixer.state.sound_order.map(i => [i, soundPad(i, mixer)]);
  const presets = mixer.state.presets.map((_, i) => presetCard(i, mixer));
  function render() {
    const state = mixer.state;
    document.getElementById("channels").style.setProperty("--pickup-color", state.pickup_color);
    strips.forEach((update, i) => update(state.channels[i]));
    pads.forEach(([i, update]) => update(state.sounds[i], state.playing.includes(i), state.active_voice_effect === i));
    presets.forEach((update, i) => update(state.presets[i]));
  }
  mixer.state_changed.connect(render);
  const save = document.getElementById("save");
  save.addEventListener("click", () => mixer.activate("save", 0));
  render();
  save.disabled = false;
}

if (typeof QWebChannel === "function" && window.qt?.webChannelTransport) {
  new QWebChannel(qt.webChannelTransport, connectMixer);
} else {
  document.getElementById("connection-error").hidden = false;
}
