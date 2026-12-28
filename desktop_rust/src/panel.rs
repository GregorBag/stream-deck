use crate::{lighting::Scene, Event};
use serialport::{SerialPort, SerialPortType};
use std::{
    io::{self, Write},
    sync::mpsc::{self, Receiver, Sender},
    thread,
    time::{Duration, Instant},
};
const HELLO: &str = "HELLO DJ_POLTORASHKA 1";
pub enum Command {
    Select(String),
    Refresh,
    Leds(Scene),
    Cal(String),
    Stop(Sender<()>),
}
fn decode(line: &str) -> Option<([f32; 4], u16)> {
    let mut parts = line.split(' ');
    if parts.next()? != "STATE" {
        return None;
    }
    let mut positions = [0.; 4];
    for p in &mut positions {
        let part = parts.next()?;
        if !part.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        let n = part.parse::<u16>().ok()?;
        if n > 1023 {
            return None;
        }
        *p = (n as f32 * 100. / 1023.).round() / 100.
    }
    let hex = parts.next()?;
    if hex.len() != 4 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) || parts.next().is_some() {
        return None;
    }
    Some((positions, u16::from_str_radix(hex, 16).ok()?))
}
fn edges(last: &mut Option<u16>, current: u16) -> (u16, u16) {
    let old = last.replace(current).unwrap_or(current);
    (current & !old, old & !current)
}

// The optional CR counts towards the 192-byte limit. Once over the limit,
// ignore the entire line, including any valid-looking suffix.
#[derive(Default)]
struct Lines {
    bytes: Vec<u8>,
    overflow: bool,
}
impl Lines {
    fn push(&mut self, byte: u8) -> Option<String> {
        if byte != b'\n' {
            if self.bytes.len() < 192 {
                self.bytes.push(byte);
            } else {
                self.overflow = true;
            }
            return None;
        }
        let line = std::mem::take(&mut self.bytes);
        if std::mem::take(&mut self.overflow) {
            return None;
        }
        let mut line = String::from_utf8(line).ok()?;
        if line.ends_with('\r') {
            line.pop();
        }
        Some(line)
    }
}

#[derive(Default)]
struct Heartbeat {
    sent: u16,
    outstanding: u16,
}
impl Heartbeat {
    fn next(&mut self) -> u16 {
        self.sent = self.sent.wrapping_add(1);
        self.outstanding += 1;
        self.sent
    }

    fn accept(&mut self, value: &str) -> bool {
        let Ok(seq) = value.parse::<u16>() else {
            return false;
        };
        // Only a few pings can be in flight before timeout, even at wraparound.
        let newer = self.sent.wrapping_sub(seq);
        if newer >= self.outstanding || !value.bytes().all(|b| b.is_ascii_digit()) {
            return false;
        }
        self.outstanding = newer;
        true
    }
}

struct Link {
    io: Box<dyn SerialPort>,
    opened: Instant,
    hello: bool,
    ready: bool,
    last: Instant,
    next_ping: Instant,
    heartbeat: Heartbeat,
    buttons: Option<u16>,
    lines: Lines,
    sent: String,
    last_scene: Option<Scene>,
    next_led: Instant,
}
impl Link {
    fn open(port: &str) -> serialport::Result<Self> {
        let io = serialport::new(port, 115200)
            .timeout(Duration::from_millis(30))
            .open()?;
        let now = Instant::now();
        Ok(Self {
            io,
            opened: now,
            hello: false,
            ready: false,
            last: now,
            next_ping: now,
            heartbeat: Heartbeat::default(),
            buttons: None,
            lines: Lines::default(),
            sent: String::new(),
            last_scene: None,
            next_led: now,
        })
    }
    fn send(&mut self, line: &str) -> io::Result<()> {
        self.io.write_all(format!("{line}\n").as_bytes())
    }
    fn tick(&mut self, tx: &Sender<Event>, scene: Option<&Scene>) -> io::Result<()> {
        if !self.hello {
            if self.opened.elapsed() < Duration::from_secs(2) {
                return Ok(());
            }
            self.io.clear(serialport::ClearBuffer::Input)?;
            self.send(HELLO)?;
            self.hello = true;
            self.last = Instant::now()
        }
        if self.last.elapsed() > Duration::from_secs(2) {
            return Err(io::ErrorKind::TimedOut.into());
        }
        let mut bytes = [0; 512];
        let n = (self.io.bytes_to_read()? as usize).min(bytes.len());
        if n > 0 {
            let read = self.io.read(&mut bytes[..n])?;
            for &b in &bytes[..read] {
                let Some(line) = self.lines.push(b) else {
                    continue;
                };
                if line == HELLO {
                    self.buttons = None;
                    self.sent.clear();
                    self.last_scene = None;
                    self.heartbeat.outstanding = 0;
                    if self.ready {
                        self.send(HELLO)?;
                        self.ready = false;
                        let _ = tx.send(Event::Connected(false, "Панель перезапускается".into()));
                    } else {
                        self.ready = true;
                        let _ = tx.send(Event::Connected(true, "Панель подключена".into()));
                    }
                    self.last = Instant::now();
                    self.next_ping = self.last
                } else if self.ready {
                    if let Some((pos, bits)) = decode(&line) {
                        let (pressed, released) = edges(&mut self.buttons, bits);
                        let _ = tx.send(Event::Sample {
                            pos,
                            pressed,
                            released,
                            at: Instant::now(),
                        });
                    } else if let Some(seq) = line.strip_prefix("PONG ") {
                        if self.heartbeat.accept(seq) {
                            self.last = Instant::now()
                        }
                    } else if let Some(status) = line.strip_prefix("CAL ") {
                        let _ = tx.send(Event::Cal(status.into()));
                    }
                }
            }
        }
        if self.ready && Instant::now() >= self.next_ping {
            let seq = self.heartbeat.next();
            self.send(&format!("PING {seq}"))?;
            self.next_ping = Instant::now() + Duration::from_millis(500)
        }
        let now = Instant::now();
        if self.ready && now >= self.next_led {
            if let Some(scene) =
                scene.filter(|s| s.animated() || self.last_scene.as_ref() != Some(*s))
            {
                // A full frame takes ~13 ms at 115200 baud. Limit traffic to
                // 25 fps and skip missed frames instead of queuing them.
                let frame = scene.frame(now.duration_since(self.opened));
                if frame != self.sent {
                    self.send(&frame)?;
                    self.sent = frame;
                }
                self.last_scene = Some(*scene);
                self.next_led = now + Duration::from_millis(40);
            }
        }
        Ok(())
    }
}
impl Drop for Link {
    fn drop(&mut self) {
        if self.ready {
            let _ = self.send("BYE");
            let _ = self.io.flush();
        }
    }
}

fn worker(rx: Receiver<Command>, tx: Sender<Event>, mut port: String) {
    let mut link: Option<Link> = None;
    let mut scene = None;
    let mut scan = Instant::now();
    let mut known = Vec::new();
    let mut status = String::new();
    let mut rejected = None;
    loop {
        match rx.recv_timeout(Duration::from_millis(if link.is_some() { 6 } else { 200 })) {
            Ok(Command::Stop(done)) => {
                drop(link.take());
                let _ = done.send(());
                break;
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Ok(Command::Select(name)) => {
                link = None;
                port = name;
                rejected = None;
                scan = Instant::now();
                status.clear()
            }
            Ok(Command::Refresh) => {
                scan = Instant::now();
                rejected = None;
            }
            Ok(Command::Leds(v)) => scene = Some(v),
            Ok(Command::Cal(step)) => {
                if let Some(l) = link.as_mut().filter(|l| l.ready) {
                    let _ = l.send(&format!("CAL {step}"));
                }
            }
            _ => (),
        }
        if Instant::now() >= scan {
            scan = Instant::now() + Duration::from_secs(2);
            let ports = serialport::available_ports().unwrap_or_default();
            let names: Vec<_> = ports.iter().map(|p| p.port_name.clone()).collect();
            if names != known {
                rejected = None;
                known = names;
                let _ = tx.send(Event::Ports(known.clone()));
            }
            if link.is_none() {
                let candidates: Vec<_> = ports.iter().filter(|p| {
                    matches!(&p.port_type, SerialPortType::UsbPort(u) if (u.vid,u.pid) == (0x1a86,0x7523))
                }).collect();
                let picked = if port == "auto" && candidates.len() == 1 {
                    Some(&candidates[0].port_name)
                } else {
                    known.iter().find(|p| **p == port)
                };
                // Do not repeatedly reset an unrelated CH340 after a failed handshake.
                if port == "auto" && rejected.is_some() && rejected.as_ref() == picked {
                    continue;
                }
                let text = if let Some(name) = picked {
                    match Link::open(name) {
                        Ok(l) => {
                            link = Some(l);
                            format!("Подключение к {name}…")
                        }
                        Err(e) => format!("{name}: {e}"),
                    }
                } else if port == "auto" && candidates.len() > 1 {
                    "Выберите порт панели".into()
                } else {
                    "Панель не подключена".into()
                };
                if text != status {
                    status = text;
                    let _ = tx.send(Event::Connected(false, status.clone()));
                }
            }
        }
        if let Some(l) = link.as_mut() {
            if l.tick(&tx, scene.as_ref()).is_err() {
                if port == "auto" && !l.ready && l.hello {
                    rejected = l.io.name();
                    link = None;
                    let _ = tx.send(Event::Connected(
                        false,
                        "Панель не ответила. Проверьте порт и нажмите «Обновить».".into(),
                    ));
                    continue;
                }
                link = None;
                scan = Instant::now() + Duration::from_secs(2);
                status.clear();
                let _ = tx.send(Event::Connected(false, "Восстановление связи…".into()));
            }
        }
    }
}
pub fn start(tx: Sender<Event>, port: String) -> Sender<Command> {
    let (out, rx) = mpsc::channel();
    thread::spawn(move || worker(rx, tx, port));
    out
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn heartbeat_wraps_and_rejects_stale_replies() {
        let mut ping = Heartbeat {
            sent: 65534,
            outstanding: 0,
        };
        assert_eq!(ping.next(), 65535);
        assert_eq!(ping.next(), 0);
        for bad in ["65534", "65536", "1", "+0", ""] {
            assert!(!ping.accept(bad));
        }
        assert!(ping.accept("65535"));
        assert!(!ping.accept("65535"));
        assert!(ping.accept("0"));
        assert_eq!(ping.next(), 1);
        assert_eq!(ping.next(), 2);
        assert!(ping.accept("2"));
        assert!(!ping.accept("1"));
    }
    #[test]
    fn oversized_line_cannot_swallow_the_next_frame() {
        let mut lines = Lines::default();
        let input = format!(
            "{}\r\n{}\r\n{}\nPONG 1\r\n",
            "a".repeat(191),
            "b".repeat(192),
            "x".repeat(4096)
        );
        let frames: Vec<_> = input.bytes().filter_map(|b| lines.push(b)).collect();
        assert_eq!(frames, ["a".repeat(191), "PONG 1".into()]);
    }
    #[test]
    fn frames() {
        assert_eq!(
            decode("STATE 0 1023 512 1 8001"),
            Some(([0., 1., 0.5, 0.], 0x8001))
        );
        for s in [
            "STATE 0 0 0 1024 0000",
            "STATE 0 0 0 0 01",
            "STATE 0 0 0 0 0000 extra",
        ] {
            assert!(decode(s).is_none())
        }
    }
    #[test]
    fn button_edges() {
        let mut last = None;
        assert_eq!(edges(&mut last, 0x8001), (0, 0));
        assert_eq!(edges(&mut last, 0x8000), (0, 1));
        assert_eq!(edges(&mut last, 0x8003), (3, 0));
        assert_eq!(edges(&mut last, 0x8003), (0, 0));
        assert_eq!(edges(&mut last, 4), (4, 0x8003));
    }
}
