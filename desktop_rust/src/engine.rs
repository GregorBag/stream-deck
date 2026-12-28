use crate::{
    audio::{self, Audio},
    lighting::Scene,
    mixer::{self, Change, Mixer},
    model::*,
    pads::{Playback, Source},
    panel::{self, Command},
    performance::{live_set, Performance, PAD_NUMBERS},
    profile::Profile,
    Event,
};
use serde_json::{json, Value};
use std::{
    sync::mpsc::{self, Receiver, Sender},
    thread,
    time::{Duration, Instant},
};
use tauri::{AppHandle, Emitter};

// Levels belong to physical strips, never to the saved channel assignments.
#[derive(Default)]
struct Faders {
    physical: Option<[f32; 4]>,
    levels: [f32; 4],
    queued: [bool; 4],
}
impl Faders {
    fn set(&mut self, i: usize, level: f32) {
        self.levels[i] = level;
        self.queued[i] = true;
    }
    fn clear(&mut self, i: usize) -> bool {
        std::mem::take(&mut self.queued[i])
    }
    fn pending(&self) -> bool {
        self.queued.contains(&true)
    }
    fn observe(&mut self, channels: &[Channel; 4], positions: [f32; 4]) {
        let last = self.physical.replace(positions);
        for (i, p) in positions.into_iter().enumerate() {
            if channels[i].assigned() && last.is_none_or(|old| old[i] != p) {
                self.set(i, p);
            }
        }
    }
    fn bind(&mut self, i: usize, current: Option<f32>) -> Change {
        self.clear(i);
        if let Some(pos) = self.physical {
            self.levels[i] = pos[i];
            Change::Both(pos[i])
        } else {
            // With no panel, changing a preset must leave Windows levels alone.
            self.levels[i] = current.unwrap_or_default();
            Change::Mute
        }
    }
    fn toggle(&mut self, i: usize, c: &mut Channel) -> Change {
        c.muted = !c.muted;
        if !c.muted && self.clear(i) {
            Change::Both(self.levels[i])
        } else {
            Change::Mute
        }
    }
}

struct Engine {
    fl: Performance,
    app: AppHandle,
    tx: Sender<Event>,
    serial: Sender<Command>,
    profile: Profile,
    audio: Audio,
    mixer: Mixer,
    scan: mpsc::SyncSender<()>,
    reconfigure: bool,
    available: [bool; 4],
    pending: [Option<Change>; 4],
    volumes: Faders,
    playing: Vec<usize>,
    fx: Option<usize>,
    pads: [Playback; 8],
    connected: bool,
    connection: String,
    ports: Vec<String>,
    scene: Option<Scene>,
    flashes: [Option<Instant>; 8],
    step: &'static str,
    cal_message: String,
    cal_wait: Option<Instant>,
    startup_errors: Vec<String>,
    ready: bool,
    last_view: Value,
    autostart: bool,
}
fn from_value<T: serde::de::DeserializeOwned>(v: &Value) -> Result<T, String> {
    serde_json::from_value(v.clone()).map_err(|e| e.to_string())
}
fn index(v: &Value, n: usize) -> Result<usize, String> {
    v["index"]
        .as_u64()
        .map(|i| i as usize)
        .filter(|i| *i < n)
        .ok_or("Недопустимый номер".into())
}
impl Engine {
    fn new(app: AppHandle, tx: Sender<Event>) -> Self {
        let mut errors = Vec::new();
        let profile = Profile::open(Store::new(), &mut errors);
        let serial = panel::start(tx.clone(), profile.settings.port.clone());
        let (scan, requests) = mpsc::sync_channel(1);
        let device_tx = tx.clone();
        thread::spawn(move || {
            let _com = mixer::ComApartment::enter();
            loop {
                if device_tx
                    .send(Event::Devices(audio::Devices::scan()))
                    .is_err()
                {
                    break;
                }
                if matches!(
                    requests.recv_timeout(Duration::from_secs(3)),
                    Err(mpsc::RecvTimeoutError::Disconnected)
                ) {
                    break;
                }
            }
        });
        let mut engine = Self {
            fl: Performance::default(),
            app,
            tx,
            serial,
            profile,
            mixer: Mixer::new(),
            audio: Audio::default(),
            scan,
            reconfigure: true,
            available: [false; 4],
            pending: [None; 4],
            volumes: Faders::default(),
            playing: Vec::new(),
            fx: None,
            pads: Default::default(),
            connected: false,
            connection: "Панель не подключена".into(),
            ports: vec![],
            scene: None,
            flashes: [None; 8],
            step: "START",
            cal_message: String::new(),
            cal_wait: None,
            startup_errors: errors,
            ready: false,
            last_view: Value::Null,
            autostart: mixer::autostart(),
        };
        engine.poll_mixer(true);
        engine
    }
    fn error(&mut self, msg: String) {
        if self.ready {
            let _ = self.app.emit("problem", msg);
        } else {
            self.startup_errors.push(msg)
        }
    }
    fn write_channel(&mut self, i: usize, change: Change) -> Result<(), String> {
        let c = &self.profile.config.active.channels[i];
        let change = self.pending[i].map_or(change, |previous| previous.merge(change));
        let result = self.mixer.write(c, change);
        self.available[i] = matches!(result, Ok(true));
        self.pending[i] = (c.assigned() && !self.available[i]).then_some(change);
        result.map(|_| ()).map_err(|e| e.to_string())
    }
    fn flush_volumes(&mut self) {
        for i in 0..4 {
            if self.volumes.clear(i) {
                if let Err(e) = self.write_channel(i, Change::Volume(self.volumes.levels[i])) {
                    self.error(e)
                }
            }
        }
    }
    fn poll_mixer(&mut self, initial: bool) {
        for i in 0..4 {
            let c = &mut self.profile.config.active.channels[i];
            if !c.assigned() {
                self.available[i] = false;
                continue;
            }
            if let Some((volume, muted)) = self.mixer.read(c) {
                let restored = !self.available[i] && !initial;
                self.available[i] = true;
                if let Some(change) = self.pending[i] {
                    if change == Change::Mute {
                        self.volumes.levels[i] = volume;
                    }
                    if self.mixer.write(c, change).unwrap_or(false) {
                        self.pending[i] = None;
                    }
                    continue;
                }
                self.volumes.levels[i] = volume;
                if c.muted != muted {
                    let unchanged = *c == self.profile.config.baseline.channels[i];
                    c.muted = muted;
                    if initial || unchanged {
                        self.profile.config.baseline.channels[i] = c.clone()
                    } else {
                        self.profile.schedule()
                    }
                }
                if restored {
                    if let Some(positions) = self.volumes.physical {
                        self.volumes.set(i, positions[i]);
                    }
                }
            } else {
                if c.channel_kind == "application"
                    && (self.available[i] || initial)
                    && self.pending[i].is_none()
                {
                    self.pending[i] = Some(self.volumes.bind(i, None));
                }
                self.available[i] = false
            }
        }
    }
    fn stop(&mut self, i: usize) {
        self.pads[i].reset(&self.audio, i);
        self.flashes[i] = None;
        if self.fx == Some(i) {
            self.fx = None;
            self.audio.effect(None)
        }
    }
    fn press(&mut self, i: usize, source: Source, at: Instant) -> Result<(), String> {
        let p = &self.profile.config.active.sound_buttons[i];
        if p.play_pause {
            mixer::play_pause()?;
            self.flashes[i] = Some(Instant::now() + Duration::from_millis(200));
            return Ok(());
        }
        if p.voice_effect.is_some() {
            self.fx = if self.fx == Some(i) { None } else { Some(i) };
            self.audio.effect(self.fx.map(|_| p));
        } else if let Some(id) = &p.sound_id {
            if let Some(generation) = self.pads[i].down(&self.audio, i, source, at)? {
                let file = self.profile.store.sound(id);
                let tx = self.tx.clone();
                thread::spawn(move || {
                    let _ = tx.send(Event::Decoded(i, generation, audio::decode(&file)));
                });
            }
        }
        Ok(())
    }
    fn apply(&mut self) {
        if self.fl.active {
            return;
        }
        for i in 0..8 {
            self.stop(i)
        }
        self.mixer.refresh();
        for i in 0..4 {
            self.pending[i] = None;
            let c = &self.profile.config.active.channels[i];
            let current = self.mixer.read(c).map(|(level, _)| level);
            let change = self.volumes.bind(i, current);
            if let Err(e) = self.write_channel(i, change) {
                self.error(e)
            }
        }
    }
    fn mute(&mut self, i: usize) -> Result<(), String> {
        let c = &mut self.profile.config.active.channels[i];
        if c.assigned() {
            let change = self.volumes.toggle(i, c);
            self.profile.schedule();
            self.write_channel(i, change)?;
        }
        Ok(())
    }

    fn load(&mut self, slot: usize) -> Result<(), String> {
        if self.profile.load(slot)? {
            self.apply();
        }
        Ok(())
    }

    fn exit(&mut self) {
        self.fl.close();
        let (ack, done) = mpsc::channel();
        let _ = self.serial.send(Command::Stop(ack));
        let _ = done.recv_timeout(Duration::from_millis(300));
        self.app.exit(0);
    }

    fn action(&mut self, op: &str, data: &Value, at: Instant) -> Result<(), String> {
        let value = data["value"].as_str().unwrap_or("");
        if self.fl.active
            && matches!(
                op,
                "press" | "release" | "cancel_press" | "load" | "mute" | "volume" | "channel"
            )
        {
            return Ok(());
        }
        match op {
            "mode" if value == "fl" && !self.fl.active => {
                self.flush_volumes();
                self.pending.fill(None);
                for i in 0..8 {
                    self.stop(i);
                }
                self.fl.connect(&self.profile.settings, &self.tx);
            }
            "mode" if value == "windows" && self.fl.active => {
                self.fl.close();
                self.poll_mixer(false);
                if let Some(pos) = self.volumes.physical.take() {
                    self.volumes
                        .observe(&self.profile.config.active.channels, pos);
                }
            }
            "mode" => (),
            "fl_ports" if self.fl.active => {
                let s = &mut self.profile.settings;
                if let (Some(input), Some(output)) =
                    (data["input"].as_str(), data["output"].as_str())
                {
                    s.midi_in = input.into();
                    s.midi_out = output.into();
                    self.profile.save_settings()?;
                }
                self.fl.connect(&self.profile.settings, &self.tx);
            }
            "fl_set" if self.fl.active => {
                self.profile.settings.fl_set = live_set(value)?.folder.into();
                self.profile.save_settings()?;
            }
            "fl_bank" if self.fl.active => self.fl.bank = index(data, 4)?,
            "fl_launch" if self.fl.active => self.fl.launch(index(data, 32)?),
            "fl_section" if self.fl.active => self.fl.section(index(data, 8)?),
            "fl_mute" if self.fl.active => self.fl.control(48 + index(data, 4)? as u8, 127),
            "fl_volume" if self.fl.active => {
                let level = data["value"]
                    .as_u64()
                    .filter(|v| *v <= 127)
                    .ok_or("Громкость вне диапазона")?;
                self.fl.control(52 + index(data, 4)? as u8, level as u8);
            }
            "fl_transport" if self.fl.active => self.fl.control(56 + index(data, 3)? as u8, 127),
            "ready" => {
                self.ready = true;
                self.last_view = Value::Null;
                for e in self.startup_errors.drain(..) {
                    let _ = self.app.emit("problem", e);
                }
            }
            "restore" | "skip" => {
                if self.profile.resolve_draft(op == "restore")? {
                    self.apply();
                }
            }
            "mute" => self.mute(index(data, 4)?)?,
            "volume" => {
                let i = index(data, 4)?;
                if self.profile.config.active.channels[i].assigned() {
                    let level = data["value"]
                        .as_u64()
                        .filter(|n| *n <= 100)
                        .ok_or("Некорректная громкость")? as f32
                        / 100.;
                    self.volumes.set(i, level);
                }
            }
            "channel" => {
                self.flush_volumes();
                let i = index(data, 4)?;
                let mut panel = self.profile.config.active.clone();
                panel.channels[i] = from_value(&data["value"])?;
                panel.validate()?;
                self.mixer.refresh();
                let c = &mut panel.channels[i];
                let current = self.mixer.read(c);
                if let Some((_, mute)) = current {
                    c.muted = mute;
                }
                self.pending[i] = None;
                self.available[i] = current.is_some();
                let change = self.volumes.bind(i, current.map(|(v, _)| v));
                let assigned = c.assigned();
                self.profile.config.active = panel;
                self.profile.schedule();
                if assigned && (self.volumes.physical.is_some() || current.is_none()) {
                    self.write_channel(i, change)?;
                }
            }
            "pad" | "clear" => {
                let i = index(data, 8)?;
                let pad: Pad = if op == "clear" {
                    Pad::default()
                } else {
                    from_value(&data["value"])?
                };
                if !pad.valid() {
                    return Err("Проверьте назначение звука".into());
                }
                self.stop(i);
                self.profile.config.active.sound_buttons[i] = pad;
                self.profile.schedule()
            }
            "press" => self.press(index(data, 8)?, Source::Screen, at)?,
            "release" | "cancel_press" => {
                let i = index(data, 8)?;
                if op == "release" {
                    self.pads[i].up(&self.audio, i, Source::Screen, at)?;
                } else {
                    self.pads[i].cancel(&self.audio, i, Source::Screen);
                }
            }
            "save" | "save_and_exit" | "edit" => {
                let i = index(data, 4)?;
                let name = data["name"].as_str().unwrap_or("").trim().to_owned();
                if name.is_empty() {
                    return Err("Введите название пресета".into());
                }
                if op == "edit" {
                    if self.profile.edit(i, name, from_value(&data["panel"])?)? {
                        self.apply();
                    }
                } else {
                    self.profile.save(i, name)?;
                    if op == "save_and_exit" {
                        self.exit();
                    }
                }
            }
            "load" => self.load(index(data, 4)?)?,
            "refresh" => {
                self.reconfigure = true;
                let _ = self.serial.send(Command::Refresh);
                let _ = self.scan.try_send(());
            }
            "calibration" => {
                if !self.connected
                    || self.cal_wait.is_some()
                    || !(value == self.step || value == "CANCEL")
                {
                    return Err("Калибровка сейчас недоступна".into());
                }
                let _ = self.serial.send(Command::Cal(value.into()));
                self.cal_message.clear();
                self.cal_wait = Some(Instant::now())
            }
            "autostart" => {
                let enabled = value == "true";
                mixer::set_autostart(enabled).map_err(|e| e.to_string())?;
                self.autostart = enabled;
            }
            "exit" | "discard" => {
                if op == "discard" {
                    self.profile.discard()?;
                } else {
                    self.profile.persist()?;
                }
                self.exit();
            }
            _ => return self.change_setting(op, data),
        }
        Ok(())
    }

    fn change_setting(&mut self, op: &str, data: &Value) -> Result<(), String> {
        let value = data["value"].as_str().unwrap_or("");
        match op {
            "connect" | "disconnect" => {
                let port = if op == "disconnect" { "" } else { value };
                if !port.is_empty() && port != "auto" && !self.ports.iter().any(|name| name == port)
                {
                    return Err("COM-порт недоступен".into());
                }
                self.profile.settings.port = port.into();
                let _ = self.serial.send(Command::Select(port.into()));
            }
            "microphone_gain" | "sound_gain" | "brightness" => {
                let n = value
                    .parse::<u8>()
                    .ok()
                    .filter(|n| *n <= 100)
                    .ok_or("Уровень должен быть от 0 до 100")?;
                match op {
                    "microphone_gain" => self.profile.settings.microphone_gain = n,
                    "sound_gain" => self.profile.settings.sound_gain = n,
                    _ => self.profile.settings.brightness = n,
                }
                self.audio.set_gains(&self.profile.settings)
            }
            "input_device" | "monitor_device" => {
                if op == "input_device" {
                    self.profile.settings.input_device = value.into()
                } else {
                    self.profile.settings.monitor_device = value.into()
                }
                self.reconfigure = true;
                let _ = self.scan.try_send(());
            }
            "perimeter_mode" => self.profile.settings.set_mode(index(data, 5)?, value)?,
            "perimeter_speed" => self.profile.settings.set_speed(index(data, 5)?, value)?,
            "color" => {
                let key = data["key"].as_str().ok_or("Не выбран цвет")?;
                self.profile
                    .settings
                    .set_color(index(data, 5)?, key, value)?;
            }
            "lighting_use_common" => self
                .profile
                .settings
                .use_common(index(data, 5)?, value == "true"),
            _ => return Err(format!("Неизвестная команда {op}")),
        }
        self.profile.save_settings()
    }
    fn update_audio(&mut self, devices: audio::Devices) {
        self.audio.update(
            devices,
            &self.profile.settings,
            self.fx
                .map(|i| &self.profile.config.active.sound_buttons[i]),
            std::mem::take(&mut self.reconfigure),
        );
    }
    fn sample(&mut self, pos: [f32; 4], buttons: u16, released: u16, at: Instant) {
        let calibrated = self.step == "START" && self.cal_wait.is_none();
        if self.fl.active {
            if calibrated {
                self.volumes.physical = Some(pos);
            }
            self.fl.buttons(buttons, released, at);
            return;
        }
        if calibrated {
            self.volumes
                .observe(&self.profile.config.active.channels, pos);
        }
        for i in 0..16 {
            if i < 8 && released & (1 << i) != 0 {
                if let Err(e) = self.pads[i].up(&self.audio, i, Source::Panel, at) {
                    self.error(e);
                }
            }
            if buttons & (1 << i) == 0 {
                continue;
            }
            // A failed mixer write must not eat other presses in this STATE.
            let result = match i {
                0..=7 => self.press(i, Source::Panel, at),
                8..=11 => self.mute(i - 8),
                _ => self.load(i - 12),
            };
            if let Err(e) = result {
                self.error(e);
            }
        }
    }
    fn calibration(&mut self, status: &str) {
        self.cal_wait = None;
        self.cal_message = match status {
            "READY" => {
                self.step = "LOW";
                ""
            }
            "LOW_OK" => {
                self.step = "HIGH";
                ""
            }
            "SAVED" => {
                self.step = "START";
                self.volumes.physical = None;
                "Калибровка сохранена на панели"
            }
            "UNSTABLE" => "Ползунки двигаются. Повторите замер.",
            "STORAGE_ERROR" => "Не удалось записать калибровку. Повторите замер.",
            "RANGE_ERROR" => {
                self.step = "LOW";
                "Недостаточный ход. Повторите оба замера."
            }
            "CANCELLED" => {
                self.volumes.physical = None;
                self.step = "START";
                "Калибровка отменена"
            }
            _ => {
                self.step = "START";
                "Панель не подтвердила калибровку. Начните заново."
            }
        }
        .into()
    }
    fn view(&mut self) {
        self.playing = self.audio.playing();
        let cfg = &self.profile.config;
        let s = &self.profile.settings;
        let flashing = self.flashes.map(|until| until.is_some());
        let scene = if self.fl.active {
            Scene::live(&self.fl, s.brightness)
        } else {
            Scene::new(cfg, s, &self.playing, self.fx, &flashing)
        };
        if self.scene != Some(scene) {
            let _ = self.serial.send(Command::Leds(scene));
            self.scene = Some(scene);
        }
        if !self.ready {
            return;
        }
        let channels: Vec<_> = cfg.active.channels.iter().enumerate().map(|(i,c)| {
            json!({
                "kind": c.channel_kind, "volume": if c.assigned() { (self.volumes.levels[i] * 100.).round() } else { 0. },
                "name": c.name(), "muted": c.muted, "assigned": c.assigned(),
                "application_enabled": c.channel_kind == "application",
                "availability_text": if c.assigned() && !self.available[i] {"Временно недоступно"} else {""}
            })
        }).collect();
        let sounds: Vec<_> = cfg
            .active
            .sound_buttons
            .iter()
            .enumerate()
            .map(|(i, p)| {
                json!({
                    "number": PAD_NUMBERS[i], "assigned": p.display_name.is_some(),
                    "voice_effect": p.voice_effect.is_some(), "play_pause": p.play_pause, "flashing": flashing[i],
                    "name": p.display_name.as_deref().unwrap_or("Пусто")
                })
            })
            .collect();
        let presets: Vec<_> = cfg.presets.iter().enumerate().map(|(i,p)| {
            json!({
                "assigned": p.is_some(), "active": cfg.active_preset_slot == Some(i+1),
                "name": p.as_ref().map_or("Пусто", |p| &p.name),
                "summary": p.as_ref().map_or_else(||"Нет сохранённой настройки".into(), |p|p.panel.summary())
            })
        }).collect();
        let state = json!({
            "fl": self.fl.view(&s.fl_set), "channels": channels, "sounds": sounds, "presets": presets,
            "sound_order": [6,1,4,3,2,5,0,7], "playing": self.playing,
            "active_voice_effect": self.fx,
            "config": cfg, "dirty": self.profile.dirty(), "draft": self.profile.has_draft(),
            "settings": s, "autostart": self.autostart, "connection": self.connection,
            "connected": self.connected, "ports": self.ports, "calibration_step": self.step,
            "calibration_message": self.cal_message, "calibration_busy": self.cal_wait.is_some(),
            "routing": self.audio.routing(s), "microphone": format!("Виртуальный микрофон: {}",self.audio.status),
            "apps": self.mixer.paths()
        });
        if state != self.last_view {
            if state["microphone"] != self.last_view["microphone"] {
                if let Some(icon) = self.app.tray_by_id("panel") {
                    let _ = icon.set_tooltip(state["microphone"].as_str());
                }
            }
            let _ = self.app.emit_to("main", "snapshot", &state);
            self.last_view = state
        }
    }
    fn event(&mut self, event: Event) -> Result<(), String> {
        match event {
            Event::Midi(g, cc, value) => self.fl.receive(g, cc, value),
            Event::Ui(op, data, at) => self.action(&op, &data, at)?,
            Event::Devices(devices) => self.update_audio(devices),
            Event::Decoded(i, g, r) => self.pads[i].decoded(&self.audio, i, g, r)?,
            Event::Sample {
                pos,
                pressed,
                released,
                at,
            } => self.sample(pos, pressed, released, at),
            Event::Ports(names) => self.ports = names,
            Event::Connected(connected, msg) => {
                self.fl.release_bank();
                self.connected = connected;
                self.connection = msg;
                if self.volumes.physical.take().is_some() {
                    // A missing app may start after USB disconnect. Do not
                    // apply a stale physical level to that new audio session.
                    self.volumes.queued.fill(false);
                    for change in &mut self.pending {
                        *change = match change {
                            Some(Change::Both(_) | Change::Mute) => Some(Change::Mute),
                            _ => None,
                        };
                    }
                }
                for (i, pad) in self.pads.iter_mut().enumerate() {
                    pad.cancel(&self.audio, i, Source::Panel);
                }
                self.step = "START";
                self.cal_wait = None;
                self.cal_message.clear()
            }
            Event::Cal(s) => self.calibration(&s),
        }
        Ok(())
    }
}
pub fn run(app: AppHandle, tx: Sender<Event>, rx: Receiver<Event>) {
    let mut engine = Engine::new(app, tx);
    let mut poll = Instant::now() + Duration::from_millis(450);
    let mut next_write = Instant::now();
    let mut redraw = Instant::now();
    let mut changed = false;
    loop {
        let mut wake = Instant::now() + Duration::from_millis(30);
        if let Some(deadline) = engine.pads.iter().filter_map(Playback::deadline).min() {
            wake = wake.min(deadline);
        }
        if engine.volumes.pending() {
            wake = wake.min(next_write)
        }
        if changed {
            wake = wake.min(redraw)
        }
        match rx.recv_timeout(wake.saturating_duration_since(Instant::now())) {
            Ok(first) => {
                // Drain bursts without an IPC round trip or a Core Audio call
                // per sample. Keep the order across mute and preset changes.
                for event in std::iter::once(first).chain(rx.try_iter()).take(256) {
                    if let Err(e) = engine.event(event) {
                        engine.error(e)
                    }
                }
                changed = true
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            _ => (),
        }
        let now = Instant::now();
        for until in &mut engine.flashes {
            if until.take_if(|t| now >= *t).is_some() {
                changed = true;
            }
        }
        for i in 0..engine.pads.len() {
            match engine.pads[i].tick(&engine.audio, i, now) {
                Ok(started) => changed |= started,
                Err(e) => engine.error(e),
            }
        }
        if engine.volumes.pending() && (now >= next_write || now >= poll) {
            engine.flush_volumes();
            next_write = Instant::now() + Duration::from_millis(16);
            changed = true;
        }
        changed |= engine.fl.tick(now, engine.volumes.physical);
        if now >= poll {
            if !engine.fl.active {
                engine.mixer.refresh();
                engine.poll_mixer(false);
            }
            poll = Instant::now() + Duration::from_millis(450);
            changed = true
        }
        if engine
            .cal_wait
            .is_some_and(|t| t.elapsed() > Duration::from_secs(3))
        {
            engine.calibration("TIMEOUT");
            changed = true
        }
        if let Err(e) = engine.profile.autosave(now) {
            engine.error(e)
        }
        if (changed || !engine.playing.is_empty()) && now >= redraw {
            redraw = now + Duration::from_millis(33);
            engine.view();
            changed = false;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn burst_preserves_mute_edges_and_latest_levels() {
        let mut levels = Faders::default();
        let mut channels = std::array::from_fn(|_| Channel::new("master"));
        levels.observe(&channels, [1.; 4]);
        let mut edges = Vec::new();
        for n in 1..=1000 {
            let p = (n % 101) as f32 / 100.;
            levels.observe(&channels, [p, 1. - p, p, 1. - p]);
            if matches!(n, 10 | 450 | 777) {
                edges.push(levels.toggle(0, &mut channels[0]));
            }
        }
        assert_eq!(edges, [Change::Mute, Change::Both(0.46), Change::Mute]);
        assert!(channels[0].muted);
        assert_eq!(levels.levels[0], 0.91);
        assert!((levels.levels[3] - 0.09).abs() < 0.0001);
        for i in 0..4 {
            assert!(levels.clear(i));
            assert!(!levels.clear(i));
        }
        assert!(!levels.pending());
    }

    #[test]
    fn initial_state_and_rebinding_use_all_physical_positions() {
        let mut levels = Faders::default();
        let panel = Panel::default();
        let positions = [0.1, 0.2, 0.3, 0.4];
        levels.observe(&panel.channels, positions);
        assert!(levels.clear(0));
        assert_eq!(levels.levels[0], 0.1);
        assert!(!levels.clear(1));
        levels.observe(&panel.channels, positions);
        assert!(!levels.pending());
        levels.set(0, 0.99);
        for (i, level) in positions.into_iter().enumerate() {
            assert_eq!(levels.bind(i, Some(0.8)), Change::Both(level));
        }
        assert_eq!(levels.levels, positions);
        assert!(!levels.pending());
    }

    #[test]
    fn offline_preset_does_not_change_volume() {
        let mut levels = Faders::default();
        assert_eq!(levels.bind(0, Some(0.23)), Change::Mute);
        assert_eq!(levels.levels[0], 0.23);
        assert_eq!(Change::Mute.merge(Change::Volume(0.3)), Change::Both(0.3));
        assert_eq!(
            Change::Both(0.3).merge(Change::Volume(0.6)),
            Change::Both(0.6)
        );
    }
}
