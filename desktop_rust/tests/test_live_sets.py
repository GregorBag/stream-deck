"""Check the packaged FL projects without opening a user's FL session."""
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
import statistics
import struct
import unittest
import wave

APP = Path(__file__).parents[1]
ROOT = APP / "fl" / "banks"
STEMS = APP.parent / "Stronger [Stems]"
HAS_STRONGER_AUDIO = any((ROOT / "Stronger").glob("*.wav"))


def events(data):
    """Read the fixed-size and length-prefixed events in the FLdt chunk."""
    pos = 22
    while pos < len(data):
        tag = data[pos]
        pos += 1
        size = 1 << (tag // 64)
        if tag >= 192:
            size = shift = 0
            while True:
                byte = data[pos]
                pos += 1
                size |= (byte & 127) << shift
                if byte < 128:
                    break
                shift += 7
        yield tag, data[pos:pos + size]
        pos += size


class LiveSetTest(unittest.TestCase):
    @unittest.skipUnless(HAS_STRONGER_AUDIO and STEMS.is_dir(), "local Stronger stems not present")
    def test_stronger_samples_match_only_their_source_tracks(self):
        groups = {
            "All Drums": ["Drum 1", "Drum 2", "Drum 3"],
            "Instruments": ["Synth 1", "Synth 2", "Synth 3", "Synth 4",
                            "Synth 5 - Other", "Outro Synth", "Outro Guitar"],
            "Daft Punk": ["Daft Punk Sample"],
            "Acapella": ["Acapella"],
        }
        # Compare stereo PCM away from fades, including the five manual loops.
        bonus = {(1, 1): 14, (2, 1): 118, (2, 2): 50, (4, 1): 10, (4, 8): 2}

        def frame(bar):
            return round(bar * 44100 * 240 / 104)

        for row, (bank, files) in enumerate(groups.items(), 1):
            with ExitStack() as stack:
                sources = [stack.enter_context(wave.open(str(STEMS / (name + ".wav")), "rb"))
                           for name in files]
                for col, bar in enumerate([0, 2, 10, 30, 38, 58, 82, 110], 1):
                    start = 50300 + frame(bonus.get((row, col), bar))
                    path = ROOT / "Stronger" / f"Stronger-{bank}-{col}.wav"
                    with wave.open(str(path), "rb") as wav:
                        # The outro's optional hook repeats every two bars.
                        edges = ([frame(b) for b in range(0, 27, 2)] if (row, col) == (4, 8)
                                 else [0, wav.getnframes()])
                        for left, right in zip(edges, edges[1:]):
                            for offset in range(left + 512, right - 88, 8191):
                                wav.setpos(offset)
                                pcm = wav.readframes(1)
                                actual = [int.from_bytes(pcm[i:i+3], "little", signed=True)
                                          for i in (0, 3)]
                                frames = []
                                pos = start + offset - left
                                for src in sources:
                                    if pos < src.getnframes():
                                        src.setpos(pos)
                                        frames.append(struct.unpack("<hh", src.readframes(1)))
                                # 16-to-24-bit conversion with a common gain of 94/256.
                                expected = [94 * sum(f[c] for f in frames) for c in (0, 1)]
                                self.assertEqual(actual, expected, (path.name, offset))

    @unittest.skipUnless(HAS_STRONGER_AUDIO, "local Stronger WAV files not present")
    def test_stronger_has_four_audible_parts_per_column(self):
        # Compare sparse 24-bit left-channel samples. Distinct filenames or
        # hashes alone would also pass for gain-adjusted copies of a mix.
        for column in range(1, 9):
            parts = []
            for path in sorted((ROOT / "Stronger").glob(f"Stronger-*-{column}.wav")):
                with self.subTest(sample=path.name), wave.open(str(path), "rb") as wav:
                    data = wav.readframes(wav.getnframes())
                    samples = [int.from_bytes(data[i:i + 3], "little", signed=True)
                               for i in range(0, len(data), 6 * 251)]
                    self.assertGreater(statistics.pstdev(samples), 0.005 * 2**23)
                    for other in parts:
                        self.assertLess(abs(statistics.correlation(samples, other)), 0.9)
                    parts.append(samples)
            self.assertEqual(len(parts), 4)

    def test_projects_match_banks_and_samples(self):
        digests = set()
        for folder, title, tempo in [
            ("Live", "DJ Poltorashka", 130000),
            ("Phonoteka", "DJ Poltorashka - Phonoteka", 150000),
            ("Stronger", "DJ Poltorashka - Stronger Stems", 104000),
        ]:
            with self.subTest(folder=folder):
                base = ROOT / folder
                data = (base / (title + ".flp")).read_bytes()
                self.assertEqual(data[14:18], b"FLdt")
                self.assertEqual(int.from_bytes(data[18:22], "little"), len(data) - 22)
                fields = {}
                for tag, payload in events(data):
                    fields.setdefault(tag, []).append(payload)

                def strings(tag):
                    return [x.decode("utf-16le").rstrip("\0") for x in fields[tag]]

                self.assertEqual(fields[156], [struct.pack("<I", tempo)])
                self.assertEqual(strings(194), [title])
                banks = json.loads((base / "banks.json").read_text(encoding="utf-8"))
                self.assertEqual([len(bank) for bank in banks], [8] * 4)
                self.assertEqual(strings(203), sum(banks, []))
                self.assertEqual(fields[22], [bytes([i // 8 + 1]) for i in range(32)])
                clips, = fields[233]
                self.assertEqual(len(clips), 32 * 60)
                stronger = folder == "Stronger"
                bars = [2, 8, 20, 8, 20, 24, 28, 26] if stronger else [2] * 8
                markers = [384 * sum(bars[:i]) for i in range(8)] + [0x5000000 + 384 * sum(bars)]
                self.assertEqual(fields[148], [struct.pack("<I", pos) for pos in markers])
                for track in fields[238][:4]:
                    self.assertEqual(struct.unpack_from("<6I", track, 22), (0, 0, 5, 0, 0, 0))
                tracks = ["All Drums", "Instruments", "Daft Punk", "Acapella"]
                if stronger:
                    self.assertEqual(strings(239), tracks)
                    self.assertEqual(strings(204), tracks)
                    self.assertIn("Припев", banks[3][1])
                    self.assertIn("Припев", banks[3][3])
                self.assertEqual(len(strings(196)), 32)
                for i, name in enumerate(strings(196)):
                    self.assertEqual(name, Path(name).name)
                    row, col = divmod(i, 8)
                    pos = (col * 4 + row) * 60
                    self.assertEqual(struct.unpack_from("<IHHIH", clips, pos),
                                     (markers[col], 20480, i, 384 * bars[col], 499 - row))
                    if stronger:
                        self.assertEqual(name, f"Stronger-{tracks[row]}-{col + 1}.wav")
                        if not HAS_STRONGER_AUDIO:
                            continue
                    with wave.open(str(base / name), "rb") as wav:
                        self.assertEqual(wav.getframerate(), 44100)
                        self.assertEqual(wav.getsampwidth(), 3 if stronger else 2)
                        self.assertEqual(wav.getnframes(), round(44100 * 240000 * bars[col] / tempo))
                        audio = wav.readframes(wav.getnframes())
                        self.assertEqual(len(audio), wav.getnframes() * wav.getsampwidth() * wav.getnchannels())
                        self.assertTrue(any(audio))
                        if stronger:
                            self.assertEqual(wav.getnchannels(), 2)
                            self.assertEqual(audio[:6] + audio[-6:], bytes(12))
                        digests.add(hashlib.sha256(audio).digest())
        self.assertEqual(len(digests), 96 if HAS_STRONGER_AUDIO else 64)
