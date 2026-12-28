//! LEDS v1 sends eight perimeter pixels, then the sixteen button pixels.
//! Both the serial worker and the settings preview sample the same animation.
use crate::model::{Config, Settings};
use crate::performance::{Clock, Performance, PAD_NUMBERS};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{fmt::Write, time::Duration};

type Rgb = [u8; 3];

#[derive(Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    #[default]
    Static,
    Pulse,
    Garland,
    Chase,
    Spectrum,
    Twin,
    Sparks,
}

pub const DEFAULT_SPEED: u8 = 5;

fn color(palette: &Value, key: &str) -> Rgb {
    let hex = palette[key].as_str().unwrap_or("").trim_start_matches('#');
    let [_, r, g, b] = u32::from_str_radix(hex, 16)
        .unwrap_or_default()
        .to_be_bytes();
    [r, g, b]
}

fn scale(rgb: Rgb, factor: f64) -> Rgb {
    rgb.map(|v| (v as f64 * factor.clamp(0., 1.)).round_ties_even() as u8)
}

// Match the exact half-to-even brightness cap in the firmware.
fn dim(rgb: Rgb, brightness: u8) -> Rgb {
    rgb.map(|v| (v as f64 * brightness.min(100) as f64 / 100.).round_ties_even() as u8)
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Perimeter {
    mode: Mode,
    speed: u8,
    primary: Rgb,
    secondary: Rgb,
}

impl Perimeter {
    fn new(palette: &Value) -> Self {
        Self {
            mode: serde_json::from_value(palette["perimeter_mode"].clone()).unwrap_or_default(),
            speed: palette["perimeter_speed"]
                .as_u64()
                .filter(|v| (1..=10).contains(v))
                .unwrap_or(DEFAULT_SPEED as u64) as u8,
            primary: color(palette, "perimeter"),
            secondary: color(palette, "perimeter_secondary"),
        }
    }

    fn period(&self) -> f64 {
        // Equal slider increments give equal ratios of speeds, from 8 s to 1 s.
        let seconds = 8. * 2f64.powf((1. - self.speed as f64) / 3.);
        seconds
            * match self.mode {
                Mode::Spectrum => 2.5,
                Mode::Sparks => 4.,
                _ => 1.,
            }
    }

    fn pixels(&self, phase: f64) -> [Rgb; 8] {
        let wave = 0.5 + 0.5 * (phase * std::f64::consts::TAU).cos();
        match self.mode {
            Mode::Static => [self.primary; 8],
            Mode::Pulse => [scale(self.primary, 0.06 + 0.94 * wave); 8],
            Mode::Garland => std::array::from_fn(|i| {
                if i % 2 == 0 {
                    scale(self.primary, 0.1 + 0.9 * wave)
                } else {
                    scale(self.secondary, 1. - 0.9 * wave)
                }
            }),
            Mode::Chase | Mode::Twin => std::array::from_fn(|i| {
                // A bright head crosses the seam between LED 8 and LED 1 smoothly.
                let glow = |index: f64| {
                    let behind = (phase * 8. - index).rem_euclid(8.);
                    (1. - behind / 2.7).max(behind - 7.).max(0.).powi(2)
                };
                let mut level = glow(i as f64);
                if self.mode == Mode::Twin {
                    level = level.max(glow(-(i as f64)));
                }
                scale(self.primary, level)
            }),
            Mode::Spectrum => {
                let rgb = [0., 4., 2.].map(|shift| {
                    let x = (phase * 6. + shift) % 6.;
                    (255. * ((x - 3.).abs() - 1.).clamp(0., 1.)).round() as u8
                });
                [rgb; 8]
            }
            Mode::Sparks => {
                // Pseudorandom order with no immediate repeats; include fading
                // sparks from the preceding cycle to avoid a visible seam.
                const ORDER: [usize; 32] = [
                    3, 0, 6, 2, 7, 4, 1, 5, 2, 4, 7, 1, 5, 0, 3, 6, 4, 0, 5, 3, 1, 6, 2, 7, 5, 1,
                    4, 6, 0, 7, 3, 2,
                ];
                let step = phase * ORDER.len() as f64;
                let mut pixels = [[0; 3]; 8];
                for age in 0..3 {
                    let index = ORDER[(step as usize + ORDER.len() - age) % ORDER.len()];
                    pixels[index] = scale(
                        self.primary,
                        (1. - (age as f64 + step.fract()) / 3.).powi(2),
                    );
                }
                pixels
            }
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Scene {
    perimeter: Perimeter,
    buttons: [Rgb; 16],
    brightness: u8,
    clock: Option<Clock>,
    blinking: u8,
}

fn live_ring(perimeter: &Perimeter, phase: f64, period: f64) -> [Rgb; 8] {
    if phase * period < 0.085 {
        [[255; 3]; 8]
    } else {
        perimeter.pixels(phase)
    }
}

#[test]
fn live_downbeat_and_quarters() {
    let p = Perimeter {
        mode: Mode::Chase,
        speed: 1,
        primary: [200; 3],
        secondary: [0; 3],
    };
    let period = 240. / 130.;
    assert_eq!(live_ring(&p, 0., period), [[255; 3]; 8]);
    assert_ne!(live_ring(&p, 0.06, period), [[255; 3]; 8]);
    for i in 1..8 {
        assert_eq!(live_ring(&p, i as f64 / 8., period)[i], p.primary);
    }
}

impl Scene {
    pub fn new(
        cfg: &Config,
        settings: &Settings,
        playing: &[usize],
        fx: Option<usize>,
        flashes: &[bool; 8],
    ) -> Self {
        let palette = settings.palette(cfg.active_preset_slot);
        let mut buttons = [[0; 3]; 16];
        for (i, pad) in cfg.active.sound_buttons.iter().enumerate() {
            let key = if pad.play_pause {
                if flashes[i] {
                    "media_pressed"
                } else {
                    "media_ready"
                }
            } else if pad.voice_effect.is_some() {
                if fx == Some(i) {
                    "voice_effect_active"
                } else {
                    "voice_effect_ready"
                }
            } else if pad.sound_id.is_none() {
                "sound_unassigned"
            } else if playing.contains(&i) {
                "sound_playing"
            } else {
                "sound_ready"
            };
            buttons[i] = color(palette, key);
        }
        for (i, c) in cfg.active.channels.iter().enumerate() {
            buttons[8 + i] = color(
                palette,
                if !c.assigned() {
                    "mute_unassigned"
                } else if c.muted {
                    "mute_muted"
                } else {
                    "mute_active"
                },
            );
        }
        for (i, preset) in cfg.presets.iter().enumerate() {
            buttons[12 + i] = color(
                palette,
                if preset.is_none() {
                    "preset_empty"
                } else if cfg.active_preset_slot == Some(i + 1) {
                    "preset_active"
                } else {
                    "preset_saved"
                },
            );
        }
        Self {
            perimeter: Perimeter::new(palette),
            buttons,
            brightness: settings.brightness.min(100),
            clock: None,
            blinking: 0,
        }
    }

    pub fn live(fl: &Performance, brightness: u8) -> Self {
        const COLORS: [Rgb; 4] = [
            [59, 212, 144],
            [73, 157, 255],
            [192, 120, 255],
            [255, 171, 66],
        ];
        let mut buttons = [[0; 3]; 16];
        let mut blinking = 0;
        let sections = fl.sections_held(std::time::Instant::now());
        // Daft Punk is the only bank active in every section.
        let bank = if sections { 2 } else { fl.bank };
        let clock = fl.state.clock();
        for (i, num) in PAD_NUMBERS.iter().enumerate() {
            let status = fl.state.clips[bank * 8 + num - 1];
            buttons[i] = if status & 10 != 0 {
                blinking |= 1 << i;
                if status & 8 != 0 {
                    [255, 20, 20]
                } else {
                    [255, 187, 0]
                }
            } else if status & 4 != 0 {
                [5, 255, 42]
            } else if status != 0 {
                scale(COLORS[bank], 0.22)
            } else {
                [0; 3]
            };
        }
        for i in 0..4 {
            buttons[12 + i] = if sections {
                [255; 3]
            } else {
                scale(COLORS[i], if i == bank { 1. } else { 0.12 })
            };
            if fl.state.live {
                buttons[8 + i] = if fl.state.muted[i] {
                    [255, 22, 12]
                } else {
                    [8, 110, 24]
                };
            }
        }
        let mut perimeter = Perimeter {
            mode: Mode::Chase,
            speed: 5,
            primary: COLORS[bank],
            secondary: [0; 3],
        };
        if clock.is_none() {
            perimeter.mode = Mode::Static;
            perimeter.primary = scale(COLORS[bank], 0.08);
        }
        Self {
            perimeter,
            buttons,
            brightness,
            clock,
            blinking,
        }
    }

    fn ring(&self, elapsed: Duration) -> [Rgb; 8] {
        if let Some(clock) = self.clock {
            let period = 2400. / clock.tempo as f64;
            let phase =
                (clock.phase as f64 / 128. + clock.at.elapsed().as_secs_f64() / period).fract();
            return live_ring(&self.perimeter, phase, period);
        }
        self.perimeter
            .pixels((elapsed.as_secs_f64() / self.perimeter.period()).fract())
    }
    pub fn animated(&self) -> bool {
        self.brightness != 0 && (self.perimeter.mode != Mode::Static || self.blinking != 0)
    }

    pub fn frame(&self, elapsed: Duration) -> String {
        let mut buttons = self.buttons;
        if self.blinking != 0 && elapsed.as_millis() % 320 >= 160 {
            for (i, rgb) in buttons[..8].iter_mut().enumerate() {
                if self.blinking & (1 << i) != 0 {
                    *rgb = [0; 3];
                }
            }
        }
        let mut frame = String::with_capacity(153);
        write!(frame, "LEDS {} ", self.brightness).unwrap();
        for rgb in self.ring(elapsed).into_iter().chain(buttons) {
            for value in dim(rgb, self.brightness) {
                write!(frame, "{value:02X}").unwrap();
            }
        }
        frame
    }
}

// One cycle per settings change. No per-frame WebView IPC or serial traffic
// when previewing another preset.
pub fn preview(palette: &Value, brightness: u8) -> (u32, Vec<[Rgb; 8]>) {
    let perimeter = Perimeter::new(palette);
    let count = match perimeter.mode {
        Mode::Static => 1,
        Mode::Sparks => 256,
        _ => 64,
    };
    let frames = (0..=count)
        .map(|i| {
            perimeter
                .pixels(i as f64 / count as f64)
                .map(|rgb| dim(rgb, brightness))
        })
        .collect();
    ((perimeter.period() * 1000.).round() as u32, frames)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Pad;

    #[test]
    fn static_frame_and_media_flash_are_independent() {
        let mut cfg = Config::default();
        let mut s = Settings::default();
        s.set_color(0, "media_ready", "#884400").unwrap();
        s.set_color(0, "media_pressed", "#FFFFFF").unwrap();
        for i in [0, 7] {
            cfg.active.sound_buttons[i] = Pad {
                play_pause: true,
                display_name: Some("Пуск / пауза".into()),
                ..Pad::default()
            };
        }
        let scene = Scene::new(&cfg, &s, &[], None, &[false; 8]);
        assert!(!scene.animated());
        let frame = scene.frame(Duration::ZERO);
        assert_eq!(frame.len(), 152);
        assert!(frame.starts_with("LEDS 50 503580"));
        let mut flashes = [false; 8];
        flashes[7] = true;
        let lit = Scene::new(&cfg, &s, &[], None, &flashes).frame(Duration::ZERO);
        assert_eq!(&frame[98..104], "442200");
        assert_eq!(&lit[98..104], "808080");
        assert_eq!(&frame[..98], &lit[..98]);
        assert_eq!(&frame[104..], &lit[104..]);
    }

    #[test]
    fn animations_match_preview_and_leave_button_bytes_unchanged() {
        let cfg = Config::default();
        let mut s = Settings::default();
        for mode in ["pulse", "garland", "chase", "spectrum", "twin", "sparks"] {
            s.set_mode(0, mode).unwrap();
            s.set_speed(0, "10").unwrap();
            let scene = Scene::new(&cfg, &s, &[], None, &[false; 8]);
            assert!(scene.animated());
            let (duration, frames) = preview(&s.common, s.brightness);
            assert_eq!(frames.first(), frames.last(), "{mode}");
            assert!(frames.iter().any(|f| f != &frames[0]), "{mode}");
            let first = scene.frame(Duration::ZERO);
            for (i, pixels) in frames.iter().enumerate() {
                let elapsed = Duration::from_secs_f64(
                    duration as f64 * i as f64 / (1000. * (frames.len() - 1) as f64),
                );
                let frame = scene.frame(elapsed);
                assert_eq!(&frame[56..], &first[56..], "{mode}");
                let expected: String = pixels
                    .iter()
                    .flatten()
                    .map(|b| format!("{b:02X}"))
                    .collect();
                assert_eq!(&frame[8..56], expected, "{mode}");
            }
            s.set_speed(0, "1").unwrap();
            assert!(preview(&s.common, s.brightness).0 > duration);
        }
    }

    #[test]
    fn brightness_stays_within_protocol_limit() {
        for brightness in 0..=100 {
            let max = (255. * brightness as f64 / 100.).round_ties_even() as u8;
            for v in 0..=255 {
                assert!(dim([v; 3], brightness)[0] <= max);
            }
        }
    }
}
