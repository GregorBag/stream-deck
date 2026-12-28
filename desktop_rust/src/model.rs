use crate::lighting::{Mode, DEFAULT_SPEED};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};

#[derive(Clone, Serialize, Deserialize, PartialEq, Debug)]
pub struct Channel {
    pub channel_kind: String,
    pub muted: bool,
    pub application_path: Option<String>,
    pub display_name: Option<String>,
}
impl Channel {
    pub fn new(kind: &str) -> Self {
        Self {
            channel_kind: kind.into(),
            muted: false,
            application_path: None,
            display_name: None,
        }
    }
    pub fn assigned(&self) -> bool {
        self.channel_kind != "unassigned"
    }
    pub fn name(&self) -> &str {
        self.display_name
            .as_deref()
            .or_else(|| {
                Path::new(self.application_path.as_ref()?)
                    .file_stem()?
                    .to_str()
            })
            .unwrap_or(match self.channel_kind.as_str() {
                "microphone" => "Микрофон",
                "master" => "Общая громкость",
                _ => "Не назначен",
            })
    }
}
#[derive(Clone, Default, Serialize, Deserialize, PartialEq, Debug)]
pub struct Pad {
    pub sound_id: Option<String>,
    pub display_name: Option<String>,
    pub voice_effect: Option<String>,
    #[serde(default)]
    pub play_pause: bool,
    #[serde(default)]
    pub pitch_semitones: i8,
}
pub fn sound_file(s: &str) -> bool {
    !s.contains(['/', '\\', ':'])
        && (s.to_lowercase().ends_with(".mp3") || s.to_lowercase().ends_with(".wav"))
}
impl Pad {
    pub fn valid(&self) -> bool {
        let named = self
            .display_name
            .as_ref()
            .is_some_and(|s| !s.trim().is_empty());
        if self.play_pause {
            return named
                && self.sound_id.is_none()
                && self.voice_effect.is_none()
                && self.pitch_semitones == 0;
        }
        match (&self.sound_id, &self.voice_effect) {
            (Some(s), None) => named && sound_file(s) && self.pitch_semitones == 0,
            (None, Some(f)) => {
                named
                    && matches!(f.as_str(), "robot" | "radio" | "echo" | "pitch" | "monster")
                    && (-12..=12).contains(&self.pitch_semitones)
            }
            (None, None) => self.display_name.is_none() && self.pitch_semitones == 0,
            _ => false,
        }
    }
}
#[derive(Clone, Serialize, Deserialize, PartialEq, Debug)]
pub struct Panel {
    pub channels: [Channel; 4],
    pub sound_buttons: [Pad; 8],
}
impl Default for Panel {
    fn default() -> Self {
        Self {
            channels: std::array::from_fn(|i| {
                Channel::new(if i == 0 { "master" } else { "unassigned" })
            }),
            sound_buttons: Default::default(),
        }
    }
}
impl Panel {
    pub fn validate(&self) -> Result<(), String> {
        for (i, c) in self.channels.iter().enumerate() {
            if !matches!(
                c.channel_kind.as_str(),
                "master" | "application" | "microphone" | "unassigned"
            ) || match &c.application_path {
                Some(p) => c.channel_kind != "application" || !Path::new(p).is_absolute(),
                None => c.channel_kind == "application",
            } {
                return Err("Проверьте назначение канала".into());
            }
            if c.assigned()
                && self.channels[..i].iter().any(|a| {
                    a.channel_kind == c.channel_kind
                        && a.application_path.as_ref().map(|s| s.to_lowercase())
                            == c.application_path.as_ref().map(|s| s.to_lowercase())
                })
            {
                return Err(format!("{} уже назначен другому каналу", c.name()));
            }
        }
        if self.sound_buttons.iter().any(|p| !p.valid()) {
            return Err("Некорректное назначение звука".into());
        }
        Ok(())
    }
    pub fn summary(&self) -> String {
        let media = self.sound_buttons.iter().any(|p| p.play_pause);
        let mut text = format!(
            "Каналов: {}\n{}: {}",
            self.channels.iter().filter(|c| c.assigned()).count(),
            if media {
                "Назначено кнопок"
            } else {
                "Звуков"
            },
            self.sound_buttons
                .iter()
                .filter(|p| if media {
                    p.display_name.is_some()
                } else {
                    p.sound_id.is_some()
                })
                .count()
        );
        let n = self
            .sound_buttons
            .iter()
            .filter(|p| p.voice_effect.is_some())
            .count();
        if n > 0 {
            text.push_str(&format!("\nЭффектов голоса: {n}"))
        }
        text
    }
}
#[derive(Clone, Serialize, Deserialize)]
pub struct Preset {
    pub name: String,
    pub panel: Panel,
}
#[derive(Clone, Serialize, Deserialize)]
pub struct Config {
    pub schema_version: u8,
    pub active: Panel,
    pub baseline: Panel,
    pub presets: [Option<Preset>; 4],
    pub active_preset_slot: Option<usize>,
}
impl Default for Config {
    fn default() -> Self {
        Self {
            schema_version: 3,
            active: Panel::default(),
            baseline: Panel::default(),
            presets: Default::default(),
            active_preset_slot: None,
        }
    }
}
impl Config {
    pub fn parse(mut v: Value) -> Result<Self, String> {
        match v["schema_version"].as_u64() {
            Some(1) if v["presets"].as_array().is_some_and(|p| p.len() == 3) => {
                v["presets"].as_array_mut().unwrap().push(Value::Null)
            }
            Some(2 | 3) => (),
            _ => return Err("Неизвестный формат конфигурации".into()),
        }
        if v["schema_version"] != 3 {
            v["active_preset_slot"] = Value::Null;
            v["schema_version"] = json!(3)
        }
        let cfg: Self = serde_json::from_value(v).map_err(|e| e.to_string())?;
        cfg.active.validate()?;
        cfg.baseline.validate()?;
        for preset in cfg.presets.iter().flatten() {
            preset.panel.validate()?
        }
        if let Some(slot) = cfg.active_preset_slot {
            if !(1..=4).contains(&slot) || cfg.presets[slot - 1].is_none() {
                return Err("Неверный активный пресет".into());
            }
        }
        Ok(cfg)
    }
    pub fn save(&mut self, i: usize, name: String) {
        self.presets[i] = Some(Preset {
            name,
            panel: self.active.clone(),
        });
        self.baseline = self.active.clone();
        self.active_preset_slot = Some(i + 1)
    }
    pub fn load(&mut self, i: usize) -> bool {
        if self.presets[i].is_none() {
            return false;
        }
        if let Some(slot) = self.active_preset_slot {
            self.presets[slot - 1].as_mut().unwrap().panel = self.active.clone()
        }
        self.active = self.presets[i].as_ref().unwrap().panel.clone();
        self.baseline = self.active.clone();
        self.active_preset_slot = Some(i + 1);
        true
    }
}
pub fn colors() -> Value {
    json!({
     "sound_ready":"#165560","sound_playing":"#39D9F4","sound_unassigned":"#000000",
     "media_ready":"#165560","media_pressed":"#FFFFFF","perimeter_secondary":"#39D9F4",
     "mute_active":"#00FF00","mute_muted":"#FF0000","mute_unassigned":"#000000",
     "preset_active":"#A16AFF","preset_saved":"#281B40","preset_empty":"#000000",
     "perimeter":"#A16AFF","voice_effect_active":"#FFB040","voice_effect_ready":"#70491E"
    })
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub fl_set: String,
    pub midi_in: String,
    pub midi_out: String,
    pub port: String,
    pub input_device: String,
    pub monitor_device: String,
    pub microphone_gain: u8,
    pub sound_gain: u8,
    pub brightness: u8,
    pub common: Value,
    pub slots: [Option<Value>; 4],
}
impl Default for Settings {
    fn default() -> Self {
        let mut common = colors();
        common["perimeter_mode"] = json!(Mode::Static);
        common["perimeter_speed"] = json!(DEFAULT_SPEED);
        Self {
            port: "auto".into(),
            fl_set: "Live".into(),
            midi_in: "DJ From FL".into(),
            midi_out: "DJ To FL".into(),
            input_device: String::new(),
            monitor_device: String::new(),
            microphone_gain: 100,
            sound_gain: 100,
            brightness: 50,
            common,
            slots: Default::default(),
        }
    }
}
impl Settings {
    fn valid_color(s: &str) -> bool {
        s.len() == 7 && s.starts_with('#') && s[1..].bytes().all(|b| b.is_ascii_hexdigit())
    }

    fn palette_mut(&mut self, slot: usize) -> &mut Value {
        if slot == 0 {
            &mut self.common
        } else {
            self.slots[slot - 1].get_or_insert_with(|| self.common.clone())
        }
    }

    pub fn set_color(&mut self, slot: usize, key: &str, value: &str) -> Result<(), String> {
        if !colors()[key].is_string() || !Self::valid_color(value) {
            return Err("Введите цвет #RRGGBB".into());
        }
        self.palette_mut(slot)[key] = json!(value);
        Ok(())
    }

    pub fn use_common(&mut self, slot: usize, enabled: bool) {
        if slot != 0 {
            self.palette_mut(slot)["use_common"] = json!(enabled);
        }
    }

    pub fn set_mode(&mut self, slot: usize, value: &str) -> Result<(), String> {
        let mode: Mode =
            serde_json::from_value(json!(value)).map_err(|_| "Неизвестный режим подсветки")?;
        self.palette_mut(slot)["perimeter_mode"] = json!(mode);
        Ok(())
    }

    pub fn set_speed(&mut self, slot: usize, value: &str) -> Result<(), String> {
        let speed = value
            .parse::<u8>()
            .ok()
            .filter(|v| (1..=10).contains(v))
            .ok_or("Скорость должна быть от 1 до 10")?;
        self.palette_mut(slot)["perimeter_speed"] = json!(speed);
        Ok(())
    }

    fn validate(mut self) -> Result<Self, String> {
        if self.microphone_gain > 100 || self.sound_gain > 100 || self.brightness > 100 {
            return Err("Недопустимый уровень в настройках".into());
        }
        for palette in std::iter::once(&mut self.common).chain(self.slots.iter_mut().flatten()) {
            let obj = palette.as_object_mut().ok_or("Недопустимая палитра")?;
            obj.remove("fader_pickup");
            let mode = obj.entry("perimeter_mode").or_insert(json!(Mode::Static));
            if serde_json::from_value::<Mode>(mode.clone()).is_err() {
                *mode = json!(Mode::Static);
            }
            let speed = obj.entry("perimeter_speed").or_insert(json!(DEFAULT_SPEED));
            if !matches!(speed.as_u64(), Some(1..=10)) {
                *speed = json!(DEFAULT_SPEED);
            }
            for (key, value) in colors().as_object().unwrap() {
                let color = obj.entry(key).or_insert_with(|| value.clone());
                if !color.as_str().is_some_and(Self::valid_color) {
                    return Err(format!("Недопустимый цвет {key}"));
                }
            }
        }
        Ok(self)
    }
    pub fn palette(&self, slot: Option<usize>) -> &Value {
        slot.and_then(|s| self.slots.get(s.checked_sub(1)?)?.as_ref())
            .filter(|p| p["use_common"] != true)
            .unwrap_or(&self.common)
    }
}
pub struct Store {
    pub root: PathBuf,
    pub legacy: PathBuf,
}
impl Store {
    pub fn new() -> Self {
        let base =
            PathBuf::from(std::env::var_os("APPDATA").expect("APPDATA")).join("DJ Poltorashka");
        Self {
            root: base.join("Rust"),
            legacy: base.join("DJ Poltorashka"),
        }
    }
    pub fn sound(&self, name: &str) -> PathBuf {
        let path = self.root.join("sounds").join(name);
        if path.exists() {
            path
        } else {
            self.legacy.join("sounds").join(name)
        }
    }
    // Copy only referenced audio. Keep the Qt profile untouched even if migration fails.
    pub fn import_sounds(&self, cfg: &Config, draft: Option<&Panel>) -> Result<(), String> {
        let panels = [&cfg.active, &cfg.baseline]
            .into_iter()
            .chain(cfg.presets.iter().flatten().map(|p| &p.panel))
            .chain(draft);
        let dir = self.root.join("sounds");
        for panel in panels {
            for id in panel
                .sound_buttons
                .iter()
                .filter_map(|pad| pad.sound_id.as_ref())
            {
                let source = self.legacy.join("sounds").join(id);
                let dest = dir.join(id);
                if sound_file(id) && !dest.exists() && source.is_file() {
                    let temp = dir.join(format!("{id}.tmp"));
                    fs::create_dir_all(&dir)
                        .and_then(|_| fs::copy(source, &temp))
                        .and_then(|_| fs::rename(temp, dest))
                        .map_err(|e| format!("{id}: {e}"))?;
                }
            }
        }
        Ok(())
    }
    pub fn backup(&self) -> Result<(), String> {
        let folder = self.root.join(format!("backup-{}", uuid::Uuid::new_v4()));
        for name in ["configuration.json", "draft.json", "preferences.json"] {
            let file = self.root.join(name);
            if file.is_file() {
                fs::create_dir_all(&folder)
                    .and_then(|_| fs::copy(file, folder.join(name)))
                    .map_err(|e| format!("Ошибка резервного копирования {name}: {e}"))?;
            }
        }
        Ok(())
    }
    pub fn read(&self, name: &str) -> Result<Option<Value>, String> {
        let mut path = self.root.join(name);
        if !path.exists() && !self.root.join("configuration.json").exists() {
            path = self.legacy.join(name)
        }
        if !path.exists() {
            return Ok(None);
        }
        let data = fs::read(&path).map_err(|e| e.to_string())?;
        serde_json::from_slice(&data)
            .map(Some)
            .map_err(|e| format!("{name}: {e}"))
    }
    pub fn write(&self, name: &str, data: &impl Serialize) -> Result<(), String> {
        fs::create_dir_all(&self.root).map_err(|e| e.to_string())?;
        let tmp = self.root.join(format!("{name}.tmp"));
        let mut f = fs::File::create(&tmp).map_err(|e| e.to_string())?;
        let bytes = serde_json::to_vec_pretty(data).map_err(|e| e.to_string())?;
        f.write_all(&bytes)
            .and_then(|_| f.sync_all())
            .map_err(|e| e.to_string())?;
        drop(f);
        fs::rename(tmp, self.root.join(name)).map_err(|e| e.to_string())
    }
    pub fn settings(&self) -> Result<Settings, String> {
        if let Some(v) = self.read("preferences.json")? {
            let s: Settings = serde_json::from_value(v).map_err(|e| e.to_string())?;
            return s.validate();
        }
        let mut s = Settings::default();
        if let Some(v) = self.read("settings.json")? {
            s.microphone_gain = (100. * v["microphone_gain"].as_f64().unwrap_or(1.)).round() as u8;
            s.sound_gain = (100. * v["sound_gain"].as_f64().unwrap_or(1.)).round() as u8;
        }
        if let Some(v) = self.read("lighting.json")? {
            s.brightness = (100. * v["brightness"].as_f64().unwrap_or(0.5)).round() as u8;
            for key in colors().as_object().unwrap().keys() {
                if v[key].is_string() {
                    s.common[key] = v[key].clone()
                }
            }
            if let Ok(slots) = serde_json::from_value(v["slots"].clone()) {
                s.slots = slots
            }
        }
        s.validate()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn slots() {
        let mut c = Config::default();
        c.save(0, "A".into());
        c.save(2, "B".into());
        c.active.channels[0].muted = true;
        assert!(!c.load(3));
        assert!(c.load(0));
        assert!(!c.active.channels[0].muted);
        c.load(2);
        assert!(c.active.channels[0].muted);
        assert!(Config::parse(json!(c)).is_ok())
    }
    #[test]
    fn old_levels_are_ignored_and_media_binding_round_trips() {
        let mut v = json!(Config::default());
        v["active"]["channels"][0]["volume"] = json!(0.95);
        v["active"]["sound_buttons"][0]
            .as_object_mut()
            .unwrap()
            .remove("play_pause");
        let mut cfg = Config::parse(v).unwrap();
        assert_eq!(cfg.active, cfg.baseline);
        cfg.active.sound_buttons[0] = Pad {
            play_pause: true,
            display_name: Some("Пуск / пауза".into()),
            ..Pad::default()
        };
        cfg.save(0, "A".into());
        let serialized = json!(cfg);
        assert!(serialized["presets"][0]["panel"]["channels"][0]
            .get("volume")
            .is_none());
        let mut cfg = Config::parse(serialized).unwrap();
        assert!(cfg.active.sound_buttons[0].play_pause);
        cfg.active.sound_buttons[0].sound_id = Some("a.wav".into());
        assert!(cfg.active.validate().is_err());
    }
    #[test]
    fn legacy() {
        let mut v = json!(Config::default());
        v["schema_version"] = json!(1);
        v["presets"].as_array_mut().unwrap().pop();
        assert!(Config::parse(v).is_ok())
    }
    #[test]
    fn old_palette_and_limit() {
        let mut s = Settings::default();
        s.slots[2] = Some(json!({"perimeter":"#000000"}));
        let s = s.validate().unwrap();
        assert_eq!(s.palette(Some(3))["perimeter"], "#000000");
        assert_eq!(s.palette(Some(3))["preset_active"], "#A16AFF");
        assert_eq!(s.palette(Some(3))["perimeter_mode"], "static");
        assert_eq!(s.palette(Some(3))["perimeter_speed"], DEFAULT_SPEED);
        assert_eq!(s.palette(Some(3))["media_pressed"], "#FFFFFF");
        assert!(Settings {
            brightness: 101,
            ..s
        }
        .validate()
        .is_err());
    }
    #[test]
    fn perimeter_and_media_settings_follow_palette_inheritance() {
        let mut s = Settings::default();
        assert!(s.set_mode(2, "bad").is_err());
        assert!(s.set_speed(2, "0").is_err());
        assert!(s.set_speed(2, "11").is_err());
        assert!(s.slots[1].is_none());
        s.set_mode(2, "garland").unwrap();
        s.set_speed(2, "9").unwrap();
        s.set_color(2, "media_pressed", "#ABCDEF").unwrap();
        let mut s = serde_json::from_value::<Settings>(json!(s))
            .unwrap()
            .validate()
            .unwrap();
        assert_eq!(s.palette(Some(2))["perimeter_speed"], 9);
        assert_eq!(s.palette(Some(2))["media_pressed"], "#ABCDEF");
        s.use_common(2, true);
        assert_eq!(s.palette(Some(2)), &s.common);
        s.use_common(2, false);
        assert_eq!(s.palette(Some(2))["perimeter_mode"], "garland");
    }
    #[test]
    fn invalid_color_does_not_detach_preset_from_common_palette() {
        let mut settings = Settings::default();
        assert!(settings.set_color(1, "perimeter", "#xyz123").is_err());
        assert!(settings.set_color(1, "unknown", "#ffffff").is_err());
        assert!(settings.slots[0].is_none());
        settings.set_color(0, "perimeter", "#223344").unwrap();
        settings.set_color(1, "perimeter", "#112233").unwrap();
        assert_eq!(settings.palette(Some(1))["perimeter"], "#112233");
        settings.use_common(1, true);
        assert_eq!(settings.palette(Some(1))["perimeter"], "#223344");
    }
    #[test]
    fn profile_import() {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().simple().to_string());
        let store = Store {
            root: dir.join("new"),
            legacy: dir.join("qt"),
        };
        let mut c = Config::default();
        c.active.sound_buttons[3] = Pad {
            display_name: Some("Тест".into()),
            sound_id: Some("pad.mp3".into()),
            ..Default::default()
        };
        c.save(2, "Пресет".into());
        fs::create_dir_all(store.legacy.join("sounds")).unwrap();
        let legacy = store.legacy.join("configuration.json");
        let audio = store.legacy.join("sounds/pad.mp3");
        fs::write(&legacy, serde_json::to_vec(&c).unwrap()).unwrap();
        fs::write(&audio, b"example").unwrap();
        let imported = Config::parse(store.read("configuration.json").unwrap().unwrap()).unwrap();
        store.import_sounds(&imported, None).unwrap();
        store.write("configuration.json", &imported).unwrap();
        assert_eq!(store.sound("pad.mp3"), store.root.join("sounds/pad.mp3"));
        assert_eq!(
            fs::read(store.sound("pad.mp3")).unwrap(),
            fs::read(&audio).unwrap()
        );
        assert_eq!(fs::read(&legacy).unwrap(), serde_json::to_vec(&c).unwrap());
        for f in [
            audio,
            legacy,
            store.root.join("configuration.json"),
            store.sound("pad.mp3"),
        ] {
            fs::remove_file(f).unwrap()
        }
        for p in [store.root, store.legacy] {
            fs::remove_dir(p.join("sounds")).unwrap();
            fs::remove_dir(p).unwrap()
        }
        fs::remove_dir(dir).unwrap();
    }
    #[test]
    fn validation() {
        let mut c = Panel::default();
        c.channels[1] = Channel::new("master");
        assert!(c.validate().is_err());
        assert!(!sound_file("../a.mp3"));
        assert!(!sound_file("x:ads.wav"))
    }
}
