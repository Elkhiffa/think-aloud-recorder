"""Deterministic collector tests: no real keyboard/mouse/controller capture."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unittest.mock import patch

from input_capture import InputCaptureError, InputRecorder, capture_readiness, prepare_capture
from input_capture_devices import axis_event, Event, ControllerEvent, SDLControllers, XBOX_BUTTONS, PS_BUTTONS
from input_capture_windows import parse_obs_window, key_code
import ctypes


class Clock:
    def __init__(self): self.value = 100.
    def __call__(self): return self.value


class Source:
    def __init__(self): self.stopped = 0
    def start(self, callback): self.callback = callback
    def stop(self): self.stopped += 1


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.source = Source()
        self.capture = InputRecorder(self.temp.name, lambda: self.source, clock=self.clock, flush_interval=60)
        self.capture.start(origin=100)
        self.addCleanup(self.capture.stop)
        self.send('focus', 0, foreground=True)

    def send(self, event_type, time, **data):
        self.clock.value = 100 + time
        self.source.callback(dict(type=event_type, timestamp=100 + time, **data))

    def button(self, code, time, down=True, device='keyboard', **data):
        self.send('button', time, device=device, code=code, down=down, foreground=True, **data)

    def test_short_tap_exact_interval_and_auto_repeat(self):
        self.button('Q', .100)
        self.button('Q', .101)  # auto-repeat does not create another key
        self.button('Q', .102, False)
        result = self.capture.stop()
        self.assertEqual(len(result['intervals']), 1)
        self.assertAlmostEqual(result['intervals'][0]['end'] - result['intervals'][0]['start'], .002)

    def test_snapshot_does_not_erase_queued_short_tap_timing(self):
        self.clock.value = 101
        self.capture.snapshot()
        self.button('Q', .8)
        self.button('Q', .802, False)
        result = self.capture.stop()
        self.assertAlmostEqual(result['intervals'][0]['end'] - result['intervals'][0]['start'], .002)
        self.assertGreaterEqual(result['duration'], 1)

    def test_long_hold_closed_once_stop_is_idempotent(self):
        self.button('W', 1)
        self.clock.value = 140
        result = self.capture.stop()
        self.assertEqual(result['intervals'][0]['end'], 40)
        self.assertEqual(self.capture.stop(), result)
        self.button('Q', 45)
        self.assertEqual(len(self.capture.snapshot()['intervals']), 1)

    def test_device_disconnect_does_not_close_keyboard(self):
        self.button('W', 1)
        self.button('A', 2, device='xbox')
        self.send('disconnect', 3, device='xbox')
        self.send('connect', 5, device='xbox')
        self.button('W', 6, False)
        result = self.capture.stop()
        self.assertEqual([(i['code'], i['end']) for i in result['intervals']], [('W', 6), ('A', 3)])
        self.assertEqual(result['gaps'][0]['type'], 'disconnect')
        self.assertEqual(result['gaps'][0]['end'], 5)

    def test_elevated_game_in_front_marks_keyboard_and_mouse_gaps(self):
        # 路径 1：燕云以管理员身份运行、本软件没有：游戏在前台时键鼠收不到，缺口如实写入，手柄照常。
        self.button('W', 1)
        self.send('blocked', 2, blocked=True)
        self.button('A', 3, device='xbox')
        self.send('blocked', 7, blocked=False)
        self.button('A', 8, False, device='xbox')
        result = self.capture.stop()
        self.assertEqual([(i['code'], i['end']) for i in result['intervals']], [('W', 2), ('A', 8)])
        gaps = sorted((g['device'], g['start'], g['end']) for g in result['gaps'] if g['type'] == 'capture' and g.get('device'))
        self.assertEqual(gaps, [('keyboard', 2, 7), ('mouse', 2, 7)])
        self.assertTrue(all('管理员' in g['reason'] for g in result['gaps'] if g.get('device') in ('keyboard', 'mouse')))

    def test_motion_idle_ends_at_last_sample_not_timeout(self):
        for t in (1, 1.03):
            self.send('motion', t, device='mouse', code='MouseMove', kind='motion', x=1, y=0, value=1, foreground=True)
        self.send('tick', 1.2)
        i = self.capture.stop()['intervals'][0]
        self.assertEqual((i['start'], i['end'], i['direction']), (1, 1.03, '→'))

    def test_axis_deadzone_and_trigger_depth(self):
        self.send('axis', 1, device='xbox', code='LeftStick', kind='axis', x=.1, y=.1, foreground=True)
        self.send('axis', 2, device='dualsense', code='R2', kind='trigger', value=.6, foreground=True)
        self.send('axis', 3, device='dualsense', code='R2', kind='trigger', value=0, foreground=True)
        result = self.capture.stop()
        self.assertEqual(len(result['intervals']), 1)
        self.assertEqual(result['intervals'][0]['value'], .6)

    def test_error_closes_capture_but_preserves_data(self):
        self.button('W', 1)
        self.send('error', 2)
        self.button('Q', 3)
        result = self.capture.stop()
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['intervals'][0]['end'], 2)
        self.assertEqual(result['gaps'][0]['type'], 'capture')
        self.assertEqual(json.loads(self.capture.path.read_text(encoding='utf-8'))['state'], 'failed')

    def test_failure_keeps_first_diagnostic_and_last_confirmed_input(self):
        from input_capture import failure_event
        self.button('W', 1)
        self.send('watermark', 1.5)
        self.clock.value = 103
        try:
            raise PermissionError(13, 'synthetic password=secret-value sk-secret-test')
        except PermissionError as error:
            self.source.callback(failure_event('journal_write', error))
        receipt = self.capture.path.with_name('input-capture-diagnostic.json')
        first = receipt.read_bytes()
        self.source.callback(failure_event('source_thread', RuntimeError('secondary cleanup')))
        self.assertEqual(receipt.read_bytes(), first)
        diagnostic = json.loads(first)
        self.assertEqual(diagnostic['component'], 'journal_write')
        self.assertEqual(diagnostic['exception_type'], 'PermissionError')
        self.assertEqual(diagnostic['errno'], 13)
        self.assertEqual(diagnostic['confirmed_until_seconds'], 1.5)
        self.assertEqual(diagnostic['frames'][-1]['file'], 'test_input_capture.py')
        self.assertNotIn('secret-value', first.decode('utf-8'))
        self.assertNotIn('sk-secret-test', first.decode('utf-8'))
        self.button('Q', 4)
        value = self.capture.stop(duration=5)
        self.assertEqual(value['failure'], diagnostic)
        self.assertEqual(value['intervals'][0]['end'], 1.5)
        self.assertEqual(len(value['intervals']), 1)
        self.assertTrue(any(g['start'] == 1.5 and g['end'] == 5 for g in value['gaps']))

    def test_live_health_detects_silent_source_exit_without_reading_history(self):
        self.button('W', 1)
        self.send('watermark', 1.5)
        self.source.healthy = lambda: False
        self.clock.value = 104
        with patch('input_capture._read_journal', side_effect=AssertionError('health must not read history')):
            status = self.capture.health()
        self.assertEqual(status['state'], 'failed')
        self.assertIn('线程意外退出', status['error'])
        self.assertEqual(status['confirmed_until_seconds'], 1.5)

    def test_native_failure_event_reaches_collector_with_component_and_exception(self):
        from input_capture_windows import WindowsInputSource
        source = WindowsInputSource(None, None)
        source.callback = self.source.callback
        self.clock.value = 103
        source._failed('controller_poll', OSError(5, 'synthetic SDL failure'))
        self.assertTrue(source._stop.is_set())
        self.assertFalse(source.healthy())
        status = self.capture.health()
        self.assertIn('手柄输入读取失败', status['error'])
        receipt = json.loads(self.capture.path.with_name('input-capture-diagnostic.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['component'], 'controller_poll')
        self.assertEqual(receipt['errno'], 5)

    def test_offset_matches_video_seconds(self):
        self.capture.stop()
        source = Source()
        capture = InputRecorder(Path(self.temp.name) / 'offset', lambda: source, clock=self.clock, flush_interval=60)
        capture.start(origin=100, video_offset=2.5)
        self.addCleanup(capture.stop)
        source.callback({'type': 'focus', 'foreground': True, 'timestamp': 100.02})
        source.callback({'type': 'button', 'foreground': True, 'timestamp': 100.12,
                         'device': 'keyboard', 'code': 'A', 'down': True})
        source.callback({'type': 'button', 'foreground': True, 'timestamp': 100.14,
                         'device': 'keyboard', 'code': 'A', 'down': False})
        result = capture.stop()
        self.assertEqual(result['intervals'][0]['start'], 2.62)
        self.assertTrue(any(g['type'] == 'capture' and g['start'] == 0 and g['end'] == 2.5 for g in result['gaps']))

    def test_source_start_failure_closes_and_writes_failed(self):
        self.capture.stop()
        source = Source()
        source.start = lambda callback: (_ for _ in ()).throw(InputCaptureError('测试启动失败'))
        capture = InputRecorder(Path(self.temp.name) / 'fail', lambda: source, clock=self.clock)
        with self.assertRaises(InputCaptureError): capture.start()
        self.assertEqual(capture.snapshot()['state'], 'failed')
        self.assertEqual(source.stopped, 1)

    def test_no_sensitive_or_non_key_fields_persisted(self):
        self.button('A', 1, text='secret', window='other-app', clipboard='private')
        self.button('bad:<script>', 2)
        value = json.dumps(self.capture.stop(), ensure_ascii=False)
        self.assertNotIn('secret', value)
        self.assertNotIn('private', value)
        self.assertNotIn('other-app', value)
        self.assertNotIn('<script>', value)

    def test_out_of_order_same_key_does_not_make_negative_duration(self):
        self.button('W', 2)
        self.button('W', 1, False)
        self.button('W', 3, False)
        i = self.capture.stop()['intervals'][0]
        self.assertEqual((i['start'], i['end']), (2, 3))


class ProtocolTests(unittest.TestCase):
    def test_windows_selects_background_compatible_controller_backend_before_init(self):
        from unittest.mock import MagicMock
        dll=MagicMock()
        dll.SDL_InitSubSystem.return_value=0
        dll.SDL_NumJoysticks.return_value=0
        with patch('input_capture_devices.C.CDLL',return_value=dll), patch('input_capture_devices.os.name','nt'):
            source=SDLControllers('synthetic',lambda event:None,lambda:100.)
            source.close()
        calls=dll.mock_calls
        initialized=next(i for i,c in enumerate(calls) if c[0]=='SDL_InitSubSystem')
        hints={c.args[0]:c.args[1] for c in calls[:initialized] if c[0]=='SDL_SetHint'}
        self.assertEqual(hints[b'SDL_JOYSTICK_RAWINPUT'],b'0')
        self.assertEqual(hints[b'SDL_XINPUT_ENABLED'],b'1')
        self.assertEqual(hints[b'SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS'],b'1')
        self.assertEqual(hints[b'SDL_JOYSTICK_HIDAPI_PS5'],b'1')

    def test_sdl_native_packet_layout_to_persisted_buttons_sticks_and_triggers(self):
        import struct
        from types import SimpleNamespace
        # Independent wire bytes exercise the ABI, SDL event pump, recorder and
        # JSON round trip, rather than feeding pre-decoded dictionaries only.
        for device in ('xbox','dualsense'):
            with self.subTest(device=device), TemporaryDirectory() as folder:
                clock=Clock();events=[]
                def packet(typ,stamp,control,value=0):
                    events.append(struct.pack('<IIiBB2xh2x',typ,stamp,17,control,int(typ==0x651),value).ljust(56,b'\0'))
                for b in (0,9,11):packet(0x651,1000,b)
                for a in range(6):packet(0x650,1000,a,20000)
                for b in (0,9,11):packet(0x652,1800,b)
                for a in range(6):packet(0x650,1800,a,0)
                def poll(pointer):
                    if not events:return 0
                    ctypes.memmove(pointer,events.pop(0),56);return 1
                native=SDLControllers.__new__(SDLControllers)
                native.dll=SimpleNamespace(SDL_PollEvent=poll,SDL_GetTicks=lambda:2000)
                native.controllers={17:dict(pointer=None,device=device,axes=[0]*6)}
                native.clock=clock
                source=Source();capture=InputRecorder(folder,lambda:source,clock=clock,flush_interval=60)
                capture.start(origin=100)
                source.callback(dict(type='focus',foreground=True,timestamp=100))
                native.emit=lambda event:source.callback(dict(event,foreground=True))
                clock.value=102
                native.pump()
                result=capture.stop()
                codes={i['code'] for i in result['intervals']}
                expected={'A','LB','DPadUp','LeftStick','RightStick','LT','RT'} if device=='xbox' else {'Cross','L1','DPadUp','LeftStick','RightStick','L2','R2'}
                self.assertEqual(codes,expected)
                buttons=[i for i in result['intervals'] if i['kind']=='button']
                self.assertEqual(len(buttons),3)
                self.assertTrue(all(i['start']==1 and i['end']==1.8 for i in buttons))
                self.assertEqual(json.loads(capture.path.read_text(encoding='utf-8'))['intervals'],result['intervals'])

    def test_opt_out_does_not_import_native_or_readiness(self):
        with patch('input_capture.capture_readiness') as check:
            self.assertIsNone(prepare_capture({}, '.'))
            check.assert_not_called()

    def test_whole_screen_keeps_inputs_without_a_found_window(self):
        from input_capture import InputCaptureError, _target
        with patch('input_capture_devices.resolve_sdl'):
            self.assertTrue(capture_readiness({'record_inputs': True, 'source': '整个显示器'})['ready'])
        with patch('input_capture_windows.resolve_target', side_effect=InputCaptureError('closed')):
            self.assertEqual(_target({'source': '整个显示器', 'window': 'Game:Class:game.exe'}).hwnd, 0)
            with self.assertRaises(InputCaptureError):
                _target({'source': '游戏窗口', 'window': 'Game:Class:game.exe'})

    def test_obs_escaping_and_key_names(self):
        self.assertEqual(parse_obs_window('a#3Ab#22:UnityWndClass:game.exe'), ('a:b#', 'UnityWndClass', 'game.exe'))
        with self.assertRaises(InputCaptureError): parse_obs_window('unknown')
        self.assertEqual(key_code(16, 0x36), 'ShiftRight')
        self.assertEqual(key_code(17, flags=2), 'ControlRight')
        self.assertEqual(key_code(13, flags=2), 'NumEnter')
        self.assertIsNone(key_code(255))

    def test_existing_journal_is_not_overwritten(self):
        with TemporaryDirectory() as folder:
            journal = Path(folder) / 'input-events.journal'
            journal.write_text('preserved', encoding='utf-8')
            recorder = InputRecorder(folder, Source)
            with self.assertRaises(InputCaptureError):
                recorder.start()
            recorder.stop(error='已存在记录')
            self.assertEqual(journal.read_text(encoding='utf-8'), 'preserved')
            self.assertFalse((Path(folder) / 'input-events.json').exists())

    def test_sdl_abi_and_both_device_mappings(self):
        self.assertEqual(ctypes.sizeof(Event), 56)
        self.assertEqual(ControllerEvent.value.offset, 16)
        self.assertEqual(XBOX_BUTTONS[0], 'A')
        self.assertEqual(PS_BUTTONS[0], 'Cross')
        self.assertEqual(axis_event('dualsense', 5, [0, 0, 0, 0, 0, 16384])['code'], 'R2')
        self.assertEqual(axis_event('xbox', 0, [1000, 1000, 0, 0, 0, 0])['value'], 0)
        left = axis_event('xbox', 0, [-32768, 0, 0, 0, 0, 0])
        self.assertEqual((left['code'], left['x']), ('LeftStick', -1))

class RawDecoderTests(unittest.TestCase):
    """Inject Win32 structs into the decoder; no device registration is made."""
    def source_for(self, raw, foreground=True):
        from input_capture_windows import WindowsInputSource, TargetWindow
        source = WindowsInputSource(TargetWindow(0, 0, 0, 'synthetic'), 'unused', lambda: 101.)
        source._focus = lambda: foreground
        source._capture_started = 100
        source._stamp = lambda: 101
        events = []
        source._emit = events.append
        def get_data(handle, command, buffer, size, header_size):
            ctypes.cast(size, ctypes.POINTER(ctypes.c_uint)).contents.value = ctypes.sizeof(raw)
            if buffer is not None:
                ctypes.memmove(buffer, ctypes.byref(raw), ctypes.sizeof(raw))
                return ctypes.sizeof(raw)
            return 0
        from types import SimpleNamespace
        source.user = SimpleNamespace(GetRawInputData=get_data)
        return source, events

    def test_raw_keyboard_press_and_release(self):
        from input_capture_windows import RawInput
        raw = RawInput()
        raw.header.type = 1
        raw.data.keyboard.vkey = 87
        source, events = self.source_for(raw)
        source._raw(1)
        raw.data.keyboard.flags = 1
        source._raw(1)
        self.assertEqual([(e['code'], e['down']) for e in events], [('W', True), ('W', False)])

    def test_raw_mouse_buttons_wheel_and_direction(self):
        from input_capture_windows import RawInput
        raw = RawInput()
        raw.header.type = 0
        raw.data.mouse.flags = 1 | 0x400
        raw.data.mouse.data = 120
        raw.data.mouse.x = 30
        raw.data.mouse.y = -30
        source, events = self.source_for(raw)
        source._raw(1)
        self.assertEqual([e['code'] for e in events], ['MouseLeft', 'WheelUp', 'MouseMove'])
        self.assertGreater(events[-1]['x'], 0)
        self.assertLess(events[-1]['y'], 0)

    def test_recording_scope_reads_keyboard_and_mouse_while_target_is_background(self):
        from input_capture_windows import RawInput
        raw = RawInput()
        source, events = self.source_for(raw, False)
        source._capture_started = 100
        raw.header.type = 1
        raw.data.keyboard.vkey = 87
        source._raw(1)
        raw.header.type = 0
        raw.data.mouse.flags = 1
        raw.data.mouse.x = 12
        source._raw(1)
        self.assertEqual([e['code'] for e in events], ['W', 'MouseLeft', 'MouseMove'])

    def test_queued_old_event_is_not_attributed_after_focus_return(self):
        from input_capture_windows import RawInput
        raw = RawInput()
        raw.header.type = 1
        raw.data.keyboard.vkey = 87
        source, events = self.source_for(raw)
        source._capture_started = 102
        source._raw(1)
        self.assertEqual(events, [])



class JournalAndFocusRegressionTests(unittest.TestCase):
    setUp = CollectorTests.setUp
    send = CollectorTests.send
    button = CollectorTests.button

    def test_live_checkpoint_stays_small_and_recovers_holds(self):
        from input_capture import recover_capture
        for index in range(500):
            self.button('A', index * .01)
            self.button('A', index * .01 + .005, False)
        self.button('W', 5)
        self.clock.value = 106
        self.capture._flush()
        checkpoint = json.loads(self.capture.path.read_text(encoding='utf-8'))
        self.assertEqual(checkpoint['intervals'], [])
        self.assertEqual(checkpoint['journal_records'], 500)
        self.assertLess(self.capture.path.stat().st_size, 2000)
        recovered = recover_capture(self.temp.name, duration=8)
        self.assertEqual(len(recovered['intervals']), 501)
        self.assertEqual(recovered['intervals'][-1]['end'], 6)
        self.assertEqual(recovered['gaps'][-1]['start'], 6)
        self.assertEqual(recovered['gaps'][-1]['end'], 8)

    def test_recovery_ignores_uncheckpointed_and_partial_journal_tail(self):
        from input_capture import recover_capture
        self.button('A', 1)
        self.button('A', 2, False)
        self.capture._flush()
        with self.capture.journal_path.open('a', encoding='utf-8') as file:
            file.write('{"type":"interval","value":{"untrusted":')
        recovered = recover_capture(self.temp.name, 5)
        self.assertEqual(len(recovered['intervals']), 1)
        self.assertEqual(recovered['intervals'][0]['code'], 'A')
        self.assertEqual(recovered['gaps'][-1]['end'], 5)

    def test_history_read_does_not_hold_capture_lock(self):
        import threading
        import input_capture
        entered, release = threading.Event(), threading.Event()
        original = input_capture._read_journal
        def blocking_read(*args):
            entered.set()
            release.wait(2)
            return original(*args)
        with patch('input_capture._read_journal', side_effect=blocking_read):
            thread = threading.Thread(target=self.capture.snapshot)
            thread.start()
            self.assertTrue(entered.wait(1))
            self.button('Q', 1)
            self.button('Q', 1.002, False)
            release.set()
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_raw_message_age_is_not_clamped_to_sixty_seconds(self):
        from input_capture_windows import WindowsInputSource, TargetWindow
        from types import SimpleNamespace
        source = WindowsInputSource(TargetWindow(0,0,0,'test'), 'unused', lambda: 1000.)
        source.kernel = SimpleNamespace(GetTickCount64=lambda: 100000)
        source.user = SimpleNamespace(GetMessageTime=lambda: 10000)
        self.assertEqual(source._stamp(), 910.)

    def test_checkpoint_hold_does_not_extend_beyond_acknowledged_boundary(self):
        self.button('W', 1)
        self.send('watermark', 1.5)
        self.clock.value=110
        self.capture._flush()
        checkpoint=json.loads(self.capture.path.read_text(encoding='utf-8'))
        self.assertEqual(checkpoint['duration'], 1.5)
        self.assertEqual(checkpoint['active'][0]['end'], 1.5)
        value=self.capture.stop(duration=10)
        self.assertEqual(value['intervals'][0]['end'], 1.5)
        self.assertTrue(any(g['type']=='capture' and g['start']==1.5 and g['end']>=10 for g in value['gaps']))

    def test_source_stop_wait_does_not_extend_hold_past_final_ack(self):
        self.button('W', 1)
        self.send('watermark', 1.5)
        def stop_after_wait():
            self.source.stopped += 1
            self.clock.value = 104
        self.source.stop = stop_after_wait
        value = self.capture.stop(duration=5)
        self.assertEqual(value['intervals'][0]['end'], 1.5)
        self.assertTrue(any(g['type']=='capture' and g['start']==1.5 and g['end']==5 for g in value['gaps']))
        journal = [json.loads(line) for line in self.capture.journal_path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([r['value']['end'] for r in journal if r['type']=='interval'], [1.5])

    def test_observer_error_closes_hold_at_last_ack_and_records_gap(self):
        self.button('W', 1)
        self.send('watermark', 1.5)
        self.send('error', 3)
        value = self.capture.stop(duration=5)
        self.assertEqual(value['state'], 'failed')
        self.assertEqual(value['intervals'][0]['end'], 1.5)
        self.assertTrue(any(g['type']=='capture' and g['start']==1.5 and g['end']==5 for g in value['gaps']))

    def test_shared_tick_mapping_preserves_event_time_across_delivery_delay(self):
        from input_capture_windows import SystemTickClock
        ticks = [100000]
        mapper = SystemTickClock(self.clock, lambda: ticks[0])
        ticks[0] = 101000
        first = mapper.from_tick32(100500)
        self.clock.value = 190
        ticks[0] = 190000
        self.assertEqual(mapper.from_tick32(100500), first)
        self.assertEqual(first, 100.5)

if __name__ == '__main__':
    unittest.main()
