use crate::{
    dsp::Voice,
    model::{Pad, Settings},
};
use cpal::{
    traits::{DeviceTrait, HostTrait, StreamTrait},
    Device, FromSample, Sample, SampleFormat, SizedSample, Stream, StreamConfig,
};
use serde_json::{json, Value};
use std::{
    collections::VecDeque,
    fs::File,
    io::ErrorKind,
    path::Path,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
};
use symphonia::core::{audio::SampleBuffer, errors::Error, io::MediaSourceStream, probe::Hint};

pub struct Clip {
    frames: Vec<[f32; 2]>,
    rate: u32,
}
impl Clip {
    // At most 8 MiB cached per pad, independently of long one-shot recordings.
    pub fn cacheable(&self) -> bool {
        self.frames.len() <= 1_048_576
    }
}
pub fn decode(path: &Path) -> Result<Arc<Clip>, String> {
    let file = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut hint = Hint::new();
    if let Some(ext) = path.extension().and_then(|s| s.to_str()) {
        hint.with_extension(ext);
    }
    let mut reader = symphonia::default::get_probe()
        .format(
            &hint,
            MediaSourceStream::new(Box::new(file), Default::default()),
            &Default::default(),
            &Default::default(),
        )
        .map_err(|e| e.to_string())?
        .format;
    let track = reader.default_track().ok_or("В файле нет аудиодорожки")?;
    let id = track.id;
    let mut decoder = symphonia::default::get_codecs()
        .make(&track.codec_params, &Default::default())
        .map_err(|e| e.to_string())?;
    let mut clip = Clip {
        frames: Vec::new(),
        rate: 0,
    };
    loop {
        let packet = match reader.next_packet() {
            Ok(p) => p,
            Err(Error::IoError(e)) if e.kind() == ErrorKind::UnexpectedEof => break,
            Err(e) => return Err(e.to_string()),
        };
        if packet.track_id() != id {
            continue;
        }
        let buf = decoder.decode(&packet).map_err(|e| e.to_string())?;
        let spec = *buf.spec();
        if spec.rate == 0 || spec.channels.is_empty() || (clip.rate != 0 && clip.rate != spec.rate)
        {
            return Err("Некорректный формат аудиодорожки".into());
        }
        clip.rate = spec.rate;
        let mut samples = SampleBuffer::<f32>::new(buf.capacity() as u64, spec);
        samples.copy_interleaved_ref(buf);
        for pair in samples.samples().chunks(spec.channels.count()) {
            if pair.iter().any(|v| !v.is_finite()) {
                return Err("Некорректные данные аудиодорожки".into());
            }
            clip.frames
                .push([pair[0], *pair.get(1).unwrap_or(&pair[0])])
        }
        if clip.frames.len() > 32_000_000 {
            return Err("Слишком длинная запись для звуковой кнопки".into());
        }
    }
    if clip.frames.is_empty() || clip.rate == 0 {
        return Err("Пустой звуковой файл".into());
    }
    Ok(Arc::new(clip))
}
#[derive(Clone)]
struct Track {
    clip: Arc<Clip>,
    cursor: f64,
    looping: bool,
}
type Tracks = [Option<Track>; 8];
struct Bus {
    tracks: Tracks,
    voice: VecDeque<f32>,
    mic_rate: f64,
    phase: f64,
    mic_gain: f32,
    sound_gain: f32,
}
impl Default for Bus {
    fn default() -> Self {
        Self {
            tracks: Default::default(),
            voice: VecDeque::with_capacity(48000),
            mic_rate: 0.,
            phase: 0.,
            mic_gain: 0.5,
            sound_gain: 0.5,
        }
    }
}
impl Bus {
    fn set_gains(&mut self, settings: &Settings) {
        self.mic_gain = settings.microphone_gain as f32 / 200.;
        self.sound_gain = settings.sound_gain as f32 / 200.;
    }

    fn render<T: Sample + FromSample<f32>>(&mut self, out: &mut [T], channels: usize, rate: f64) {
        let mut active = self.tracks.iter().flatten().count();
        let mut gain = self.sound_gain / active.max(1) as f32;
        let target = self.mic_rate * 0.04;
        let correction = 1.
            + ((self.voice.len() as f64 - target) / (3. * self.mic_rate.max(1.)))
                .clamp(-0.02, 0.02);
        let step = self.mic_rate / rate * correction;
        for dest in out.chunks_mut(channels) {
            let mut voice = 0.;
            if self.voice.len() > 1 {
                voice = (self.voice[0] + (self.voice[1] - self.voice[0]) * self.phase as f32)
                    * self.mic_gain;
                self.phase += step;
                while self.phase >= 1. {
                    self.voice.pop_front();
                    self.phase -= 1.
                }
            }
            let mut pair = [voice; 2];
            for slot in &mut self.tracks {
                let Some(t) = slot else { continue };
                let i = t.cursor as usize;
                let a = t.clip.frames[i];
                let end = if t.looping { &t.clip.frames[0] } else { &a };
                let b = t.clip.frames.get(i + 1).unwrap_or(end);
                for k in 0..2 {
                    pair[k] += (a[k] + (b[k] - a[k]) * t.cursor.fract() as f32) * gain
                }
                t.cursor += t.clip.rate as f64 / rate;
                if t.cursor >= t.clip.frames.len() as f64 {
                    if t.looping {
                        t.cursor %= t.clip.frames.len() as f64;
                    } else {
                        active -= 1;
                        *slot = None;
                    }
                }
            }
            // Ended tracks must stop attenuating the next frame, even when
            // the two outputs use different callback buffer sizes.
            gain = self.sound_gain / active.max(1) as f32;
            for (i, s) in dest.iter_mut().enumerate() {
                let v = if channels == 1 {
                    (pair[0] + pair[1]) * 0.5
                } else {
                    pair.get(i).copied().unwrap_or_default()
                };
                *s = T::from_sample(v.clamp(-1., 1.))
            }
        }
    }
}
type Shared = Arc<Mutex<Bus>>;
type ErrorFlag = Arc<AtomicBool>;
fn output<T: SizedSample + FromSample<f32>>(
    dev: &Device,
    c: &StreamConfig,
    bus: Shared,
    failed: ErrorFlag,
) -> Result<Stream, String> {
    let n = c.channels as usize;
    let rate = c.sample_rate.0 as f64;
    dev.build_output_stream(
        c,
        move |out: &mut [T], _| {
            if let Ok(mut state) = bus.lock() {
                state.render(out, n, rate)
            } else {
                out.fill(T::EQUILIBRIUM)
            }
        },
        move |_| failed.store(true, Ordering::Relaxed),
        None,
    )
    .map_err(|e| e.to_string())
}
type Processor = Arc<Mutex<Option<Voice>>>;
fn input<T: SizedSample>(
    dev: &Device,
    c: &StreamConfig,
    bus: Shared,
    processor: Processor,
    failed: ErrorFlag,
) -> Result<Stream, String>
where
    f32: FromSample<T>,
{
    let n = c.channels as usize;
    let rate = c.sample_rate.0 as usize;
    let mut batch = Vec::with_capacity(rate / 10);
    dev.build_input_stream(
        c,
        move |samples: &[T], _| {
            batch.clear();
            if let Ok(mut voice) = processor.lock() {
                for frame in samples.chunks(n) {
                    let mono = frame.iter().map(|s| f32::from_sample(*s)).sum::<f32>() / n as f32;
                    batch.push(voice.as_mut().map_or(mono, |fx| fx.sample(mono)));
                }
            }
            if let Ok(mut state) = bus.lock() {
                if state.voice.len() + batch.len() > rate / 4 {
                    state.voice.clear()
                }
                if state.voice.is_empty() {
                    state.voice.resize(rate / 40, 0.)
                }
                state.voice.extend(batch.iter().copied())
            }
        },
        move |_| failed.store(true, Ordering::Relaxed),
        None,
    )
    .map_err(|e| e.to_string())
}
macro_rules! stream {
    ($spec:expr,$fun:ident,$($arg:expr),*) => {
        match $spec.sample_format() {
            SampleFormat::F32 => $fun::<f32>($($arg),*),
            SampleFormat::I16 => $fun::<i16>($($arg),*),
            SampleFormat::I32 => $fun::<i32>($($arg),*),
            SampleFormat::U8 => $fun::<u8>($($arg),*),
            SampleFormat::I64 => $fun::<i64>($($arg),*),
            _ => Err("Формат устройства не поддерживается".into())
        }
    }
}
fn is_cable(s: &str) -> bool {
    let name = s.to_ascii_lowercase();
    name.contains("vb-audio virtual cable")
        || name.starts_with("cable output (")
        || name.starts_with("cable input (")
}
fn options(names: &[String], selected: &str) -> Vec<Value> {
    let mut opts = vec![json!({"value":"","text":"Системное устройство"})];
    for n in names {
        opts.push(json!({"value":n,"text":n}))
    }
    if !selected.is_empty() && !names.iter().any(|n| n == selected) {
        opts.push(json!({"value":selected,"text":format!("{selected} (недоступно)")}))
    }
    opts
}
#[derive(Default)]
pub struct Audio {
    streams: Vec<Stream>,
    buses: Vec<Shared>,
    processor: Processor,
    failed: ErrorFlag,
    rate: u32,
    pub status: String,
    inputs: Vec<String>,
    outputs: Vec<String>,
    signature: Vec<String>,
    retry: bool,
}
impl Audio {
    pub fn routing(&self, s: &Settings) -> Value {
        json!({
            "inputs": options(&self.inputs, &s.input_device),
            "monitors": options(&self.outputs, &s.monitor_device),
            "microphone_gain": s.microphone_gain,
            "sound_gain": s.sound_gain,
            "input_device": s.input_device,
            "monitor_device": s.monitor_device
        })
    }
    fn add_output(
        &mut self,
        dev: &Device,
        settings: &Settings,
        tracks: &Tracks,
    ) -> Result<Shared, String> {
        let spec = dev.default_output_config().map_err(|e| e.to_string())?;
        let mut state = Bus {
            tracks: tracks.clone(),
            ..Bus::default()
        };
        state.set_gains(settings);
        let bus = Arc::new(Mutex::new(state));
        let stream = stream!(
            spec,
            output,
            dev,
            &spec.config(),
            bus.clone(),
            self.failed.clone()
        )?;
        stream.play().map_err(|e| e.to_string())?;
        self.streams.push(stream);
        self.buses.push(bus.clone());
        Ok(bus)
    }
    fn add_input(&mut self, dev: &Device, bus: Shared, fx: Option<&Pad>) -> Result<(), String> {
        let spec = dev.default_input_config().map_err(|e| e.to_string())?;
        self.rate = spec.sample_rate().0;
        self.effect(fx);
        bus.lock().unwrap().mic_rate = self.rate as f64;
        let stream = stream!(
            spec,
            input,
            dev,
            &spec.config(),
            bus,
            self.processor.clone(),
            self.failed.clone()
        )?;
        stream.play().map_err(|e| e.to_string())?;
        self.streams.push(stream);
        Ok(())
    }
}

// WASAPI enumeration probes formats on each device. Never do this in the
// panel event loop while moving a fader or waiting for a button.
pub struct Devices {
    inputs: Vec<(String, Device)>,
    outputs: Vec<(String, Device)>,
    input_default: String,
    output_default: String,
}
impl Devices {
    pub fn scan() -> Self {
        let host = cpal::default_host();
        // CPAL's input_devices/output_devices try *every* supported format.
        // We only ever open the default mix format of each WASAPI endpoint.
        let mut inputs = Vec::new();
        let mut outputs = Vec::new();
        for dev in host.devices().into_iter().flatten() {
            let Ok(name) = dev.name() else { continue };
            if dev.default_output_config().is_ok() {
                outputs.push((name, dev));
            } else if !is_cable(&name) && dev.default_input_config().is_ok() {
                inputs.push((name, dev));
            }
        }
        let input_default = host
            .default_input_device()
            .and_then(|d| d.name().ok())
            .unwrap_or_default();
        let output_default = host
            .default_output_device()
            .and_then(|d| d.name().ok())
            .unwrap_or_default();
        Self {
            inputs,
            outputs,
            input_default,
            output_default,
        }
    }
}
impl Audio {
    pub fn update(
        &mut self,
        devices: Devices,
        s: &Settings,
        fx: Option<&Pad>,
        force: bool,
    ) -> bool {
        let Devices {
            inputs,
            outputs,
            input_default,
            output_default,
        } = devices;
        let signature: Vec<_> = inputs
            .iter()
            .chain(&outputs)
            .map(|p| p.0.clone())
            .chain([input_default.clone(), output_default.clone()])
            .collect();
        if !force
            && !self.retry
            && !self.failed.load(Ordering::Relaxed)
            && signature == self.signature
        {
            return false;
        }
        // Keep the remaining part of each pad when Windows switches endpoints.
        let tracks: Tracks = self
            .buses
            .iter()
            .find_map(|bus| {
                let b = bus.lock().ok()?;
                b.tracks
                    .iter()
                    .any(Option::is_some)
                    .then(|| b.tracks.clone())
            })
            .unwrap_or_default();
        self.signature = signature;
        self.streams.clear();
        self.buses.clear();
        self.rate = 0;
        self.effect(None);
        self.failed = ErrorFlag::default();
        self.retry = false;
        self.inputs = inputs.iter().map(|p| p.0.clone()).collect();
        self.outputs = outputs
            .iter()
            .filter(|(n, _)| !is_cable(n))
            .map(|p| p.0.clone())
            .collect();
        let monitor = if s.monitor_device.is_empty() {
            &output_default
        } else {
            &s.monitor_device
        };
        let mic = if s.input_device.is_empty() {
            &input_default
        } else {
            &s.input_device
        };
        let monitor_error = match outputs.iter().find(|(n, _)| n == monitor && !is_cable(n)) {
            Some((_, dev)) => self.add_output(dev, s, &tracks).err(),
            None => Some("Выберите устройство мониторинга".into()),
        };
        let cable = outputs
            .iter()
            .find(|(n, _)| is_cable(n) && n.to_lowercase().starts_with("cable input"));
        self.status = if let Some((_, dev)) = cable {
            match self.add_output(dev, s, &tracks) {
                Err(e) => {
                    self.retry = true;
                    format!("Ошибка VB-CABLE: {e}")
                }
                Ok(bus) => match inputs.iter().find(|(n, _)| n == mic).or_else(|| {
                    if s.input_device.is_empty() && inputs.len() == 1 {
                        inputs.first()
                    } else {
                        None
                    }
                }) {
                    Some((_, dev)) => match self.add_input(dev, bus, fx) {
                        Ok(()) => "активен".into(),
                        Err(e) => {
                            self.retry = true;
                            format!("Ошибка микрофона: {e}")
                        }
                    },
                    None => "Выберите физический микрофон".into(),
                },
            }
        } else {
            "VB-CABLE не найден".into()
        };
        if let Some(e) = monitor_error {
            self.retry |= self.buses.is_empty() && self.outputs.contains(monitor);
            self.status.push_str(&format!(" · {e}"))
        }
        true
    }
    pub fn set_gains(&self, s: &Settings) {
        for b in &self.buses {
            b.lock().unwrap().set_gains(s)
        }
    }
    pub fn effect(&self, fx: Option<&Pad>) {
        let proc = fx
            .filter(|_| self.rate > 0)
            .map(|p| Voice::new(self.rate, p));
        *self.processor.lock().unwrap() = proc
    }
    pub fn current(&self, i: usize) -> Option<Arc<Clip>> {
        self.buses.iter().find_map(|bus| {
            bus.lock().unwrap().tracks[i]
                .as_ref()
                .map(|t| t.clip.clone())
        })
    }

    pub fn stop(&self, i: usize) {
        for bus in &self.buses {
            bus.lock().unwrap().tracks[i] = None;
        }
    }

    pub fn play(&self, i: usize, clip: Arc<Clip>, looping: bool) -> Result<(), String> {
        if self.buses.is_empty() {
            return Err("Нет устройства воспроизведения".into());
        }
        for bus in &self.buses {
            let mut bus = bus.lock().unwrap();
            let slot = &mut bus.tracks[i];
            if let Some(track) = slot.as_mut().filter(|_| looping) {
                // A hold on a playing pad continues from its current cursor.
                track.looping = true;
            } else {
                *slot = Some(Track {
                    clip: clip.clone(),
                    cursor: 0.,
                    looping,
                });
            }
        }
        Ok(())
    }
    pub fn playing(&self) -> Vec<usize> {
        let mut on = [false; 8];
        for bus in &self.buses {
            for (i, t) in bus.lock().unwrap().tracks.iter().enumerate() {
                on[i] |= t.is_some()
            }
        }
        (0..8).filter(|&i| on[i]).collect()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn wav_decode_and_duplicate_mono() {
        let path = std::env::temp_dir().join(format!("{}.wav", uuid::Uuid::new_v4()));
        let mut bytes = b"RIFF".to_vec();
        bytes.extend(40u32.to_le_bytes());
        bytes.extend(b"WAVEfmt ");
        bytes.extend(16u32.to_le_bytes());
        bytes.extend([1, 0, 1, 0]);
        bytes.extend(48000u32.to_le_bytes());
        bytes.extend(96000u32.to_le_bytes());
        bytes.extend([2, 0, 16, 0]);
        bytes.extend(b"data");
        bytes.extend(4u32.to_le_bytes());
        bytes.extend([0, 64, 0, 192]);
        std::fs::write(&path, bytes).unwrap();
        let clip = decode(&path).unwrap();
        std::fs::remove_file(path).unwrap();
        assert_eq!(clip.rate, 48000);
        assert_eq!(clip.frames, vec![[0.5, 0.5], [-0.5, -0.5]]);
    }
    #[test]
    fn mix_and_stop() {
        let mut b = Bus {
            mic_rate: 48000.,
            ..Bus::default()
        };
        b.voice.extend([1.; 10]);
        let clip = Arc::new(Clip {
            rate: 24000,
            frames: vec![[1., -1.]],
        });
        for track in &mut b.tracks[..2] {
            *track = Some(Track {
                clip: clip.clone(),
                cursor: 0.,
                looping: false,
            })
        }
        let mut out = [0f32; 6];
        b.render(&mut out, 2, 48000.);
        assert_eq!(out, [1., 0., 1., 0., 0.5, 0.5]);
        assert!(b.tracks[0].is_none())
    }

    #[test]
    fn tap_then_hold_stops_without_restarting_and_short_samples_repeat() {
        use crate::pads::{Playback, Source};
        use std::time::{Duration, Instant};
        let audio = Audio {
            buses: vec![Shared::default()],
            ..Audio::default()
        };
        let clip = Arc::new(Clip {
            frames: vec![[1.; 2], [-1.; 2]],
            rate: 48000,
        });
        let mut pad = Playback::default();
        let start = Instant::now();
        let time = |ms| start + Duration::from_millis(ms);
        let generation = pad.down(&audio, 3, Source::Panel, start).unwrap().unwrap();
        pad.up(&audio, 3, Source::Panel, time(80)).unwrap();
        pad.decoded(&audio, 3, generation, Ok(clip)).unwrap();
        let render = |out: &mut [f32]| audio.buses[0].lock().unwrap().render(out, 1, 48000.);
        render(&mut [0.; 1]);
        pad.down(&audio, 3, Source::Panel, time(100)).unwrap();
        pad.tick(&audio, 3, time(370)).unwrap();
        let mut out = [0.; 3];
        render(&mut out);
        assert_eq!(out, [-0.5, 0.5, -0.5]);
        pad.up(&audio, 3, Source::Panel, time(400)).unwrap();
        render(&mut out);
        assert_eq!(out, [0.; 3]);
        assert!(pad
            .down(&audio, 3, Source::Screen, time(500))
            .unwrap()
            .is_none());
        render(&mut out);
        assert_eq!(out, [0.5, -0.5, 0.]);
        pad.tick(&audio, 3, time(800)).unwrap();
        render(&mut out);
        assert_eq!(out, [0.5, -0.5, 0.5]);
        pad.up(&audio, 3, Source::Screen, time(900)).unwrap();
        assert!(audio.playing().is_empty());
    }

    #[test]
    fn loop_preserves_cursor_and_stops_both_outputs() {
        let audio = Audio {
            buses: vec![Shared::default(), Shared::default()],
            ..Audio::default()
        };
        let clip = Arc::new(Clip {
            frames: vec![[1.; 2], [-1.; 2]],
            rate: 48000,
        });
        audio.play(0, clip.clone(), false).unwrap();
        for bus in &audio.buses {
            bus.lock().unwrap().render(&mut [0f32; 1], 1, 48000.);
        }
        audio.play(0, clip, true).unwrap();
        for bus in &audio.buses {
            let mut out = [0f32; 6];
            bus.lock().unwrap().render(&mut out, 1, 48000.);
            assert_eq!(out, [-0.5, 0.5, -0.5, 0.5, -0.5, 0.5]);
        }
        audio.stop(0);
        assert!(audio.playing().is_empty());
    }
    #[test]
    fn shorter_pad_only_attenuates_frames_it_plays() {
        let mut bus = Bus::default();
        for (i, len) in [1, 3].into_iter().enumerate() {
            bus.tracks[i] = Some(Track {
                clip: Arc::new(Clip {
                    frames: vec![[1.; 2]; len],
                    rate: 48000,
                }),
                cursor: 0.,
                looping: false,
            });
        }
        let mut out = [0f32; 4];
        bus.render(&mut out, 1, 48000.);
        assert_eq!(out, [0.5, 0.5, 0.5, 0.]);
    }
}
