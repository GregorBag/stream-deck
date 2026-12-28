"""Protocol tests with FL modules replaced by in-memory doubles."""
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class ControllerTest(unittest.TestCase):
    def setUp(self):
        modules = {name: Mock() for name in "device general midi mixer playlist transport".split()}
        self.__dict__.update(modules)
        self.midi.LB_Status_Default = 0
        self.midi.TLC_Fill = 2
        self.midi.TLC_TrackSnap = 0
        self.playlist.getPerformanceModeState.return_value = True
        self.playlist.getLiveBlockStatus.return_value = 1
        self.device.isAssigned.return_value = True
        self.general.getRecPPQ.return_value = 96
        self.mixer.getSongTickPos.return_value = 192
        self.mixer.getCurrentTempo.return_value = 130
        self.mixer.getTrackVolume.return_value = 0.8
        self.transport.isPlaying.return_value = True
        script = Path(__file__).parents[1] / 'fl/device_DJPoltorashka.py'
        with patch.dict(sys.modules, modules):
            self.controller = runpy.run_path(str(script))
        self.controller['OnInit']()
        self.command(119, 83)

    def command(self, cc, value=127):
        event = SimpleNamespace(midiId=176, midiChan=14, data1=cc, data2=value, handled=False)
        self.controller["OnMidiMsg"](event)
        self.assertTrue(event.handled)

    def feedback(self):
        self.controller["OnIdle"]()
        return {cc: value for (status, channel, cc, value), _ in self.device.midiOutMsg.call_args_list
                if status == 176 and channel == 15}

    def test_project_change_reports_the_loaded_set(self):
        for title, expected in [("DJ Poltorashka", 1), ("DJ Poltorashka - Phonoteka", 2),
                                ("DJ Poltorashka - Stronger Stems", 3),
                                ("DJ Poltorashka - Stronger Live", 0),
                                ("DJ Poltorashka - Stronger", 0),
                                ("Unrelated project", 0)]:
            self.general.getProjectTitle.return_value = title
            self.controller["OnProjectLoad"](100)
            self.device.midiOutMsg.reset_mock()
            data = self.feedback()
            self.assertEqual(data[53], 6)
            self.assertEqual(data[52], expected)
            self.assertEqual([data[i] for i in range(32)], [1] * 32)

    def test_return_to_performance_resends_project_and_pads(self):
        self.playlist.getPerformanceModeState.return_value = False
        self.feedback()
        self.device.midiOutMsg.reset_mock()
        self.playlist.getPerformanceModeState.return_value = True
        self.general.getProjectTitle.return_value = "DJ Poltorashka - Phonoteka"
        data = self.feedback()
        self.assertEqual((data[52], data[53], data[31]), (2, 6, 1))

    def load_stronger(self):
        self.general.getProjectTitle.return_value = "DJ Poltorashka - Stronger Stems"
        self.controller["OnProjectLoad"](100)
        self.playlist.getLiveBlockStatus.reset_mock()
        self.feedback()

    def test_stronger_banks_are_independent(self):
        self.load_stronger()
        self.assertEqual([call.args for call in self.playlist.getLiveBlockStatus.call_args_list],
                         [(i // 8 + 1, i % 8, 0) for i in range(32)])
        for i in range(32):
            self.command(16 + i)
            self.playlist.triggerLiveClip.assert_called_with(i // 8 + 1, i % 8, 2)
        for i in range(4):
            self.command(48 + i)
            self.command(52 + i)
            self.mixer.muteTrack.assert_called_with(i + 1)
            self.mixer.setTrackVolume.assert_called_with(i + 1, 0.8)
        self.playlist.getLiveBlockStatus.return_value = 5
        self.command(47)
        self.playlist.triggerLiveClip.assert_called_with(4, -1, 2)
        self.command(16)
        self.assertEqual(self.feedback()[31], 13)
        self.mixer.getSongTickPos.return_value = 384 * 130
        self.assertEqual(self.feedback()[54], 2)

    def test_sections_launch_only_in_stronger(self):
        self.command(59, 2)
        self.playlist.triggerLiveClip.assert_not_called()
        self.load_stronger()
        for value in (0, 9):
            self.command(59, value)
        self.playlist.triggerLiveClip.assert_not_called()
        for col in range(8):
            self.playlist.triggerLiveClip.reset_mock()
            self.command(59, col + 1)
            play = {0: [3], 1: [1, 3, 4], 7: [1, 2, 3]}.get(col, [1, 2, 3, 4])
            self.assertEqual([c.args for c in self.playlist.triggerLiveClip.call_args_list],
                             [(t, col if t in play else -1, 2) for t in range(1, 5)])
        self.transport.start.assert_not_called()

    def test_section_starts_after_all_parts_are_selected(self):
        self.load_stronger()
        self.transport.isPlaying.return_value = False
        self.transport.start.side_effect = lambda: self.assertEqual(
            self.playlist.triggerLiveClip.call_count, 4)
        self.playlist.getLiveBlockStatus.side_effect = lambda t, c, f: int(t != 4)
        self.command(59, 2)
        self.playlist.triggerLiveClip.assert_not_called()
        self.playlist.getLiveBlockStatus.side_effect = None
        self.command(59, 2)
        self.transport.start.assert_called_once()

    def test_all_pads(self):
        for index in range(32):
            self.command(16 + index)
            self.playlist.triggerLiveClip.assert_called_with(index // 8 + 1, index % 8, 2)
        self.assertEqual(self.feedback()[51], 64)
        self.assertEqual(self.feedback()[49]*128 + self.feedback()[50], 1300)

    def test_tempo_in_thousandths(self):
        self.mixer.getCurrentTempo.assert_called_with(0)
        for raw, expected in [(130000, 1300), (127500, 1275), (127.5, 1275)]:
            self.mixer.getCurrentTempo.return_value = raw
            data = self.feedback()
            self.assertEqual(data[49] * 128 + data[50], expected)
            self.assertTrue(0 <= data[49] <= 127)

    def test_stop_and_replacement(self):
        self.playlist.getLiveBlockStatus.return_value = 5
        self.command(47)
        self.playlist.triggerLiveClip.assert_called_with(4, -1, 2)
        self.assertEqual(self.feedback()[31], 13)
        self.playlist.getLiveBlockStatus.return_value = 1
        self.command(46)
        self.playlist.triggerLiveClip.assert_called_with(4, 6, 2)
        self.assertEqual(self.feedback()[31], 1)

    def test_playing_loop_has_priority_over_self_schedule(self):
        self.playlist.getLiveBlockStatus.return_value = 7
        self.assertEqual(self.feedback()[2], 5)
        self.command(18)
        self.assertEqual(self.feedback()[2], 13)

    def test_switch_during_playback_never_restarts_transport(self):
        self.playlist.getLiveBlockStatus.return_value = 3
        self.command(16)
        self.playlist.triggerLiveClip.assert_called_once_with(1, 0, 2)
        self.transport.start.assert_not_called()
        self.transport.stop.assert_not_called()

    def test_first_pad_selects_clip_then_starts(self):
        self.transport.isPlaying.return_value = False
        self.command(16)
        self.playlist.triggerLiveClip.assert_called_once_with(1, 0, 2)
        self.transport.start.assert_called_once()

    def test_mixer_and_disconnect(self):
        self.command(51)
        self.mixer.muteTrack.assert_called_once_with(4)
        self.command(52, 0)
        self.mixer.setTrackVolume.assert_called_once_with(1, 0)
        self.command(119, 0)
        self.command(16)
        self.playlist.triggerLiveClip.assert_not_called()

    def test_no_project_and_empty_pad(self):
        self.playlist.getLiveBlockStatus.return_value = 0
        self.command(16)
        self.playlist.triggerLiveClip.assert_not_called()
        self.playlist.getPerformanceModeState.return_value = False
        self.command(52)
        self.mixer.setTrackVolume.assert_not_called()


if __name__ == "__main__":
    unittest.main()
