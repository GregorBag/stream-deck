//! Gestures for file pads only. Effects and media keys fire on the down edge.
use crate::audio::{Audio, Clip};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

const HOLD: Duration = Duration::from_millis(250);

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Source {
    Panel,
    Screen,
}

struct Press {
    source: Source,
    deadline: Instant,
    repeating: bool,
    retrigger: bool,
    // Keep even a very short clip available until the gesture is resolved.
    clip: Option<Arc<Clip>>,
}

#[derive(Default)]
pub struct Playback {
    press: Option<Press>,
    cache: Option<Arc<Clip>>,
    generation: u64,
    decoding: bool,
}

impl Playback {
    // A generation is returned only when the caller must start a decoder.
    pub fn down(
        &mut self,
        audio: &Audio,
        i: usize,
        source: Source,
        at: Instant,
    ) -> Result<Option<u64>, String> {
        if self.press.is_some() {
            return Ok(None);
        }
        let current = audio.current(i);
        let retrigger = current.is_some();
        let clip = current.or_else(|| self.cache.clone());
        self.press = Some(Press {
            source,
            deadline: at + HOLD,
            repeating: false,
            retrigger,
            clip: clip.clone(),
        });
        // Wait for release before restarting an already playing sound. A hold
        // followed by release can then cut it off without replaying the intro.
        if !retrigger {
            if let Some(clip) = clip {
                audio.play(i, clip, false)?;
            } else if !self.decoding {
                self.generation += 1;
                self.decoding = true;
                return Ok(Some(self.generation));
            }
        }
        Ok(None)
    }

    pub fn decoded(
        &mut self,
        audio: &Audio,
        i: usize,
        generation: u64,
        result: Result<Arc<Clip>, String>,
    ) -> Result<(), String> {
        if !self.decoding || generation != self.generation {
            return Ok(());
        }
        self.decoding = false;
        let clip = result?;
        if clip.cacheable() {
            self.cache = Some(clip.clone());
        }
        let mut looping = false;
        if let Some(press) = &mut self.press {
            press.clip = Some(clip.clone());
            looping = press.repeating;
        }
        audio.play(i, clip, looping)
    }

    pub fn deadline(&self) -> Option<Instant> {
        self.press
            .as_ref()
            .filter(|p| !p.repeating)
            .map(|p| p.deadline)
    }

    pub fn tick(&mut self, audio: &Audio, i: usize, now: Instant) -> Result<bool, String> {
        if let Some(press) = &mut self.press {
            if !press.repeating && now >= press.deadline {
                press.repeating = true;
                if let Some(clip) = &press.clip {
                    audio.play(i, clip.clone(), true)?;
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }

    pub fn up(
        &mut self,
        audio: &Audio,
        i: usize,
        source: Source,
        at: Instant,
    ) -> Result<(), String> {
        if let Some(press) = self.press.take_if(|p| p.source == source) {
            if press.repeating || at >= press.deadline {
                self.stop(audio, i);
            } else if press.retrigger {
                if let Some(clip) = press.clip {
                    audio.play(i, clip, false)?;
                }
            }
        }
        Ok(())
    }

    pub fn cancel(&mut self, audio: &Audio, i: usize, source: Source) {
        if self.press.as_ref().is_some_and(|p| p.source == source) {
            self.stop(audio, i);
        }
    }

    fn stop(&mut self, audio: &Audio, i: usize) {
        self.press = None;
        self.decoding = false;
        audio.stop(i);
    }

    pub fn reset(&mut self, audio: &Audio, i: usize) {
        self.stop(audio, i);
        self.cache = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tap_allows_late_decode_but_hold_cancels_it_even_before_tick() {
        let audio = Audio::default();
        let mut pad = Playback::default();
        let now = Instant::now();
        let first = pad.down(&audio, 0, Source::Panel, now).unwrap().unwrap();
        pad.up(&audio, 0, Source::Panel, now + Duration::from_millis(80))
            .unwrap();
        assert!(pad.decoding);
        pad.down(&audio, 0, Source::Panel, now).unwrap();
        pad.up(&audio, 0, Source::Panel, now + HOLD).unwrap();
        assert!(!pad.decoding);
        let next = pad.down(&audio, 0, Source::Panel, now).unwrap().unwrap();
        assert_ne!(first, next);
        pad.decoded(&audio, 0, first, Err("stale".into())).unwrap();
        assert!(pad.decoding);
    }

    #[test]
    fn hold_is_owned_by_its_input_and_cancelled_on_disconnect() {
        let audio = Audio::default();
        let mut pad = Playback::default();
        let now = Instant::now();
        pad.down(&audio, 2, Source::Panel, now).unwrap();
        pad.tick(&audio, 2, now + HOLD).unwrap();
        assert!(pad.press.as_ref().unwrap().repeating);
        pad.cancel(&audio, 2, Source::Screen);
        assert!(pad.press.is_some());
        pad.cancel(&audio, 2, Source::Panel);
        assert!(!pad.decoding && pad.press.is_none());
    }
}
