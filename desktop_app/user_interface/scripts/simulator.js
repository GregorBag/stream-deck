"use strict";

new QWebChannel(qt.webChannelTransport, ({objects: {panel}}) => {
  function makeButton(parent, action, index) {
    const button = document.createElement("button");
    button.onclick = () => panel.control(action, index, 0);
    document.getElementById(parent).append(button);
    return button;
  }
  const pads = panel.state.order.map(index => {
    const button = makeButton("sounds", "sound", index);
    button.className = "pad";
    button.dataset.index = index;
    const label = document.createElement("small");
    const name = document.createElement("strong");
    button.append(label, name);
    return {button, index, name, label};
  });
  const presets = Array.from({length: 4}, (_, i) => makeButton("presets", "preset", i));
  const strips = presets.map((_, i) => {
    const card = document.querySelector("#channel").content.firstElementChild.cloneNode(true);
    document.querySelector("#channels").append(card);
    card.querySelector("small").textContent = "КАНАЛ " + (i + 1);
    const input = card.querySelector("input");
    input.setAttribute("aria-label", "Положение ручки канала " + (i + 1));
    const mute = card.querySelector(".mute");
    mute.onclick = () => panel.control("mute", i, 0);
    let dragging = false;
    function position(percent) {
      input.value = percent;
      input.setAttribute("aria-valuetext", percent + "%");
      card.style.setProperty("--level", percent + "%");
    }
    input.onpointerdown = () => { dragging = true; };
    input.onlostpointercapture = () => { dragging = false; render(); };
    window.addEventListener("blur", () => { dragging = false; render(); });
    input.oninput = () => {
      position(input.valueAsNumber);
      panel.control("slider", i, input.valueAsNumber);
    };
    return state => {
      const c = state.channels[i];
      const assigned = c && c.kind !== "unassigned";
      const title = card.querySelector("h3");
      title.textContent = c?.name ?? "Не назначен";
      card.querySelector("output").textContent = assigned ? c.volume : "—";
      card.querySelector(".reading span").hidden = !assigned;
      input.disabled = mute.disabled = !assigned || state.paused;
      card.classList.toggle("free", !assigned);
      if (!dragging || input.disabled) position(state.physical ? state.positions[i] : c?.volume ?? 0);
      card.querySelector(".target").hidden = !(assigned && state.physical && state.pickup[i]);
      card.style.setProperty("--goal", (c?.volume ?? 0) + "%");
      mute.setAttribute("aria-pressed", String(Boolean(c?.muted)));
      mute.lastElementChild.textContent = c?.muted ? "Включить звук" : "Заглушить";
      mute.querySelector("use").setAttribute("href", c?.kind === "microphone" ? "#mic" : "#speaker");
    };
  });
  const pause = document.querySelector("#pause");
  pause.onchange = () => panel.control("pause", 0, Number(pause.checked));
  function render() {
    const state = panel.state;
    pause.checked = state.paused;
    document.querySelector("#mode").hidden = !state.physical;
    document.querySelector("#status").textContent = state.status;
    strips.forEach(update => update(state));
    pads.forEach(({button, index, name, label}) => {
      const sound = state.sounds[index];
      const effectActive = state.active_voice_effect === index;
      button.disabled = state.paused || !sound?.assigned;
      button.classList.toggle("empty", !sound?.assigned);
      button.classList.toggle("effect-ready", Boolean(sound?.voice_effect && !effectActive));
      button.classList.toggle("effect-active", Boolean(sound?.voice_effect && effectActive));
      if (sound?.voice_effect) button.setAttribute("aria-pressed", effectActive);
      else button.removeAttribute("aria-pressed");
      label.textContent = sound ? "Кнопка " + sound.number : "";
      name.textContent = sound?.name || "";
    });
    presets.forEach((button, i) => {
      const active = state.active_slot === i + 1;
      button.className = active ? "preset chosen" : "preset";
      button.textContent = (active ? "✓ " : "") + "Пресет " + (i + 1);
      button.disabled = state.paused;
    });
  }
  panel.state_changed.connect(render);
  render();
  document.body.dataset.ready = "true";
});
