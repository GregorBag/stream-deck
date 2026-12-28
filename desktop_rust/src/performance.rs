use crate::{
    midi::{Devices, Link},
    model::Settings,
    Event,
};
use serde_json::{json, Value};
use std::{
    sync::mpsc::Sender,
    time::{Duration, Instant},
};

pub const PAD_NUMBERS: [usize; 8] = [1, 5, 2, 6, 3, 7, 4, 8];
const PING: u8 = 119;
const VERSION: u8 = 83;
const STRONGER: u8 = 3;
const SCRIPT_REVISION: u8 = 6;

#[derive(serde::Serialize)]
pub struct LiveSet {
    pub folder: &'static str,
    label: &'static str,
    bpm: u16,
    #[serde(skip)]
    feedback: u8,
    #[serde(skip)]
    pub title: &'static str,
    #[serde(skip)]
    pub project: &'static [u8],
    #[serde(skip)]
    names: &'static str,
}

pub static SETS: [LiveSet; 3] = [
    LiveSet {
        folder: "Live",
        label: "Live",
        bpm: 130,
        feedback: 1,
        title: "DJ Poltorashka",
        project: include_bytes!("../fl/banks/Live/DJ Poltorashka.flp"),
        names: include_str!("../fl/banks/Live/banks.json"),
    },
    LiveSet {
        folder: "Phonoteka",
        label: "Фонотека",
        bpm: 150,
        feedback: 2,
        title: "DJ Poltorashka - Phonoteka",
        project: include_bytes!("../fl/banks/Phonoteka/DJ Poltorashka - Phonoteka.flp"),
        names: include_str!("../fl/banks/Phonoteka/banks.json"),
    },
    LiveSet {
        folder: "Stronger",
        label: "Stronger",
        bpm: 104,
        feedback: STRONGER,
        title: "DJ Poltorashka - Stronger Stems",
        project: include_bytes!("../fl/banks/Stronger/DJ Poltorashka - Stronger Stems.flp"),
        names: include_str!("../fl/banks/Stronger/banks.json"),
    },
];

pub fn live_set(folder: &str) -> Result<&'static LiveSet, &'static str> {
    SETS.iter()
        .find(|set| set.folder == folder)
        .ok_or("Неизвестный набор FL Studio")
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Clock {
    pub at: Instant,
    pub phase: u8,
    pub tempo: u16,
}
#[derive(Default)]
pub struct State {
    pub live: bool,
    pub playing: bool,
    recording: bool,
    project: u8,
    revision: u8,
    pub clips: [u8; 32],
    pub muted: [bool; 4],
    levels: [u8; 4],
    tempo: u16,
    bar: u8,
    phase: Option<(Instant, u8)>,
}
impl State {
    fn update(&mut self, cc: u8, value: u8) {
        match cc {
            0..=31 => self.clips[cc as usize] = value,
            40..=43 => self.muted[(cc - 40) as usize] = value != 0,
            44..=47 => self.levels[(cc - 44) as usize] = value,
            48 => {
                self.live = value & 1 != 0;
                self.playing = self.live && value & 2 != 0;
                self.recording = self.live && value & 4 != 0;
                if !self.live {
                    *self = Self::default();
                }
                if !self.playing {
                    self.phase = None;
                }
            }
            49 => self.tempo = (self.tempo & 127) | ((value as u16) << 7),
            50 => self.tempo = (self.tempo & !127) | value as u16,
            51 => self.phase = Some((Instant::now(), value)),
            52 => self.project = value,
            53 => self.revision = value,
            54 => self.bar = value,
            _ => (),
        }
    }
    pub fn clock(&self) -> Option<Clock> {
        let (at, phase) = self.phase?;
        (self.playing && self.tempo > 0).then_some(Clock {
            at,
            phase,
            tempo: self.tempo,
        })
    }
}
#[derive(Default)]
pub struct Performance {
    pub active: bool,
    pub bank: usize,
    pub state: State,
    devices: Devices,
    link: Option<Link>,
    generation: usize,
    last_ping: Option<Instant>,
    reply: Option<Instant>,
    error: Option<String>,
    sent: Option<[u8; 4]>,
    bank_hold: Option<(u16, Instant)>,
}

fn find(devices: &[(u32, String)], name: &str) -> Option<u32> {
    devices.iter().find(|(_, s)| s == name).map(|d| d.0)
}
impl Performance {
    pub fn close(&mut self) {
        if let Some(link) = self.link.take() {
            let _ = link.write(PING, 0);
        }
        self.generation = self.generation.wrapping_add(1);
        self.active = false;
        self.last_ping = None;
        self.reset();
    }
    fn reset(&mut self) {
        self.reply = None;
        self.state = State::default();
        self.sent = None;
        self.bank_hold = None;
    }
    pub fn connect(&mut self, s: &Settings, tx: &Sender<Event>) {
        self.close();
        self.active = true;
        self.error = None;
        self.devices = Devices::scan();
        if let (Some(input), Some(output)) = (
            find(&self.devices.inputs, &s.midi_in),
            find(&self.devices.outputs, &s.midi_out),
        ) {
            match Link::open(input, output, tx, self.generation) {
                Ok(link) => self.link = Some(link),
                Err(e) => self.error = Some(e),
            }
        }
    }
    pub fn receive(&mut self, generation: usize, cc: u8, value: u8) {
        if self.link.is_none() || self.generation != generation {
            return;
        }
        if (cc, value) == (PING, VERSION) {
            self.reply = Some(Instant::now());
        } else if self.reply.is_some() {
            let project = self.state.project;
            self.state.update(cc, value);
            if !self.state.live || project != self.state.project {
                self.sent = None;
                self.bank_hold = None;
            }
        }
    }
    fn send(&mut self, cc: u8, value: u8) {
        if let Some(link) = &self.link {
            if let Err(e) = link.write(cc, value) {
                self.error = Some(e);
                self.link = None;
                self.reset();
            }
        }
    }
    pub fn control(&mut self, cc: u8, value: u8) {
        if self.state.live {
            self.send(cc, value);
        }
    }
    pub fn launch(&mut self, index: usize) {
        self.bank = index / 8;
        if self.state.clips[index] != 0 {
            self.control(16 + index as u8, 127);
        }
    }
    pub fn section(&mut self, column: usize) {
        if self.state.project == STRONGER && self.state.revision >= SCRIPT_REVISION {
            self.control(59, column as u8 + 1);
        }
    }
    pub fn sections_held(&self, at: Instant) -> bool {
        self.bank_hold.is_some_and(|(_, ready)| at >= ready)
    }
    pub fn release_bank(&mut self) {
        self.bank_hold = None;
    }
    pub fn buttons(&mut self, pressed: u16, released: u16, at: Instant) {
        if self.bank_hold.is_some_and(|(key, _)| released & key != 0) {
            self.release_bank();
        }
        // Resolve simultaneous bank + pad presses using the new bank.
        for i in 0..4 {
            let key = 1 << (12 + i);
            if pressed & key != 0 {
                self.bank = i;
                if self.state.project == STRONGER && self.state.revision >= SCRIPT_REVISION {
                    self.bank_hold = Some((key, at + Duration::from_millis(350)));
                }
            }
            if pressed & (1 << (8 + i)) != 0 {
                self.control(48 + i as u8, 127);
            }
        }
        for (i, num) in PAD_NUMBERS.iter().enumerate() {
            if pressed & (1 << i) != 0 {
                if self.sections_held(at) {
                    self.section(num - 1);
                } else {
                    self.launch(self.bank * 8 + num - 1);
                }
            }
        }
    }
    pub fn tick(&mut self, now: Instant, positions: Option<[f32; 4]>) -> bool {
        if self.link.is_none() {
            return false;
        }
        let mut changed = false;
        if self
            .reply
            .is_some_and(|t| now.duration_since(t) > Duration::from_secs(3))
        {
            self.reset();
            changed = true;
        }
        if self
            .last_ping
            .is_none_or(|t| now.duration_since(t) >= Duration::from_secs(1))
        {
            self.last_ping = Some(now);
            self.send(PING, VERSION);
        }
        if self.state.live {
            let next = positions.map(|v| v.map(|p| (p.clamp(0., 1.) * 127.).round() as u8));
            let previous = std::mem::replace(&mut self.sent, next);
            if let Some(levels) = next {
                for (i, level) in levels.into_iter().enumerate() {
                    if previous.is_none_or(|old| old[i] != level) {
                        self.control(52 + i as u8, level);
                    }
                }
            }
        }
        changed || self.link.is_none()
    }
    pub fn view(&self, selected: &str) -> Value {
        if !self.active {
            return Value::Null;
        }
        let s = &self.state;
        // CC 52 identifies the loaded project. Only preview the selection offline.
        let old_script = s.live && s.revision < SCRIPT_REVISION;
        // Previous controllers used this ID for different Stronger layouts.
        let current = SETS
            .iter()
            .find(|set| set.feedback == s.project && !(old_script && s.project == STRONGER));
        let (display, tempo) = if s.live {
            (current, s.tempo as f32 / 10.)
        } else {
            let set = live_set(selected).unwrap_or(&SETS[0]);
            (Some(set), set.bpm as f32)
        };
        let message = if let Some(error) = &self.error {
            error.as_str()
        } else if self.devices.inputs.is_empty() || self.devices.outputs.is_empty() {
            "Нет виртуальных MIDI-портов"
        } else if self.link.is_none() {
            "Выберите MIDI-порты"
        } else if self.reply.is_none() {
            "Жду ответ от FL Studio"
        } else if !s.live {
            "Откройте проект Performance Mode"
        } else if old_script {
            "Обновите скрипт FL и нажмите Reload"
        } else if let Some(set) = current {
            set.label
        } else {
            "Performance Mode"
        };
        let names = display.map(|set| serde_json::from_str::<[[&str; 8]; 4]>(set.names).unwrap());
        json!({"message":message,"live":s.live,"old_script":old_script,"playing":s.playing,"recording":s.recording,
          "tempo":tempo,
          "clips":s.clips,"levels":s.levels,"muted":s.muted,"bank":self.bank,
          "inputs":self.devices.inputs,"outputs":self.devices.outputs,
          "sets":SETS,"current":current.map(|set| set.folder),"names":names,
          "stronger":display.is_some_and(|set| set.feedback == STRONGER),"bar":s.bar})
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preview_follows_selection_but_live_labels_follow_fl() {
        let mut fl = Performance {
            active: true,
            ..Default::default()
        };
        assert!(live_set("../Live").is_err());
        assert_eq!(fl.view("invalid")["names"][0][0], "Club Drive");
        let preview = fl.view("Phonoteka");
        assert_eq!(preview["tempo"], 150.);
        assert_eq!(preview["names"][0][0], "Куплет");
        fl.state.update(48, 1);
        fl.state.update(53, 2);
        fl.state.update(52, 1);
        let original = fl.view("Phonoteka");
        assert_eq!(original["old_script"], true);
        assert_eq!(original["names"][0][0], "Club Drive");
        fl.state.update(53, SCRIPT_REVISION);
        fl.state.update(52, 2);
        let second = fl.view("Live");
        assert_eq!(second["old_script"], false);
        assert_eq!(second["current"], "Phonoteka");
        assert_eq!(second["names"], preview["names"]);
        fl.state.update(52, 3);
        fl.state.update(54, 117);
        let stronger = fl.view("Live");
        assert_eq!(stronger["current"], "Stronger");
        assert_eq!(stronger["stronger"], true);
        assert_eq!(stronger["names"][3][1], "Припев");
        assert_eq!(stronger["bar"], 117);
        fl.state.update(53, 5);
        assert_eq!(fl.view("Stronger")["old_script"], true);
        assert!(fl.view("Stronger")["names"].is_null());
        fl.state.update(52, 0);
        assert!(fl.view("Phonoteka")["names"].is_null());
        fl.state.update(48, 0);
        assert_eq!(fl.view("Stronger")["names"], stronger["names"]);
        assert_eq!(fl.view("Live")["names"], original["names"]);
    }

    #[test]
    fn transport_and_clock_follow_fl() {
        let mut state = State::default();
        state.update(48, 7);
        state.update(49, 10);
        state.update(50, 20);
        state.update(51, 64);
        assert_eq!(state.clock().unwrap().tempo, 1300);
        assert!(state.recording);
        state.update(48, 1);
        assert!(state.clock().is_none());
        state.update(47, 102);
        state.update(31, 5);
        state.update(48, 0);
        assert_eq!(state.levels, [0; 4]);
        assert_eq!(state.clips, [0; 32]);
    }
    #[test]
    fn disconnected_panel_can_select_banks_without_claiming_playback() {
        let mut fl = Performance::default();
        fl.buttons(1 << 15 | 1 << 7, 0, Instant::now());
        assert_eq!(fl.bank, 3);
        fl.buttons(0, 0, Instant::now());
        assert_eq!(fl.bank, 3);
        assert!(!fl.state.playing);
    }

    #[test]
    fn only_a_held_stronger_bank_selects_sections() {
        let mut fl = Performance::default();
        let at = Instant::now();
        let later = at + Duration::from_millis(400);
        fl.state.update(48, 1);
        fl.state.update(53, SCRIPT_REVISION);
        fl.state.update(52, 1);
        fl.buttons(1 << 12, 0, at);
        assert!(!fl.sections_held(later));
        fl.state.update(52, STRONGER);
        fl.buttons(1 << 13, 1 << 12, at);
        assert!(!fl.sections_held(at));
        assert!(fl.sections_held(later));
        fl.buttons(0, 1 << 13, later);
        assert!(!fl.sections_held(later));
        assert_eq!(fl.bank, 1);
    }
}
