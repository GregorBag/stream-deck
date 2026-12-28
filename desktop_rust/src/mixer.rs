use crate::model::Channel;
use std::{collections::BTreeSet, path::Path, ptr::null};
use windows::{
    core::{Interface, Result as WinResult, PWSTR},
    Win32::{
        Foundation::CloseHandle,
        Media::Audio::{Endpoints::IAudioEndpointVolume, *},
        System::{Com::*, Threading::*},
    },
};
use winreg::{enums::*, RegKey};

fn process_path(pid: u32) -> Option<String> {
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut path = vec![0u16; 32768];
        let mut len = path.len() as u32;
        let ok = QueryFullProcessImageNameW(
            h,
            PROCESS_NAME_FORMAT(0),
            PWSTR(path.as_mut_ptr()),
            &mut len,
        );
        let _ = CloseHandle(h);
        ok.ok()
            .map(|_| String::from_utf16_lossy(&path[..len as usize]))
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Change {
    Volume(f32),
    Mute,
    Both(f32),
}
impl Change {
    pub fn merge(self, newer: Self) -> Self {
        match (self, newer) {
            (Self::Both(_), Self::Volume(v)) => Self::Both(v),
            (Self::Mute, Self::Volume(v)) => Self::Both(v),
            (Self::Volume(v) | Self::Both(v), Self::Mute) => Self::Both(v),
            _ => newer,
        }
    }

    // When restoring both controls, mute before raising the level and lower
    // the level before unmuting. This applies to endpoints and app sessions.
    fn apply(
        self,
        c: &Channel,
        volume: impl FnOnce(f32) -> WinResult<()>,
        mute: impl FnOnce(bool) -> WinResult<()>,
    ) -> WinResult<()> {
        match self {
            Self::Volume(v) => volume(v),
            Self::Mute => mute(c.muted),
            Self::Both(v) if c.muted => {
                mute(true)?;
                volume(v)
            }
            Self::Both(v) => {
                volume(v)?;
                mute(false)
            }
        }
    }
}

// CPAL otherwise chooses STA by default. Keep both audio threads in the
// same multithreaded apartment when transferring enumerated WASAPI devices.
pub struct ComApartment(bool, std::marker::PhantomData<*mut ()>);
impl ComApartment {
    pub fn enter() -> Self {
        Self(
            unsafe { CoInitializeEx(None, COINIT_MULTITHREADED).is_ok() },
            std::marker::PhantomData,
        )
    }
}
impl Drop for ComApartment {
    fn drop(&mut self) {
        if self.0 {
            unsafe { CoUninitialize() }
        }
    }
}
pub struct Mixer {
    master: Option<IAudioEndpointVolume>,
    mic: Option<IAudioEndpointVolume>,
    apps: Vec<(String, ISimpleAudioVolume)>,
    _com: ComApartment,
}
impl Mixer {
    pub fn new() -> Self {
        let mut m = Self {
            _com: ComApartment::enter(),
            master: None,
            mic: None,
            apps: Vec::new(),
        };
        m.refresh();
        m
    }
    pub fn refresh(&mut self) {
        self.apps.clear();
        self.master = None;
        self.mic = None;
        unsafe {
            let Ok(en): WinResult<IMMDeviceEnumerator> =
                CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)
            else {
                return;
            };
            self.mic = en
                .GetDefaultAudioEndpoint(eCapture, eMultimedia)
                .and_then(|d| d.Activate(CLSCTX_ALL, None))
                .ok();
            self.master = en
                .GetDefaultAudioEndpoint(eRender, eMultimedia)
                .and_then(|d| d.Activate(CLSCTX_ALL, None))
                .ok();
            let Ok(devices) = en.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE) else {
                return;
            };
            for i in 0..devices.GetCount().unwrap_or_default() {
                let Ok(sessions) = devices
                    .Item(i)
                    .and_then(|d| d.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None))
                    .and_then(|mgr| mgr.GetSessionEnumerator())
                else {
                    continue;
                };
                for j in 0..sessions.GetCount().unwrap_or_default() {
                    let Ok(session) = sessions.GetSession(j) else {
                        continue;
                    };
                    if session.GetState().ok() == Some(AudioSessionStateExpired) {
                        continue;
                    }
                    let Ok(pid) = session
                        .cast::<IAudioSessionControl2>()
                        .and_then(|s| s.GetProcessId())
                    else {
                        continue;
                    };
                    if let (Some(path), Ok(vol)) =
                        (process_path(pid), session.cast::<ISimpleAudioVolume>())
                    {
                        self.apps.push((path, vol))
                    }
                }
            }
        }
    }
    pub fn paths(&self) -> BTreeSet<String> {
        self.apps.iter().map(|(p, _)| p.clone()).collect()
    }
    fn endpoint(&self, c: &Channel) -> Option<&IAudioEndpointVolume> {
        match c.channel_kind.as_str() {
            "master" => self.master.as_ref(),
            "microphone" => self.mic.as_ref(),
            _ => None,
        }
    }
    fn sessions<'a>(&'a self, c: &Channel) -> impl Iterator<Item = &'a ISimpleAudioVolume> {
        let target = c
            .application_path
            .as_deref()
            .unwrap_or_default()
            .to_lowercase();
        self.apps
            .iter()
            .filter(move |(p, _)| p.to_lowercase() == target)
            .map(|(_, v)| v)
    }
    pub fn read(&self, c: &Channel) -> Option<(f32, bool)> {
        unsafe {
            if let Some(ep) = self.endpoint(c) {
                return Some((
                    ep.GetMasterVolumeLevelScalar().ok()?,
                    ep.GetMute().ok()?.as_bool(),
                ));
            }
            if c.channel_kind != "application" {
                return None;
            }
            self.sessions(c)
                .filter_map(|s| Some((s.GetMasterVolume().ok()?, s.GetMute().ok()?.as_bool())))
                .reduce(|a, b| (a.0.max(b.0), a.1 && b.1))
        }
    }
    pub fn write(&self, c: &Channel, change: Change) -> WinResult<bool> {
        unsafe {
            if let Some(ep) = self.endpoint(c) {
                change.apply(
                    c,
                    |v| ep.SetMasterVolumeLevelScalar(v, null()),
                    |m| ep.SetMute(m, null()),
                )?;
                return Ok(true);
            }
            let mut found = false;
            let mut first_error = None;
            if c.channel_kind == "application" {
                for s in self.sessions(c) {
                    // A session can expire between enumeration and this write.
                    if let Err(e) = change.apply(
                        c,
                        |v| s.SetMasterVolume(v, null()),
                        |m| s.SetMute(m, null()),
                    ) {
                        first_error.get_or_insert(e);
                    }
                    found = true
                }
            }
            first_error.map_or(Ok(found), Err)
        }
    }
}
pub fn play_pause() -> Result<(), String> {
    use windows::Win32::UI::Input::KeyboardAndMouse::*;
    let key = |flags| INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: VK_MEDIA_PLAY_PAUSE,
                dwFlags: flags,
                ..Default::default()
            },
        },
    };
    let events = [
        key(KEYEVENTF_EXTENDEDKEY),
        key(KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP),
    ];
    // Send only the fixed media key, with its matching key-up in the same batch.
    let sent = unsafe { SendInput(&events, std::mem::size_of::<INPUT>() as i32) };
    if sent != events.len() as u32 {
        return Err("Windows не приняла команду воспроизведения / паузы".into());
    }
    Ok(())
}

const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const NAME: &str = "DJ Poltorashka Rust";
pub fn autostart() -> bool {
    RegKey::predef(HKEY_CURRENT_USER)
        .open_subkey(RUN)
        .and_then(|k| k.get_value::<String, _>(NAME))
        .is_ok()
}
pub fn set_autostart(enable: bool) -> std::io::Result<()> {
    let (key, _) = RegKey::predef(HKEY_CURRENT_USER).create_subkey(RUN)?;
    if enable {
        key.set_value(
            NAME,
            &format!("\"{}\" --background", std::env::current_exe()?.display()),
        )
    } else if autostart() {
        key.delete_value(NAME)
    } else {
        Ok(())
    }
}
pub fn installed() -> BTreeSet<String> {
    let mut paths = BTreeSet::new();
    for hive in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
        for (suffix, field) in [("App Paths", ""), ("Uninstall", "DisplayIcon")] {
            for view in [KEY_WOW64_32KEY, KEY_WOW64_64KEY] {
                let Ok(root) = RegKey::predef(hive).open_subkey_with_flags(
                    format!(r"Software\Microsoft\Windows\CurrentVersion\{suffix}"),
                    KEY_READ | view,
                ) else {
                    continue;
                };
                for sub in root.enum_keys().flatten() {
                    if let Ok(path) = root
                        .open_subkey(sub)
                        .and_then(|k| k.get_value::<String, _>(field))
                    {
                        if let Some(i) = path.to_ascii_lowercase().find(".exe") {
                            let exe = path[..i + 4].trim_start_matches('"');
                            if Path::new(exe).is_absolute() && Path::new(exe).is_file() {
                                paths.insert(exe.to_string());
                            }
                        }
                    }
                }
            }
        }
    }
    paths
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restoring_volume_never_exposes_the_louder_level() {
        let mut channel = Channel::new("master");
        for (muted, expected) in [(true, "mv"), (false, "vm")] {
            channel.muted = muted;
            let order = std::cell::RefCell::new(String::new());
            Change::Both(0.5)
                .apply(
                    &channel,
                    |_| {
                        order.borrow_mut().push('v');
                        Ok(())
                    },
                    |_| {
                        order.borrow_mut().push('m');
                        Ok(())
                    },
                )
                .unwrap();
            assert_eq!(order.into_inner(), expected);
        }
    }
}
