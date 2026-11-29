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
  } else if (mode === "file") {
    const path = byId("path"), entries = byId("entries"), drives = byId("drives");
    const open = value => send("open", {path:value});
    byId("up").onclick = () => open("..");
    drives.onchange = () => open(drives.value);
    entries.onchange = () => { path.value = entries.value; };
    entries.ondblclick = () => open(entries.value);
    entries.onkeydown = event => { if (event.key === "Enter" && entries.selectedIndex >= 0) open(entries.value); };
    cancel();
    action("open", "Открыть", () => open(path.value), true);
    let directory;
    refresh = () => {
      const s = state();
      if (directory !== s.directory) {
        directory = s.directory;
        path.value = directory || "";
        entries.replaceChildren(...(s.entries || []).map(e => new Option(e.name + (e.directory ? "/" : ""), e.name)));
        drives.replaceChildren(...(s.drives || []).map(d => new Option(d, d)));
        drives.hidden = !drives.length;
        drives.value = (s.drives || []).find(d => directory?.toLowerCase().startsWith(d.toLowerCase())) || "";
      }
      byId("file-error").textContent = s.error || "";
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
      volume.setAttribute("aria-label", "Громкость канала " + (index + 1));
      volume.oninput = () => { reading.value = volume.value + "%"; };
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
      const choose = button("Импортировать", () => send("import",{index}), "import-" + index);
      el.append(title, choose, clear);
      return sound => {
        title.textContent = (index + 1) + " · " + (sound || "Пусто");
        choose.textContent = sound ? "Заменить" : "Импортировать";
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
