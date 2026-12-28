"use strict";

const byId = id => document.getElementById(id);
const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
const send = (op, data = {}) => invoke("dispatch", { op, data });
const signal = () => {
  const handlers = [];
  return { connect: fn => handlers.push(fn), fire: (...args) => handlers.forEach(fn => fn(...args)) };
};
const dialogs = new Map();
const emptyPad = () => ({ sound_id: null, display_name: null });
let preferences, selectedPort, slot = 0, unlocked, revision = 0, lastLighting;
let first = true;
const mixer = {
  state_changed: signal(), volume_confirmed: signal(),
  async set_volume(index, value) {
    try { await send("volume", { index, value }); }
    finally { this.volume_confirmed.fire(index, value); }
  },
  async set_kind(index, kind) {
    const c = await channel(kind);
    if (c) await send("channel", { index, value: c });
  },
  async import_sound(index, kind) {
    const pad = await choosePad(kind, this.state.config.active.sound_buttons[index]);
    if (pad) await send("pad", {index, value: pad});
  },
  activate(op, index) {
    if (op === "application") return this.set_kind(index, "application");
    if (op === "save") return savePreset();
    if (op === "edit") return editPreset(index);
    return send(op, { index });
  }
};

function connectDialog(child, attach) {
  attach(dialogs.get(child));
}
function dialog(state, handle) {
  return new Promise(resolve => {
    const box = document.createElement("dialog");
    box.dataset.mode = state.mode;
    const frame = document.createElement("iframe");
    frame.title = state.title;
    box.append(frame);
    document.body.append(box);
    const child = frame.contentWindow;
    const finish = result => {
      dialogs.delete(child);
      box.close();
      box.remove();
      resolve(result);
    };
    const panel = {
      state, state_changed: signal(),
      async act(id, data) {
        if (id === "cancel") return finish(null);
        if (handle && await handle(id, data, panel)) {
          panel.state_changed.fire();
          return;
        }
        finish({ id, ...data });
      }
    };
    dialogs.set(child, panel);
    box.oncancel = event => { event.preventDefault(); finish(null); };
    box.showModal();
    frame.src = "dialog.html";
  });
}
function ask(title, message, choices) {
  const actions = Object.entries(choices).map(([id,text]) => ({id, text}));
  return dialog({mode:"prompt", title, message, actions, focus:actions[0].id});
}
function problem(message) {
  return ask("DJ Poltorashka", String(message), {ok:"Закрыть"});
}
window.addEventListener("unhandledrejection", e => problem(e.reason));
async function channel(kind) {
  const c = {channel_kind:kind,muted:false, application_path:null, display_name:null};
  if (kind !== "application") return c;
  const items = paths => paths.map(path => {
    const stem = path.split("\\").pop().replace(/\.exe$/i, "");
    return {path, name:stem, stem};
  });
  const state = {mode:"application", title:"Выбор программы", items:items(mixer.state.apps)};
  const result = await dialog(state, async (id, data) => {
    if (id === "installed") {
      state.installed = true;
      state.items = items(await invoke("installed"));
      return true;
    }
    if (id === "browse") {
      state.path = await invoke("choose_exe");
      return !state.path;
    }
    state.path = state.items[data.index]?.path;
    return !state.path;
  });
  if (!result) return null;
  c.application_path = state.path;
  c.display_name = items([state.path])[0].name;
  return c;
}
async function choosePad(kind, current) {
  if (kind === "sound") return invoke("choose_sound");
  if (kind === "play_pause") return {play_pause:true, display_name:"Пуск / пауза"};
  const effects = Object.entries({robot:"Робот",radio:"Рация",monster:"Монстр",echo:"Эхо",pitch:"Смена тона"}).map(([id,name])=>({id,name}));
  const answer = await dialog({mode:"voice-effect",title:"Эффект голоса", effects, min_pitch:-12,max_pitch:12,
    effect:current.voice_effect, pitch:current.pitch_semitones || 0});
  if (!answer) return null;
  return {sound_id:null,voice_effect:answer.effect,pitch_semitones:answer.pitch,display_name:effects.find(e=>e.id===answer.effect).name};
}
async function savePreset(exitAfterSave = false) {
  const names = mixer.state.config.presets.map(p => p?.name);
  const a = await dialog({mode:"preset",title:"Сохранить в пресет",names});
  if (!a) return false;
  if (names[a.index] && !await ask("Заменить пресет?",names[a.index],{cancel:"Отмена",replace:"Заменить"})) return false;
  await send(exitAfterSave ? "save_and_exit" : "save", a);
  return true;
}
async function editPreset(index) {
  const config = mixer.state.config;
  const {name, panel: saved} = config.presets[index];
  const panel = structuredClone(config.active_preset_slot === index + 1 ? config.active : saved);
  const state = {mode:"editor",title:"Редактирование пресета", name, channels:panel.channels,
    sounds:panel.sound_buttons.map(s=>s.display_name)};
  const result = await dialog(state, async (id, data) => {
    const i = data.index;
    if (id === "save") {
      if (!data.name.trim()) { await problem("Введите название пресета"); return true; }
      return false;
    }
    if (id === "kind" || id === "application") {
      const c = await channel(id === "kind" ? data.value : "application");
      if (c) panel.channels[i]=c;
    } else if (id === "mute") panel.channels[i].muted = !panel.channels[i].muted;
    else if (id === "clear" || id === "import") {
      const pad = id === "clear" ? emptyPad() : await choosePad(data.kind, panel.sound_buttons[i]);
      if (pad) { panel.sound_buttons[i]=pad; state.sounds[i]=pad.display_name; }
    }
    return true;
  });
  if (result) await send("edit", {index,name:result.name,panel});
}
function settingsState() {
  const m=mixer.state, s=m.settings;
  const use_common = !!slot && (!s.slots[slot-1] || !!s.slots[slot-1].use_common);
  const colors = !slot || use_common ? s.common : s.slots[slot-1];
  const options = [{value:0,text:"Общая палитра"}, ...m.presets.map((p,i)=>({value:i+1,text:"Пресет "+(i+1)+" — "+p.name}))];
  const ports=[{value:"auto",text:"Автоматически (CH340)"}, ...m.ports.map(value=>({value,text:value}))];
  const port=selectedPort || s.port || "auto";
  if (!ports.some(p=>p.value===port)) ports.push({value:port,text:port+" (недоступен)"});
  const lighting={options,slot,use_common,colors,brightness:s.brightness,unlocked};
  const key=JSON.stringify(lighting);
  if (lastLighting!==key) {lastLighting=key;revision++;}
  return {...m,port,ports,has_panel:true,disconnect:!!s.port,calibration_available:m.connected,revision,lighting};
}
function connectSettings(child, attach) {
  if (child!==byId("preferences").contentWindow) return;
  preferences = {
    get state(){return settingsState();},
    state_changed:signal(),
    preview(palette, brightness) {
      return invoke("lighting_preview", {palette, brightness});
    },
    async choose_color(key) {
      const color=this.state.lighting.colors[key];
      const result=await dialog({mode:"color",title:"Цвет подсветки",color});
      if (result) await send("color",{index:slot,key,value:result.color});
    },
    change(op,value) {
      if (op==="port") selectedPort=value;
      else if (op==="lighting_slot") slot=Number(value);
      else if (op==="brightness_lock") {
        unlocked=!unlocked;
        if (!unlocked && this.state.lighting.brightness>50) return send("brightness",{value:"50"});
      } else return send(op,{value,index:slot});
      this.state_changed.fire();
    }
  };
  attach(preferences);
}
async function navigate(page) {
  if (page==="exit") {
    if (!mixer.state) return;
    if (mixer.state?.dirty) {
      const result=await ask("Несохранённые изменения","Сохранить текущие настройки в пресет?",{discard:"Не сохранять",cancel:"Отмена",save:"Сохранить"});
      if (!result) return;
      if (result.id==="discard") return send("discard");
      return savePreset(true);
    }
    return send("exit");
  }
  const settings=page==="settings";
  const live=page==="fl";
  if(!settings) await send("mode",{value:live?"fl":"windows"});
  byId("fl").setAttribute("aria-pressed",live);
  byId("live").hidden=!live;
  byId("open").setAttribute("aria-pressed",!settings&&!live);
  byId("settings").setAttribute("aria-pressed",settings);
  document.querySelector(".configuration-main").hidden=settings||live;
  byId("preferences").hidden=!settings;
}
function render(state) {
  mixer.state=state;
  if (state.fl) renderLive(state.fl,state.settings);
  byId("connection").textContent=state.connection;
  byId("connection").classList.toggle("online",state.connected);
  if (first) {
    first=false;
    unlocked=state.settings.brightness>50;
    connectMixer({objects:{mixer}});
    byId("preferences").src="settings.html";
    if (state.draft) ask("Найден черновик","Восстановить несохранённые изменения?",{skip:"Пропустить",restore:"Восстановить"})
      .then(result=>send(result?.id || "skip"));
  } else {
    mixer.state_changed.fire();
    preferences?.state_changed.fire();
  }
}
document.addEventListener("DOMContentLoaded",async()=>{
  byId("open").onclick=()=>navigate("open");
  initLive();
  byId("fl").onclick=()=>navigate("fl");
  byId("settings").onclick=()=>navigate("settings");
  try {
    const {listen}=window.__TAURI__.event;
    await listen("snapshot",e=>render(e.payload));
    await listen("navigation",e=>navigate(e.payload));
    await listen("problem",e=>problem(e.payload));
    await send("ready");
  } catch(e) {
    byId("connection-error").hidden=false;
    byId("connection-error").textContent=String(e);
  }
});
