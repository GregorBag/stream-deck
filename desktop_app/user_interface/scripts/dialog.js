"use strict";

new QWebChannel(qt.webChannelTransport, ({objects: {panel}}) => {
  const byId = id => document.getElementById(id);
  const send = (action, data = {}) => panel.act(action, data);
  const state = () => panel.state;
  const mode = state().mode;
  document.body.dataset.mode = mode;
  byId(mode).hidden = false;
  document.querySelector("h1").textContent = state().title;
  function button(text, click, id) {
    const b = document.createElement("button");
    b.textContent = text;
    b.onclick = click;
    b.id = id;
    return b;
  }
  function action(id, text, click, primary = false) {
    const b = button(text, click, id);
    b.classList.toggle("primary", primary);
    byId("actions").append(b);
    return b;
  }
  function cancel() { action("cancel", "Отмена", () => send("cancel")); }
  let refresh = () => {};
  if (mode === "prompt") {
    byId("message").textContent = state().message;
    const actions = state().actions;
    actions.forEach(({id, text}, i) => {
      const b = action(id, text, () => send(id), i === actions.length - 1);
      if (actions.length === 3 && i === 0) b.classList.add("separate");
    });
    byId(state().focus).focus();
  } else if (mode === "color") {
    cancel();
    const apply = action("apply", "Применить", () => send("apply", {color: selected()}), true);
    const selected = setupColorPicker(state().color, apply);
  } else if (mode === "preset") {
    const slot = byId("slot"), name = byId("name");
    cancel();
    const save = action("save", "Сохранить", () => send("save", {index:slot.selectedIndex, name:name.value}), true);
    name.oninput = () => { save.disabled = !name.value.trim(); };
    slot.onchange = () => { name.value = state().names[slot.selectedIndex] || ""; name.oninput(); };
    refresh = () => {
      slot.replaceChildren(...state().names.map((n, i) => new Option("Пресет " + (i + 1) + " — " + (n || "Пусто"), i)));
      slot.onchange();
    };
  } else if (mode === "voice-effect") {
    const effect = byId("effect-kind"), pitch = byId("effect-pitch");
    const reading = byId("effect-pitch-value");
    const {effects, min_pitch, max_pitch} = state();
    for (const {id, name} of effects) effect.add(new Option(name, id));
    if (state().effect) effect.value = state().effect;
    pitch.min = min_pitch;
    pitch.max = max_pitch;
    pitch.value = state().pitch;
    pitch.oninput = () => {
      updateSliderProgress(pitch);
      const value = pitch.valueAsNumber;
      reading.value = value === 0 ? "Исходная" : `${value > 0 ? "+" : "−"}${Math.abs(value)} полут.`;
      pitch.setAttribute("aria-valuetext", reading.value);
    };
    pitch.oninput();
    cancel();
    action("assign", "Назначить", () => send("assign", {effect:effect.value, pitch:pitch.valueAsNumber}), true);
    effect.focus();
  } else if (mode === "application") {
    const apps = byId("apps"), search = byId("search");
    cancel();
    const other = action("other", "Другая программа", () => send("installed"));
    const browse = action("browse", "Указать .exe вручную", () => send("browse"));
    const select = action("select", "Выбрать", () => send("select", {index:Number(apps.value)}), true);
    apps.onchange = () => { select.disabled = apps.selectedIndex < 0; };
    apps.ondblclick = () => select.click();
    apps.onkeydown = event => { if (event.key === "Enter") select.click(); };
    search.oninput = () => {
      const query = search.value.toLowerCase();
      apps.replaceChildren();
      state().items.forEach((item, i) => {
        if ([item.name, item.stem].some(s => s.toLowerCase().includes(query)))
          apps.add(new Option(item.name + " — " + item.path, i));
      });
      apps.onchange();
    };
    refresh = () => {
      const installed = state().installed;
      byId("catalog-title").textContent = installed ? "Установленные программы" : "Открытые программы";
      other.hidden = installed;
      browse.hidden = search.hidden = !installed;
      search.oninput();
      if (installed) search.focus();
    };
  } else if (mode === "editor") {
    const name = byId("edit-name");
    const kinds = [["unassigned","Не назначен"], ["master","Общая громкость"], ["application","Программа"], ["microphone","Микрофон"]];
    cancel();
    action("save", "Сохранить", () => send("save", {name:name.value}), true);
    function card(parent) {
      const el = document.createElement("div");
      el.className = "edit-card";
      byId(parent).append(el);
      return el;
    }
    const channels = Array.from({length:4}, (_, index) => {
      const el = card("edit-channels");
      const title = document.createElement("b");
      title.textContent = "Канал " + (index + 1);
      const kind = document.createElement("select");
      kind.id = "kind-" + index;
      kind.setAttribute("aria-label", title.textContent);
      kinds.forEach(([value,text]) => kind.add(new Option(text,value)));
      kind.onchange = () => send("kind", {index,value:kind.value});
      const app = button("Выбрать программу", () => send("application",{index}), "app-" + index);
      const volume = document.createElement("input"), reading = document.createElement("output");
      volume.type = "range"; volume.id = "volume-" + index;
      volume.className = "horizontal-slider";
      volume.setAttribute("aria-label", "Громкость канала " + (index + 1));
      volume.oninput = () => {
        updateSliderProgress(volume);
        reading.value = volume.value + "%";
      };
      volume.onchange = () => send("volume", {index,value:volume.valueAsNumber});
      const mute = button("Mute", () => send("mute",{index}), "mute-" + index);
      el.append(title, kind, app, reading, volume, mute);
      return c => {
        kind.value = c.channel_kind;
        app.disabled = c.channel_kind !== "application";
        app.textContent = c.display_name || c.application_path || "Выбрать программу";
        app.setAttribute("aria-description", c.application_path || "");
        volume.value = Math.round(c.volume * 100); volume.oninput();
        volume.disabled = mute.disabled = c.channel_kind === "unassigned";
        mute.setAttribute("aria-pressed", c.muted);
        mute.textContent = c.muted ? "Включить звук" : "Заглушить";
      };
    });
    const sounds = Array.from({length:8}, (_, index) => {
      const el = card("edit-sounds"), title = document.createElement("b");
      const clear = button("Очистить", () => send("clear",{index}), "clear-" + index);
      const choose = document.createElement("select");
      choose.id = "import-" + index;
      const placeholder = new Option("Добавить", "", true, true);
      placeholder.disabled = true;
      placeholder.hidden = true;
      choose.add(placeholder);
      choose.add(new Option("Звук из файла", "sound"));
      choose.add(new Option("Эффект голоса", "effect"));
      choose.onchange = () => {
        const kind = choose.value;
        choose.value = "";
        if (kind) send("import", {index, kind});
      };
      el.append(title, choose, clear);
      return sound => {
        title.textContent = (index + 1) + " · " + (sound || "Пусто");
        placeholder.text = sound ? "Заменить" : "Добавить";
        choose.setAttribute("aria-label", placeholder.text + " назначение кнопки " + (index + 1));
        clear.disabled = !sound;
      };
    });
    let named = false;
    refresh = () => {
      const s = state();
      if (!named && s.name !== undefined) { name.value = s.name; named = true; }
      s.channels?.forEach((c,i) => channels[i](c));
      s.sounds?.forEach((sound,i) => sounds[i](sound));
    };
  }
  panel.state_changed.connect(refresh);
  refresh();
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); send("cancel"); }
    if (event.key === "Enter" && event.target.tagName !== "BUTTON" && event.target.tagName !== "SELECT") {
      event.preventDefault();
      (mode === "prompt" ? byId(state().focus) : document.querySelector("#actions .primary"))?.click();
    }
  });
  document.body.dataset.ready = "true";
});
