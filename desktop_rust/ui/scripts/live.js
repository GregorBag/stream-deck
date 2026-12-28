"use strict";

const liveTracks = [];
const stemNames = ["Ударные","Инструментал","Daft Punk","Акапелла"];
const allRows = [0,1,2,3];
const sections = [
  ["Интро",2,[2]], ["Припев 1",8,[0,2,3]], ["Куплет 1",20,allRows], ["Припев 2",8,allRows],
  ["Куплет 2",20,allRows], ["Припев 3",24,allRows], ["Припев 4",28,allRows], ["Финал",26,[0,1,2]]
];
let sectionLoop;
const liveTransport = ["fl-play","fl-stop","fl-rec"];
let liveHelpChosen = false;
let loopHint;

function setLiveHelp(show) {
  byId("midi-help").hidden = !show;
  byId("fl-help").setAttribute("aria-expanded",show);
}

function initLive() {
  loopHint = byId("fl-hint").textContent;
  const button = (parent, text, op, index) => {
    const element = document.createElement("button");
    element.textContent = text;
    element.onclick = () => send(op,{index});
    parent.append(element);
    return element;
  };
  const sectionRow = byId("fl-sections");
  sections.forEach(([name,bars,rows],index) => {
    const launch = button(sectionRow,name,"fl_section",index);
    launch.title = rows.map(row => stemNames[row]).join(" + ");
    const duration = document.createElement("small");
    duration.textContent = (index+1)+" · "+bars+"т.";
    launch.prepend(duration);
  });
  sectionRow.append(byId("fl-count"));
  ["Drums","Bass","Melody","Vox + FX"].forEach((name,index) => {
    const row = document.createElement("div");
    row.className = "live-row";
    const bank = button(row,(index+1)+"  "+name,"fl_bank",index);
    const clips = Array.from({length:8},(_,i) => {
      const pad = button(row,"","fl_launch",index*8+i);
      pad.className = "live-pad";
      const number = document.createElement("small");
      number.textContent = i+1;
      const label = document.createElement("span");
      pad.append(number,label);
      return {pad,label,number};
    });
    const strip = document.createElement("div");
    const level = document.createElement("input");
    Object.assign(level,{type:"range",min:0,max:127});
    level.setAttribute("aria-label","Громкость "+name);
    level.oninput = () => send("fl_volume",{index,value:Number(level.value)});
    strip.append(level);
    const mute = button(strip,"Mute","fl_mute",index);
    row.append(strip);
    byId("banks").append(row);
    liveTracks.push({name,row,bank,clips,level,mute});
  });
  liveTransport.forEach((id,index) => byId(id).onclick = () => send("fl_transport",{index}));
  byId("fl-refresh").onclick = () => send("fl_ports");
  const input = byId("fl-input"), output = byId("fl-output");
  input.onchange = output.onchange = () => send("fl_ports",{input:input.value,output:output.value});
  byId("fl-help").onclick = () => {
    liveHelpChosen = true;
    setLiveHelp(byId("midi-help").hidden);
  };
  const set = byId("fl-set");
  set.onchange = () => send("fl_set",{value:set.value});
  byId("fl-project").onclick = () => invoke("fl_project",{folder:set.value});
  byId("fl-install").onclick = async () => {
    const path = await invoke("fl_setup");
    await ask("Скрипт установлен","В FL Studio откройте View → Script output → DJ Poltorashka → Reload или перезапустите FL Studio. Папка контроллера — "+path,{ok:"Готово"});
  };
}

function portOptions(select,ports,current) {
  const key = JSON.stringify([ports,current]);
  if (select.dataset.options === key) return;
  select.dataset.options = key;
  select.replaceChildren(new Option(ports.length?"Выберите порт":"Нет портов",""));
  for (const [,name] of ports) select.add(new Option(name,name));
  select.value = ports.some(([,name]) => name===current)?current:"";
}

function renderSections(fl) {
  const row = byId("fl-sections");
  row.hidden = !fl.stronger;
  if (!fl.stronger) {
    sectionLoop = null;
    return;
  }
  // The Daft Punk part runs through all eight sections.
  const column = fl.playing ? fl.clips.slice(16,24).findIndex(state => state&4) : -1;
  if (column < 0) {
    sectionLoop = null;
  } else {
    const length = sections[column][1];
    const elapsed = sectionLoop?.column === column
      ? (sectionLoop.elapsed + (fl.bar - sectionLoop.bar + 128) % 128) % length : 0;
    sectionLoop = {column,bar:fl.bar,elapsed};
  }
  byId("fl-count").textContent = sectionLoop
    ? "Такт "+(sectionLoop.elapsed+1)+"/"+sections[column][1] : "Такты";
  row.querySelectorAll("button").forEach((button,i) => {
    const rows = sections[i][2];
    button.disabled = !fl.live || fl.old_script || rows.some(bank => !fl.clips[bank*8+i]);
    const playing = liveTracks.every((_,bank) => rows.includes(bank)
      ? fl.clips[bank*8+i]&4 : !fl.clips.slice(bank*8,bank*8+8).some(s => s&4));
    button.classList.toggle("playing",fl.playing && playing);
  });
}

function renderLive(fl,settings) {
  const set = byId("fl-set");
  if (!set.options.length) {
    for (const {folder,label,bpm} of fl.sets) set.add(new Option(label+" · "+bpm+" BPM",folder));
  }
  if (set.dataset.selected !== settings.fl_set) {
    set.dataset.selected = settings.fl_set;
    set.value = fl.sets.some(s => s.folder===settings.fl_set) ? settings.fl_set : fl.sets[0].folder;
  }
  byId("fl-project").textContent = fl.live && fl.current!==set.value ? "Сменить проект ↗" : "Открыть проект ↗";
  renderSections(fl);
  byId("fl-hint").textContent = fl.stronger
    ? fl.live
      ? "Секции идут с 1 по 8. На последнем такте нажмите следующую. На панели зажмите банк до белой подсветки и нажмите пэд. «+» — дополнительные лупы."
      : "Для Stronger нужны 32 локальных WAV в папке fl\\banks\\Stronger. В установщик входят только проект и названия пэдов."
    : loopHint;
  byId("live-title").textContent = fl.live && fl.current && !fl.old_script ? "В FL · "+fl.message : fl.message;
  byId("live-title").classList.toggle("ready",fl.live && !fl.old_script);
  byId("fl-install").textContent = fl.old_script ? "Обновить скрипт FL" : "Установить скрипт FL";
  byId("tempo").textContent = fl.tempo ? fl.tempo+" BPM" : "— BPM";
  liveTransport.forEach(id => byId(id).disabled = !fl.live);
  byId("fl-play").setAttribute("aria-pressed",fl.playing);
  byId("fl-rec").setAttribute("aria-pressed",fl.recording);
  liveTracks.forEach(({name,bank,clips,level,mute},index) => {
    const track = fl.stronger ? stemNames[index] : name;
    bank.textContent = (index+1)+"  "+track;
    level.setAttribute("aria-label","Громкость "+track);
    bank.setAttribute("aria-pressed",fl.bank===index);
    mute.setAttribute("aria-pressed",fl.muted[index]);
    mute.disabled = level.disabled = !fl.live;
    if (!level.matches(":active")) level.value = fl.levels[index];
    clips.forEach(({pad,label,number},i) => {
      const bonus = fl.stronger && !sections[i][2].includes(index);
      number.textContent = (i+1)+(bonus ? "  +" : "");
      pad.title = bonus ? "Дополнительный луп для ручного запуска" : "";
      const state = fl.clips[index*8+i];
      pad.dataset.status = state&8?"stop":state&2?"queue":state&4?"play":"";
      pad.disabled = !fl.live || !state;
      const text = fl.names?.[index][i] ?? "Клип "+(i+1);
      label.textContent = !state && fl.live ? "—" : text;
    });
  });
  portOptions(byId("fl-input"),fl.inputs,settings.midi_in);
  portOptions(byId("fl-output"),fl.outputs,settings.midi_out);
  if (!liveHelpChosen) setLiveHelp(!fl.live || fl.old_script);
}
