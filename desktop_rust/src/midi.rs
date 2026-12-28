//! WinMM devices stay on the engine thread. The OS callback only forwards CCs.
use crate::Event;
use std::sync::{mpsc::Sender, OnceLock};
use windows::Win32::Media::Audio::*;

static EVENTS: OnceLock<Sender<Event>> = OnceLock::new();
const MIM_DATA: u32 = 0x3c3;

unsafe extern "system" fn receive(_: HMIDIIN, msg: u32, generation: usize, word: usize, _: usize) {
    if msg == MIM_DATA && word & 0xff == 0xbf {
        if let Some(tx) = EVENTS.get() {
            let _ = tx.send(Event::Midi(
                generation,
                (word >> 8) as u8,
                (word >> 16) as u8,
            ));
        }
    }
}

fn name(raw: [u16; 32]) -> String {
    String::from_utf16_lossy(&raw[..raw.iter().position(|v| *v == 0).unwrap_or(raw.len())])
}

#[derive(Default)]
pub struct Devices {
    pub inputs: Vec<(u32, String)>,
    pub outputs: Vec<(u32, String)>,
}
impl Devices {
    pub fn scan() -> Self {
        // WinMM IDs can change when a virtual port is recreated.
        unsafe {
            let inputs = (0..midiInGetNumDevs())
                .filter_map(|i| {
                    let mut caps = MIDIINCAPSW::default();
                    (midiInGetDevCapsW(i as usize, &mut caps, size_of::<MIDIINCAPSW>() as u32) == 0)
                        .then(|| (i, name(caps.szPname)))
                })
                .collect();
            let outputs = (0..midiOutGetNumDevs())
                .filter_map(|i| {
                    let mut caps = MIDIOUTCAPSW::default();
                    (midiOutGetDevCapsW(i as usize, &mut caps, size_of::<MIDIOUTCAPSW>() as u32)
                        == 0)
                        .then(|| (i, name(caps.szPname)))
                })
                .filter(|(_, name)| name != "Microsoft GS Wavetable Synth")
                .collect();
            Self { inputs, outputs }
        }
    }
}
pub struct Link {
    input: HMIDIIN,
    output: HMIDIOUT,
}
impl Link {
    pub fn open(
        input: u32,
        output: u32,
        tx: &Sender<Event>,
        generation: usize,
    ) -> Result<Self, String> {
        EVENTS.get_or_init(|| tx.clone());
        let mut link = Self {
            input: HMIDIIN::default(),
            output: HMIDIOUT::default(),
        };
        unsafe {
            check(
                midiOutOpen(&mut link.output, output, 0, 0, CALLBACK_NULL),
                "открыть MIDI-выход",
            )?;
            check(
                midiInOpen(
                    &mut link.input,
                    input,
                    receive as *const () as usize,
                    generation,
                    CALLBACK_FUNCTION,
                ),
                "открыть MIDI-вход",
            )?;
            check(midiInStart(link.input), "включить MIDI-вход")?;
        }
        Ok(link)
    }
    pub fn write(&self, cc: u8, value: u8) -> Result<(), String> {
        let word = u32::from_le_bytes([0xbe, cc, value, 0]);
        unsafe { check(midiOutShortMsg(self.output, word), "отправить MIDI") }
    }
}
fn check(code: u32, action: &str) -> Result<(), String> {
    if code == 0 {
        Ok(())
    } else {
        Err(format!(
            "Не удалось {action} (WinMM {code}). Обновите порты."
        ))
    }
}
impl Drop for Link {
    fn drop(&mut self) {
        unsafe {
            if !self.input.is_invalid() {
                midiInStop(self.input);
                midiInReset(self.input);
                midiInClose(self.input);
            }
            if !self.output.is_invalid() {
                midiOutClose(self.output);
            }
        }
    }
}
