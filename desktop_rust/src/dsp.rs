//! Mono voice path. Pitch heads share input history, never the sound pad bus.
use crate::model::Pad;
use std::f32::consts::{PI, TAU};

struct Biquad {
    b: f32,
    m: f32,
    a1: f32,
    a2: f32,
    x: f32,
    y: f32,
}
impl Biquad {
    fn new(rate: f32, hz: f32, high: bool) -> Self {
        let angle = TAU * (hz / rate).min(0.45);
        let alpha = angle.sin() / 2f32.sqrt();
        let sign = if high { -1. } else { 1. };
        let b = (1. - sign * angle.cos()) / 2. / (1. + alpha);
        Self {
            b,
            m: sign * 2. * b,
            a1: -2. * angle.cos() / (1. + alpha),
            a2: (1. - alpha) / (1. + alpha),
            x: 0.,
            y: 0.,
        }
    }
    fn push(&mut self, v: f32) -> f32 {
        let out = self.b * v + self.x;
        self.x = self.m * v - self.a1 * out + self.y;
        self.y = self.b * v - self.a2 * out;
        out
    }
}
struct Pitch {
    ring: Vec<f32>,
    ratio: f64,
    frame: usize,
    hop: usize,
    search: usize,
    stride: usize,
    probe: usize,
    delay: usize,
    head: f64,
    old: f64,
    age: usize,
    overlap: bool,
}
impl Pitch {
    fn new(rate: f32, semi: i8) -> Self {
        let ratio = 2f64.powf(semi as f64 / 12.);
        let hop = (rate * 0.020).round() as usize;
        let stride = ((rate / 6000.).round() as usize).max(1);
        let search = (rate * 0.008).round() as usize;
        let probe = (rate * 0.006).round() as usize;
        let delay = (2. * hop as f64 * (ratio - 1.)).ceil() as usize + search + 2;
        let history = (2. * hop as f64 * (1. - ratio)).ceil() as usize;
        Self {
            ring: vec![0.; delay + search + history.max(history / 2 + probe) + 4],
            ratio,
            frame: 0,
            hop,
            search,
            stride,
            probe,
            delay,
            head: 0.,
            old: 0.,
            age: 0,
            overlap: false,
        }
    }
    fn read(&self, pos: f64) -> f32 {
        let k = pos as usize;
        let n = self.ring.len();
        let a = self.ring[k % n];
        a + (self.ring[(k + 1) % n] - a) * pos.fract() as f32
    }
    // Normalized correlation aligns the two heads at the start of a crossfade.
    fn align(&self, start: usize) -> usize {
        let n = self.ring.len();
        let reference = self.old.round() as usize;
        let mut best = start;
        let mut score = 0.4;
        for offset in (0..=2 * self.search).step_by(self.stride) {
            let candidate = start + offset - self.search;
            let (mut x, mut y, mut xx, mut yy, mut xy, mut count) = (0., 0., 0., 0., 0., 0.);
            for k in (0..self.probe).step_by(self.stride) {
                let a = self.ring[(reference + k - self.probe) % n];
                let b = self.ring[(candidate + k - self.probe) % n];
                x += a;
                y += b;
                xx += a * a;
                yy += b * b;
                xy += a * b;
                count += 1.;
            }
            let norm = ((xx - x * x / count).max(0.) * (yy - y * y / count).max(0.)).sqrt();
            if norm > 1e-12 {
                let s = (xy - x * y / count) / norm
                    - 0.04 * offset.abs_diff(self.search) as f32 / self.search as f32;
                if s > score {
                    score = s;
                    best = candidate
                }
            }
        }
        best
    }
    fn push(&mut self, v: f32) -> Option<f32> {
        let n = self.ring.len();
        self.ring[self.frame % n] = v;
        self.frame += 1;
        if self.frame < n {
            return None;
        }
        let start = self.frame - 1 - self.delay;
        if self.frame == n {
            self.head = start as f64;
            self.old = self.head
        }
        if self.age == self.hop {
            self.old = self.head;
            self.head = self.align(start) as f64;
            self.age = 0;
            self.overlap = true
        }
        let w = if self.overlap {
            0.5 - 0.5 * (PI * self.age as f32 / self.hop as f32).cos()
        } else {
            1.
        };
        let out = self.read(self.old) * (1. - w) + self.read(self.head) * w;
        self.age += 1;
        self.head += self.ratio;
        self.old += self.ratio;
        Some(out)
    }
}
pub struct Voice {
    effect: String,
    rate: f32,
    phase: f32,
    band: f32,
    high: Biquad,
    low: Biquad,
    echo: Vec<f32>,
    cursor: usize,
    lead: Option<Pitch>,
    lower: Option<Pitch>,
    mix: f32,
    hold: usize,
    noise: u32,
}
impl Voice {
    pub fn new(rate: u32, pad: &Pad) -> Self {
        let rate = rate as f32;
        let effect = pad.voice_effect.clone().unwrap_or_default();
        let monster = effect == "monster";
        let semi = pad.pitch_semitones;
        let pitch = |s| {
            if s == 0 {
                None
            } else {
                Some(Pitch::new(rate, s))
            }
        };
        Self {
            lead: pitch(if monster { semi - 6 } else { semi }),
            lower: if monster { pitch(semi - 12) } else { None },
            effect,
            rate,
            phase: 0.,
            band: 0.,
            high: Biquad::new(rate, 430., true),
            low: Biquad::new(rate, 2800., false),
            echo: vec![0.; 3 * (rate * 0.18).round() as usize],
            cursor: 0,
            mix: 0.,
            hold: 0,
            noise: 12345,
        }
    }
    pub fn sample(&mut self, dry: f32) -> f32 {
        if self.effect.is_empty() {
            return dry;
        }
        let main = self.lead.as_mut().map_or(Some(dry), |p| p.push(dry));
        let low = self.lower.as_mut().map_or(Some(dry), |p| p.push(dry));
        let (Some(v), Some(octave)) = (main, low) else {
            return dry;
        };
        let wet = match self.effect.as_str() {
            "robot" => {
                let out = v * (0.25 + 0.75 * self.phase.sin());
                self.phase = (self.phase + TAU * 45. / self.rate) % TAU;
                out
            }
            "radio" => {
                let tail = (self.rate * 0.055) as usize;
                if dry.abs() >= 0.009 {
                    self.hold = (self.rate * 0.13) as usize + tail
                }
                let mut hiss = 0.;
                if self.hold > 0 {
                    if self.hold <= tail {
                        self.noise = self.noise.wrapping_mul(1664525).wrapping_add(1013904223);
                        hiss = (self.noise as f32 / u32::MAX as f32 * 2. - 1.)
                            * 0.13
                            * self.hold as f32
                            / tail as f32
                    }
                    self.hold -= 1
                }
                2.3 * self
                    .low
                    .push((6. * self.high.push(v)).clamp(-0.24, 0.24) + hiss)
            }
            "monster" => {
                self.band += (1. - (-TAU * (4300. / self.rate).min(0.45)).exp())
                    * (0.82 * v + 0.28 * octave - self.band);
                self.band
            }
            "echo" => {
                let n = self.echo.len();
                let i = self.cursor;
                let out = 0.85 * v
                    + 0.40 * self.echo[(i + 2 * n / 3) % n]
                    + 0.22 * self.echo[(i + n / 3) % n]
                    + 0.12 * self.echo[i];
                self.echo[i] = v;
                self.cursor = (i + 1) % n;
                out
            }
            _ => v,
        };
        self.mix = (self.mix + 1. / (self.rate * 0.005)).min(1.);
        (dry + self.mix * (wet - dry)).clamp(-1., 1.)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn echo() {
        let mut v = Voice::new(
            48000,
            &Pad {
                voice_effect: Some("echo".into()),
                ..Pad::default()
            },
        );
        v.sample(1.);
        for _ in 1..8640 {
            assert_eq!(v.sample(0.), 0.)
        }
        assert!((v.sample(0.) - 0.4).abs() < 0.001)
    }
    #[test]
    fn pitch_and_layers() {
        for semi in [-12, 0, 12] {
            for kind in ["monster", "robot", "radio", "pitch"] {
                let mut v = Voice::new(
                    44100,
                    &Pad {
                        voice_effect: Some(kind.into()),
                        pitch_semitones: semi,
                        ..Default::default()
                    },
                );
                for i in 0..18000 {
                    assert!(v.sample((i as f32 * 0.023).sin()).abs() <= 1.)
                }
            }
        }
    }
}
