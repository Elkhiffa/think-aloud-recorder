"""Things that go wrong during a recording without ending it are named on the recording screen.

Trigger paths: the controller thread opens a pad when capture starts or a pad is plugged in; the
writer thread saves the operation record every second; the monitor loop reads both every 5 s and
puts their names into the status the recording screen turns into banners.
"""
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import input_capture
from input_capture_devices import SDLControllers
from input_capture_windows import ForegroundLedger, TargetWindow, WindowsInputSource
from tests import test_desktop_service as base
from tests.test_input_capture import Clock, Source


class FakePads:
    """The few SDL calls opening a pad goes through. `present` maps a slot to its instance id."""
    def __init__(self):
        self.present, self.refused, self.queue = [], set(), []

    def SDL_NumJoysticks(self): return len(self.present)
    def SDL_IsGameController(self, index): return 1
    def SDL_JoystickGetDeviceInstanceID(self, index): return self.present[index]
    def SDL_GameControllerOpen(self, index): return None if self.present[index] in self.refused else self.present[index] + 1000
    def SDL_GameControllerGetJoystick(self, pointer): return pointer
    def SDL_JoystickInstanceID(self, joystick): return joystick - 1000
    def SDL_GameControllerGetType(self, pointer): return 1
    def SDL_GameControllerClose(self, pointer): pass
    def SDL_GetTicks(self): return 0

    def SDL_PollEvent(self, reference):
        if not self.queue:
            return 0
        kind, which = self.queue.pop(0)
        reference._obj.controller.type, reference._obj.controller.which = kind, which
        return 1


class RecordingNoticeTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock, self.source = Clock(), Source()
        self.capture = input_capture.InputRecorder(self.temp.name, lambda: self.source, clock=self.clock, flush_interval=60)
        self.capture.start(origin=100)
        self.addCleanup(self.capture.stop)

    def pads(self):
        """Pads as the capture thread runs them: SDL → the Windows source → the recorder."""
        native = WindowsInputSource(TargetWindow(1, 2, 3, 'test'), 'unused', self.clock)
        native._observer = SimpleNamespace(ledger=ForegroundLedger(), error=None)
        native.callback = self.capture.feed
        pads = object.__new__(SDLControllers)
        pads.emit, pads.clock, pads.controllers, pads.unopened, pads.dll = native._emit, self.clock, {}, set(), FakePads()

        def step(*events):
            pads.dll.queue += events
            pads.pump()
            native._flush_pending()
            return self.capture.health()['notices']
        return pads, step

    def test_a_pad_that_will_not_open_is_named_until_it_is_taken_out_or_opens(self):
        pads, step = self.pads()
        pads.dll.present, pads.dll.refused = [7], {7}
        self.assertEqual(step((0x653, 0)), ['pad_unopened'])
        pads.dll.present = [7, 8]
        self.assertEqual(step((0x653, 1)), ['pad_unopened'], 'another pad opening says nothing about the first')
        self.assertEqual([item['device'] for item in pads.controllers.values()], ['xbox'])
        pads.dll.present = [8]
        self.assertEqual(step((0x606, 7)), [], 'taken out')
        pads.dll.present, pads.dll.refused = [8, 9], {9}
        self.assertEqual(step((0x653, 1)), ['pad_unopened'])
        pads.dll.present, pads.dll.refused = [8, 10], set()
        self.assertEqual(step((0x606, 9), (0x653, 1)), [], 'plugged in again and opened')
        self.assertEqual(len(pads.controllers), 2)

    def test_a_record_that_stays_unwritable_is_named_after_ten_seconds_and_cleared_once_written(self):
        seen = []

        def flush():
            seen.append(self.capture.health()['notices'])
            self.clock.value += 6
            if len(seen) < 4:
                raise OSError('synthetic: the disk is gone')
        with patch.object(self.capture, '_flush', side_effect=flush), \
             patch.object(self.capture._writer_stop, 'wait', side_effect=[False] * 4 + [True]):
            self.capture._write_loop()
        self.assertEqual(seen, [[], [], [], ['unwritten']], 'a hold of a few seconds is not worth a banner')
        self.assertEqual(self.capture.health()['notices'], [])
        self.assertEqual(self.capture.health()['state'], 'recording')


class RecordingStatusTests(unittest.TestCase):
    setUp = base.DesktopServiceTests.setUp
    shutdown = base.DesktopServiceTests.shutdown
    wait = base.DesktopServiceTests.wait

    def test_notices_reach_the_status_the_recording_screen_reads(self):
        session = SimpleNamespace(meta={'settings': {'record_inputs': True}, 'input_state': 'recording'},
                                  input_notices=['pad_unopened', 'unwritten'])
        self.service._report_recording_state(session, '录制中', ['画面正在丢帧'])
        self.assertEqual(self.service._activity['status'], '录制中 · 画面正在丢帧 · 有手柄没接进操作记录 · 操作记录暂时存不进硬盘')
        session.input_notices = []
        self.service._report_recording_state(session, '录制中')
        self.assertEqual(self.service._activity['status'], '录制中')

    def test_the_game_window_of_a_finished_session_is_listed_and_changed_but_not_while_it_records(self):
        import recorder
        folder = self.root / 'library' / '场次' / 'synthetic'
        folder.mkdir(parents=True)
        recorder.write(folder / 'session.json', dict(id='synthetic', game='Synthetic', created='synthetic', media=dict(duration=10)))
        recorder.write(folder / 'front-windows.json', dict(version=1, timebase='video_seconds', chosen=dict(window='Game:GameClass:Game.exe'),
            windows=[dict(start=0, hwnd=1, pid=2, exe='Game.exe', window_class='GameClass', title='Game'),
                     dict(start=4, hwnd=3, pid=4, exe='Notes.exe', window_class='Notes', title='Notes')]))
        session = recorder.Session(folder)
        with patch.object(self.service, '_session', return_value=session):
            listed = self.service.front_windows('synthetic')
            self.assertEqual([(row['exe'], row['seconds'], row['game']) for row in listed['data']['windows']],
                             [('Notes.exe', 6, False), ('Game.exe', 4, True)])
            changed = self.service.set_game_windows('synthetic', [['Notes.exe', 'Notes']])
            self.assertEqual([row['game'] for row in changed['data']['windows']], [True, False])
            self.assertEqual(recorder.read(folder / 'session.json')['game_windows'], [['Notes.exe', 'Notes']])
            self.service._active = session
            try:
                self.assertFalse(self.service.set_game_windows('synthetic', [])['ok'])
            finally:
                self.service._active = None


if __name__ == '__main__':
    unittest.main()
