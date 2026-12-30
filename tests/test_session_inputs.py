"""Synthetic lifecycle checks: no OBS, native listeners, or cloud requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import threading
import unittest
import json
import zipfile

import recorder
from review_runtime import ReviewAPI, prepare_window, render_player


class SessionInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = dict(game='Synthetic', vault=str(self.root / 'library'), source='游戏窗口',
            window='synthetic:window:test.exe', mic='default', record_inputs=True,
            transcription_provider='qwen', language='zh')

    def session(self, **changes):
        folder = self.root / 'library' / '场次' / 'synthetic'
        folder.mkdir(parents=True)
        recorder.write(folder / 'session.json', dict(id='synthetic', game='Synthetic', created='synthetic',
            settings=self.cfg, state='录制中', **changes))
        return recorder.Session(folder)

    def test_capture_begins_only_after_obs_ack_on_output_clock(self):
        client, capture = MagicMock(), MagicMock()
        statuses=iter(SimpleNamespace(output_active=True,output_duration=ms) for ms in (0,0,100,200,300))
        def status():
            capture.start.assert_not_called()
            return next(statuses)
        client.get_record_status.side_effect=status
        calls = []
        client.start_record.side_effect = lambda: calls.append('obs')
        capture.start.side_effect = lambda **kwargs: calls.append('inputs')
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=capture), patch.object(recorder.time, 'sleep'), \
             patch.object(recorder.time, 'perf_counter', side_effect=[100,100.002,100.4,100.402,100.5,100.502,100.6,100.602,100.7,100.702]):
            session = recorder.Session.start(self.cfg, progress=lambda stage: calls.append(stage))
        self.assertEqual(calls, ['正在启动录像', 'obs', '正在准备操作记录', 'inputs'])
        self.assertEqual(capture.start.call_count, 1)
        self.assertAlmostEqual(capture.start.call_args.kwargs['origin'], 100.701)
        self.assertEqual(capture.start.call_args.kwargs['video_offset'], .3)
        self.assertEqual(session.meta['input_clock']['initial_seconds'], .3)
        self.assertEqual(session.meta['input_state'], 'recording')
        client.disconnect.assert_called_once()
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=700),101.1,101.102))
        capture.stop.assert_not_called()
        capture.stop.return_value = {'state': 'complete'}
        session.finish_inputs(3)

    def test_video_time_that_has_not_moved_yet_still_starts_listeners(self):
        """A machine busy loading the game: OBS confirms recording but reports no progress for seconds."""
        from itertools import count
        client,capture=MagicMock(),MagicMock()
        client.get_record_status.return_value=SimpleNamespace(output_active=True,output_duration=0)
        capture.stop.return_value={'state':'failed'}
        with patch.object(recorder,'client',return_value=client), patch.object(recorder,'ensure_idle'), \
             patch.object(recorder,'configure_scene'), patch.object(recorder.shutil,'disk_usage',return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture',return_value=capture), patch.object(recorder.time,'sleep'), \
             patch.object(recorder.time,'perf_counter',side_effect=count(100,.1)):
            session=recorder.Session.start(self.cfg)
        capture.start.assert_called_once()
        capture.stop.assert_not_called()
        client.disconnect.assert_called_once()
        client.stop_record.assert_not_called()
        self.assertEqual(session.meta['state'],'录制中')
        self.assertEqual(session.meta['input_state'],'recording')
        # The listeners and the first row of the pairing table start from the same answer.
        origin=capture.start.call_args.kwargs['origin']
        self.assertEqual(session._input_clock_anchor[0],origin)
        self.assertEqual(recorder.read(session.path/'input-clock.json')['samples'][0][:2],[0,0])
        self.assertLessEqual(client.get_record_status.call_count,52)

    def test_capture_failure_is_finalized_during_live_clock_check(self):
        from input_capture import InputRecorder, failure_event
        from tests.test_input_capture import Clock, Source
        session = self.session(input_state='recording', input_clock={'initial_seconds': 0})
        clock, source = Clock(), Source()
        capture = InputRecorder(session.path, lambda: source, clock=clock, flush_interval=60)
        capture.start(origin=100)
        self.addCleanup(capture.stop)
        session._input_capture = capture
        session._input_clock_anchor = (100, 0, 0)
        session._input_clock_continuous = True
        source.callback(dict(type='focus', timestamp=100, foreground=True))
        source.callback(dict(type='button', timestamp=101, device='keyboard', code='W', down=True, foreground=True))
        source.callback(dict(type='watermark', timestamp=101.5))
        clock.value = 102
        source.callback(failure_event('raw_input', ValueError('synthetic parse failure')))
        clock.value = 105
        self.assertFalse(session.observe_input_clock(SimpleNamespace(output_duration=5000), 105, 105))
        self.assertIsNone(session._input_capture)
        self.assertEqual(session.meta['input_state'], 'failed')
        self.assertEqual(session.meta['state'], '录制中')
        self.assertIn('键鼠输入读取失败', session.meta['input_error'])
        self.assertFalse(session._input_clock_continuous)
        value = recorder.read(session.path/'input-events.json')
        self.assertEqual(value['failure']['component'], 'raw_input')
        self.assertEqual(value['intervals'][0]['end'], 1.5)
        self.assertTrue(any(g['start'] == 1.5 and g['end'] == 5 for g in value['gaps']))

    def test_journal_failure_does_not_turn_initial_obs_time_into_measured_alignment(self):
        session = self.session(input_state='recording', input_clock=dict(initial_seconds=.199))
        capture, events = MagicMock(), MagicMock()
        capture.health.return_value = dict(state='failed', error='操作日志写入失败')
        capture.stop.return_value = dict(version=1, state='failed', duration=5.199,
                                         error='操作日志写入失败')
        session._input_capture = capture
        session._input_clock_events = events
        session._input_clock_anchor = (100, .199, .001)
        session._input_clock_continuous = True
        self.assertFalse(session.observe_input_clock(SimpleNamespace(output_duration=5199), 105, 105.002))
        events.close.assert_called_once()
        self.assertIsNone(session._input_capture)
        self.assertFalse(session._input_clock_continuous)
        self.assertEqual(session.meta['input_state'], 'failed')
        self.assertEqual(session.meta['input_clock']['initial_seconds'], .199)
        with patch.object(recorder, 'video_clock_endpoint') as endpoint:
            session.calibrate_input_clock('synthetic-only.mp4')
        endpoint.assert_not_called()
        from review_runtime import input_alignment
        self.assertEqual(input_alignment(session.meta)['source'], 'uncalibrated')

    def test_delayed_listener_start_marks_all_preceding_video_as_startup_gap(self):
        from input_capture import InputRecorder
        session=self.session()
        source=MagicMock()
        capture=InputRecorder(session.path,lambda:source,clock=lambda:100.73,flush_interval=60)
        self.addCleanup(capture.stop)
        session._input_capture=capture
        capture.start(origin=100.701,video_offset=.3)
        session.finish_inputs(1)
        data=recorder.read(session.path/'input-events.json')
        startup=next(gap for gap in data['gaps'] if '启动确认' in gap['reason'])
        self.assertEqual(startup['start'],0)
        self.assertAlmostEqual(startup['end'],.329)
        self.assertEqual(data['intervals'],[])

    def test_opt_out_never_prepares_native_source(self):
        from input_capture import prepare_capture
        with patch('input_capture.capture_readiness') as check:
            self.assertIsNone(prepare_capture({**self.cfg, 'record_inputs': False}, self.root))
            check.assert_not_called()

    def test_resumed_is_strict_boolean_in_desktop_and_export_public_inputs(self):
        session=self.session(media={'duration':5})
        session.update(state='可回看',transcription_state='ready')
        values=[True,False,1,'true','false',{},[],None]
        intervals=[dict(id=str(i),device='xbox',code='LeftStick',kind='axis',start=i*.3,end=i*.3+.2,
                        x=.5,y=0,resumed=value,private_field='must not cross bridge') for i,value in enumerate(values)]
        recorder.write(session.path/'input-events.json',dict(version=1,state='complete',duration=5,timebase='video_seconds',
            intervals=intervals,gaps=[dict(start=3,end=4,type='capture',reason='synthetic gap',resumed=True)]))
        recorder.write(session.path/'录像.whisper.json',dict(segments=[]))
        (session.path/'录像.mp4').write_bytes(b'synthetic media fixture')
        desktop=ReviewAPI(session.path,{}).get_snapshot()['data']['inputs']
        self.assertIs(desktop['intervals'][0]['resumed'],True)
        for row in desktop['intervals'][1:]:self.assertNotIn('resumed',row)
        for row in desktop['intervals']:self.assertNotIn('private_field',row)
        self.assertNotIn('resumed',desktop['gaps'][0])
        with patch('review_runtime.render_player',wraps=render_player) as render:
            archive=session.package()
        with zipfile.ZipFile(archive) as bundle:
            name=next(name for name in bundle.namelist() if name.endswith('/input-events.json'))
            exported=json.loads(bundle.read(name))
        self.assertEqual(exported,desktop)
        self.assertEqual(render.call_args.args[1]['inputs'],desktop)

    def test_unconfirmed_start_never_starts_listeners_and_finalizes_failure(self):
        client, capture = MagicMock(), MagicMock()
        stages = []
        client.get_record_status.return_value = SimpleNamespace(output_active=False)
        capture.stop.return_value = {'state': 'failed'}
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=capture), patch.object(recorder.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '尚未确认'):
                recorder.Session.start(self.cfg, progress=stages.append)
        self.assertEqual(stages, ['正在启动录像'])
        capture.start.assert_not_called()
        capture.stop.assert_called_once()
        client.disconnect.assert_called_once()

    def test_capture_failure_does_not_abandon_confirmed_recording(self):
        client, capture = MagicMock(), MagicMock()
        client.get_record_status.side_effect = [SimpleNamespace(output_active=True,output_duration=ms) for ms in (200,300,400)]
        capture.start.side_effect = RuntimeError('synthetic listener failed')
        capture.stop.return_value = {'state': 'failed'}
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=capture), patch.object(recorder.time,'sleep'), \
             patch.object(recorder.time,'perf_counter',side_effect=[100,100.002,100.1,100.102,100.2,100.202]):
            session = recorder.Session.start(self.cfg)
        capture.start.assert_called_once()
        self.assertEqual(session.meta['state'], '录制中')
        self.assertEqual(session.meta['input_state'], 'failed')
        client.stop_record.assert_not_called()

    def test_opt_out_start_reports_video_only_and_keeps_existing_call_compatible(self):
        client = MagicMock()
        client.get_record_status.return_value = SimpleNamespace(output_active=True)
        stages = []
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=None):
            session = recorder.Session.start({**self.cfg, 'record_inputs': False}, None, progress=stages.append)
        self.assertEqual(stages, ['正在启动录像'])
        self.assertEqual(session.meta['state'], '录制中')
        self.assertNotIn('input_clock', session.meta)
        client.start_record.assert_called_once_with()
        client.disconnect.assert_called_once_with()

    def test_playtest_game_marks_the_session_at_start(self):
        # Path: recording starts while a 跑测验收 game is the active one.
        client = MagicMock()
        client.get_record_status.return_value = SimpleNamespace(output_active=True)
        cfg = {**self.cfg, 'record_inputs': False, 'playtest_of': self.cfg['game'], 'playtest_target': '新手引导'}
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=None):
            session = recorder.Session.start(cfg)
            plain = recorder.Session.start({**self.cfg, 'record_inputs': False})
        self.assertEqual((session.meta['acceptance'], session.meta['acceptance_target']), (True, '新手引导'))
        self.assertEqual(session.meta['game'], self.cfg['game'])
        self.assertNotIn('acceptance', plain.meta)

    def test_progress_callback_failure_cannot_abort_confirmed_recording(self):
        client, capture = MagicMock(), MagicMock()
        client.get_record_status.side_effect = [SimpleNamespace(output_active=True, output_duration=ms) for ms in (200, 300, 400)]
        progress = MagicMock(side_effect=RuntimeError('Synthetic presentation failure'))
        with patch.object(recorder, 'client', return_value=client), patch.object(recorder, 'ensure_idle'), \
             patch.object(recorder, 'configure_scene'), patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch('input_capture.prepare_capture', return_value=capture), patch.object(recorder.time, 'sleep'), \
             patch.object(recorder.time, 'perf_counter', side_effect=[100, 100.002, 100.1, 100.102, 100.2, 100.202]):
            session = recorder.Session.start(self.cfg, progress=progress)
        self.assertEqual([call.args[0] for call in progress.call_args_list], ['正在启动录像', '正在准备操作记录'])
        self.assertEqual(session.meta['state'], '录制中')
        self.assertEqual(session.meta['input_state'], 'recording')
        self.assertAlmostEqual(capture.start.call_args.kwargs['origin'], 100.201)
        self.assertEqual(capture.start.call_args.kwargs['video_offset'], .4)
        client.stop_record.assert_not_called()
        client.disconnect.assert_called_once_with()

    def test_stop_releases_listeners_before_obs_request_and_media_work(self):
        session = self.session()
        client, capture = MagicMock(), MagicMock()
        session._input_capture = capture
        calls = []
        capture.stop.side_effect = lambda **kwargs: calls.append('inputs') or {'state': 'complete'}
        client.send.return_value = SimpleNamespace(record_directory=str(session.path))
        client.get_record_status.side_effect = [SimpleNamespace(output_active=True, output_duration=12000), SimpleNamespace(output_active=False)]
        client.stop_record.side_effect = lambda: calls.append('obs') or SimpleNamespace(output_path=str(session.path / 'obs.mkv'))
        client.get_input_list.return_value.inputs = []
        with patch.object(recorder, 'client', return_value=client), patch.object(session, 'adopt_recording'), \
             patch.object(session, 'prepare_video', side_effect=lambda: calls.append('media')):
            session.stop()
        self.assertEqual(calls, ['inputs', 'obs', 'media'])
        capture.stop.assert_called_once_with(duration=12, interrupted=False, error=None)
        client.disconnect.assert_called_once()

    def test_stop_persists_microphone_gaps_before_media_work(self):
        """触发路径：用户 → 无模型停录 → 重新打开场次 → 重听曾经静音的时间，不能只在录制窗口里看到。"""
        session = self.session()
        session._microphone_levels = MagicMock()
        spans = [dict(start=7, end=40)]
        session._microphone_levels.recording_ranges.return_value = spans
        client = MagicMock()
        client.send.return_value = SimpleNamespace(record_directory=str(session.path))
        client.get_record_status.side_effect = [SimpleNamespace(output_active=True, output_duration=47000), SimpleNamespace(output_active=False)]
        client.stop_record.return_value = SimpleNamespace(output_path=str(session.path / 'obs.mp4'))
        with patch.object(recorder, 'client', return_value=client), patch.object(session, 'adopt_recording'), patch.object(session, 'prepare_video'):
            session.stop()
        session._microphone_levels.recording_ranges.assert_called_once_with(47)
        self.assertEqual(recorder.Session(session.path).meta['mic_watch'], spans)

    def test_start_validation_and_stop_failures_release_owned_connections(self):
        client=MagicMock()
        with patch.object(recorder,'client',return_value=client), patch.object(recorder,'ensure_idle',side_effect=RuntimeError('synthetic busy')):
            with self.assertRaisesRegex(RuntimeError,'synthetic busy'):recorder.Session.start(self.cfg)
        client.disconnect.assert_called_once()
        client.reset_mock()
        session=self.session()
        client.send.side_effect=ConnectionError('synthetic directory query failure')
        with patch.object(recorder,'client',return_value=client):
            with self.assertRaises(ConnectionError):session.stop()
        client.disconnect.assert_called_once()

    def test_final_alignment_uses_final_video_and_post_listener_stop_boundary(self):
        session=self.session(input_state='complete')
        interval=dict(id='a',device='keyboard',code='A',start=2,end=2.1)
        recorder.write(session.path/'input-events.json',dict(version=1,state='complete',duration=10,
            timebase='video_seconds',intervals=[interval],gaps=[]))
        original=(session.path/'input-events.json').read_bytes()
        session._input_clock_anchor=(100,.3,.001)
        session._input_clock_continuous=True
        session._input_stop_boundary=(112,112.01)
        with patch.object(recorder,'video_clock_endpoint',return_value=(14.1,1/30)):
            session.calibrate_input_clock(session.path/'录像.mp4')
        measured=session.meta['input_alignment']
        self.assertAlmostEqual(measured['offset_seconds'],1.795)
        self.assertAlmostEqual(measured['uncertainty_seconds'],.106)
        self.assertEqual(measured['stop_request_raw_seconds'],12.3)
        self.assertEqual((session.path/'input-events.json').read_bytes(),original)

    def test_alignment_declines_recovered_interrupted_or_uncertain_clocks(self):
        session=self.session(input_state='complete')
        recorder.write(session.path/'input-events.json',dict(version=1,state='complete',duration=10,
            timebase='video_seconds',intervals=[],gaps=[]))
        with patch.object(recorder,'video_clock_endpoint',return_value=(14.1,1/30)) as endpoint:
            session.calibrate_input_clock('synthetic')
            endpoint.assert_not_called()
            session._input_clock_anchor=(100,.3,.2)
            session._input_clock_continuous=True
            session._input_stop_boundary=(112,112.01)
            session.calibrate_input_clock('synthetic')
            self.assertNotIn('input_alignment',session.meta)
            session._input_clock_anchor=(100,.3,.001)
            session.update(input_state='interrupted')
            session.calibrate_input_clock('synthetic')
            self.assertNotIn('input_alignment',session.meta)
            session.update(input_state='complete')
            session._input_clock_continuous=False
            session.calibrate_input_clock('synthetic')
            self.assertNotIn('input_alignment',session.meta)

    def test_stop_boundary_is_sampled_after_slow_listener_finish(self):
        session=self.session()
        client,capture,events=MagicMock(),MagicMock(),MagicMock()
        session._input_capture=capture
        session._input_clock_events=events
        now=SimpleNamespace(value=100.)
        capture.stop.side_effect=lambda **kw:setattr(now,'value',103.) or {'state':'complete'}
        client.send.return_value=SimpleNamespace(record_directory=str(session.path))
        client.get_record_status.side_effect=[SimpleNamespace(output_active=True,output_duration=12000),SimpleNamespace(output_active=False)]
        client.stop_record.return_value=SimpleNamespace(output_path=str(session.path/'obs.mkv'))
        client.get_input_list.return_value.inputs=[]
        events.boundary.return_value=(103.,103.01)
        with patch.object(recorder,'client',return_value=client),patch.object(recorder.time,'perf_counter',side_effect=lambda:now.value), \
             patch.object(session,'adopt_recording'),patch.object(session,'prepare_video'):
            session.stop()
        events.boundary.assert_called_once_with(103.)
        events.close.assert_called_once()
        self.assertEqual(session._input_stop_boundary,(103.,103.01))

    def test_event_observer_requires_continuous_started_output_and_short_stop_boundary(self):
        request=SimpleNamespace(base_client=SimpleNamespace(host='127.0.0.1',port=4455,password='synthetic'))
        connection=MagicMock()
        with patch.object(recorder.obs,'EventClient',return_value=connection):
            events=recorder._InputClockEvents(request)
        event=lambda state:SimpleNamespace(output_state='OBS_WEBSOCKET_OUTPUT_'+state)
        self.assertIsNone(events.boundary(100))
        events.on_record_state_changed(event('STARTED'))
        with patch.object(recorder.time,'perf_counter',return_value=100.02):
            events.on_record_state_changed(event('STOPPING'))
        self.assertEqual(events.boundary(100),(100,100.02))
        self.assertIsNone(events.boundary(99))
        self.assertIsNone(events.boundary(100.1))
        events.on_record_state_changed(event('PAUSED'))
        events.on_record_state_changed(event('RESUMED'))
        self.assertIsNone(events.boundary(100))
        events.close()
        connection.disconnect.assert_called_once()

    def test_video_clock_endpoint_ignores_longer_container_audio(self):
        from fractions import Fraction
        video=SimpleNamespace(duration=1200,start_time=2,time_base=Fraction(1,100),average_rate=30)
        media=SimpleNamespace(streams=SimpleNamespace(video=[video]),duration=13000000)
        with patch.object(recorder.av,'open') as container:
            container.return_value.__enter__.return_value=media
            self.assertEqual(recorder.video_clock_endpoint('synthetic'),(12.02,1/30))
            video.duration=None
            with self.assertRaises(ValueError):recorder.video_clock_endpoint('synthetic')

    def test_device_enumeration_failure_releases_connection(self):
        client=MagicMock()
        with patch.object(recorder,'client',return_value=client), patch.object(recorder,'ensure_idle'), patch('device_inventory.devices',side_effect=RuntimeError('synthetic failed inventory')):
            with self.assertRaisesRegex(RuntimeError,'synthetic failed inventory'):recorder.devices()
        client.disconnect.assert_called_once()

    def test_recovery_marks_gap_without_resuming_capture(self):
        session = self.session()
        recorder.write(session.path / 'input-events.json', dict(version=1, state='recording', duration=2,
            timebase='video_seconds', intervals=[], gaps=[]))
        with patch('input_capture.prepare_capture') as prepare:
            session.finish_inputs(5, interrupted=True)
            prepare.assert_not_called()
        data = recorder.read(session.path / 'input-events.json')
        self.assertEqual(data['state'], 'interrupted')
        self.assertEqual((data['gaps'][0]['start'], data['gaps'][0]['end']), (2, 5))

    def test_hybrid_recovery_reuses_original(self):
        """触发路径：操作系统 → 录制中断 → 恢复整理 → 没有停止回执 → 找不到双轨原片或重复封装。"""
        session = self.session(recording_format='hybrid_mp4')
        original = session.path / 'obs.mp4'
        original.write_bytes(b'synthetic fragments')
        video = session.path / '录像.mp4'
        with patch.object(recorder, 'probe', return_value=dict(duration=4, audio=2, video=1)), \
             patch.object(recorder.time, 'sleep'), patch.object(recorder, 'run') as run:
            session.adopt_recording()
            session.prepare_video()
            session.adopt_recording()
        run.assert_not_called()
        self.assertEqual(session.meta['processing_source'], video.name)
        self.assertEqual(session.recording_path(), video)
        self.assertEqual(video.read_bytes(), b'synthetic fragments')
        self.assertEqual(list(session.path.glob('*.mp4')), [video])

    def test_meter_uses_final_limit_after_x264_flush(self):
        """触发路径：用户 → 软件编码录制时耳机静音 → 立刻结束再打开 → 编码队列会让停录前读到的片长少一秒多，定位过早。"""
        from microphone_monitor import MicrophoneLevels
        session = self.session(recording_format='hybrid_mp4',mic_watch=[dict(start=5.8,end=37.8)])
        (session.path/'录像.mp4').write_bytes(b'synthetic')
        levels = session._microphone_levels = MicrophoneLevels(clock=lambda: 0)
        levels.muted = False
        levels.track = True
        for stamp in range(7,40):
            levels.clock = lambda: stamp
            levels.on_input_volume_meters(SimpleNamespace(inputs=[dict(inputName='口述',inputLevelsMul=[[0,0,0]])]))
        session._mic_stop_at = 50
        levels.clock = lambda: 53
        with patch.object(recorder,'probe',return_value=dict(duration=50, audio=2, video=1)):
            session.adopt_recording()
        self.assertEqual(session.meta['mic_watch'],[dict(start=7,end=39)])

    def test_incomplete_hybrid_is_not_published(self):
        """触发路径：操作系统 → 录制刚开始就中断 → 恢复整理 → 没有完整双轨 → 回看入口误报可用。"""
        session = self.session(recording_format='hybrid_mp4')
        original = session.path / 'obs.mp4'
        original.write_bytes(b'synthetic incomplete')
        with patch.object(recorder, 'probe', return_value=dict(duration=1, audio=1, video=1)), \
             patch.object(recorder.time, 'sleep'), self.assertRaises(RuntimeError):
            session.adopt_recording()
        self.assertFalse((session.path / '录像.mp4').exists())
        self.assertTrue(original.exists())

    def test_legacy_mkv_is_still_original(self):
        """触发路径：旧版本 → 重新转写 → MKV 和回看 MP4 共存 → 选错音轨 → 无法提取独立口述。"""
        session = self.session()
        raw = session.path / '原始录像.mkv'
        raw.write_bytes(b'synthetic dual track')
        video = session.path / '录像.mp4'
        video.write_bytes(b'synthetic mix')
        with patch.object(recorder, 'probe', return_value=dict(duration=4, audio=2, video=1)), \
             patch.object(recorder, 'run') as run:
            session.adopt_recording()
            session.prepare_video()
        run.assert_not_called()
        self.assertEqual(session.meta['processing_source'], raw.name)
        self.assertEqual(video.read_bytes(), b'synthetic mix')

    def test_video_finalization_marks_uncaptured_tail_without_overwriting_intervals(self):
        session = self.session(media={'duration': 12})
        (session.path / '录像.mp4').write_bytes(b'synthetic published media')
        interval = dict(id='1', start=1, end=3, device='keyboard', code='KeyW', kind='button', label='W')
        recorder.write(session.path / 'input-events.json', dict(version=1, state='complete', duration=11.8,
            timebase='video_seconds', intervals=[interval], gaps=[]))
        with patch.object(recorder, 'probe', return_value={'duration': 12}), patch.object(recorder, 'run') as run:
            session.prepare_video()
        run.assert_not_called()
        data = recorder.read(session.path / 'input-events.json')
        self.assertEqual(data['duration'], 12)
        self.assertEqual(data['intervals'], [interval])
        self.assertEqual((data['gaps'][0]['start'], data['gaps'][0]['end']), (11.8, 12))

    def test_video_is_published_before_blocked_transcription(self):
        session = self.session()
        entered, release = threading.Event(), threading.Event()
        errors = []
        options = dict(provider='qwen', region='beijing', model='synthetic')
        def transcribe(*args):
            entered.set()
            release.wait(3)
            return [{'start': 0, 'end': 1, 'text': 'Synthetic words'}]
        def run(args, log):
            Path(args[-1]).write_bytes(b'synthetic media fixture')
        def process():
            try:session.process()
            except Exception as error:errors.append(error)
        with patch.object(session, 'adopt_recording', side_effect=lambda: session.update(media={'duration': 12}, processing_source='raw.mkv')), \
             patch.object(recorder, 'run', side_effect=run), patch.object(recorder, 'probe', return_value={'duration': 12}), \
             patch.object(recorder, 'microphone_is_silent', return_value=False), \
             patch('transcription_runtime.profile', return_value=options), patch('secret_store.load_key', return_value='synthetic'), \
             patch('qwen_transcription.transcribe', side_effect=transcribe):
            worker = threading.Thread(target=process)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue((session.path / '录像.mp4').is_file())
                self.assertTrue((session.path / '独立回看.html').is_file())
                api = ReviewAPI(session.path, {})
                self.assertEqual(api.get_snapshot()['data']['transcription']['state'], 'pending')
                self.assertTrue(api.rename_session('Named while transcribing')['ok'])
            finally:
                release.set()
                worker.join(4)
        self.assertFalse(errors, errors)
        self.assertEqual(api.get_snapshot()['data']['transcription']['state'], 'ready')
        self.assertEqual(api.get_snapshot()['data']['title'], 'Named while transcribing')

    def test_corrupt_prior_transcript_is_archived_then_replaced_by_retranscription(self):
        session=self.session()
        corrupt=b'{unfinished prior transcript'
        (session.path/'录像.whisper.json').write_bytes(corrupt)
        (session.path/'录像.mp4').write_bytes(b'existing synthetic video')
        options=dict(provider='qwen',region='beijing',model='synthetic')
        segments=[{'start':0,'end':1,'text':'Recovered transcript'}]
        with patch.object(session,'adopt_recording',side_effect=lambda:session.update(media={'duration':12},processing_source='raw.mkv')), \
             patch.object(recorder,'run',side_effect=lambda args,log:Path(args[-1]).write_bytes(b'synthetic media fixture')), \
             patch.object(recorder,'probe',return_value={'duration':12}), patch.object(recorder,'microphone_is_silent',return_value=False), \
             patch('transcription_runtime.profile',return_value=options),patch('secret_store.load_key',return_value='synthetic'), \
             patch('qwen_transcription.transcribe',return_value=segments) as transcribe:
            session.process(transcription_settings=self.cfg)
        transcribe.assert_called_once()
        backups=list((session.path/'转写版本').glob('*/录像.whisper.json'))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_bytes(),corrupt)
        self.assertEqual(recorder.read(session.path/'录像.whisper.json')['segments'],segments)
        self.assertEqual(session.meta['transcription_state'],'ready')

    def test_picture_watch_names_lost_frames_and_a_picture_that_stays_black(self):
        import base64
        now=SimpleNamespace(value=0.)
        frames=SimpleNamespace(value=(0,0));pixel=SimpleNamespace(value=0)
        def send(name,data=None):
            if name=='GetStats':return SimpleNamespace(output_skipped_frames=frames.value[0],render_skipped_frames=0,output_total_frames=frames.value[1])
            if name=='GetCurrentProgramScene':return SimpleNamespace(scene_name='synthetic scene')
            bmp=b'BM'+bytes(8)+(54).to_bytes(4,'little')+bytes(40)+bytes([pixel.value])*(32*18*3)
            return SimpleNamespace(image_data='data:image/bmp;base64,'+base64.b64encode(bmp).decode())
        client=SimpleNamespace(send=send)
        watch=recorder.PictureWatch(clock=lambda:now.value)
        self.assertEqual(watch.observe(client),[])
        now.value=5;frames.value=(3,150)
        self.assertEqual(watch.observe(client),[])  # a loading screen, and 2% of the frames
        now.value=10;frames.value=(32,300)
        self.assertEqual(watch.observe(client),['画面正在丢帧'])
        now.value=15;frames.value=(32,450)
        self.assertEqual(watch.observe(client),['画面持续全黑'])
        now.value=20;frames.value=(32,600);pixel.value=90
        self.assertEqual(watch.observe(client),[])

    def test_video_time_falling_behind_keeps_inputs_and_the_pairing_of_both_clocks(self):
        session=self.session()
        capture=MagicMock()
        session._input_capture=capture
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=0),100,100.02))
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=5000),105,105.02))
        # The game stalled and OBS dropped a second of frames.
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=6000),106.99,107.01))
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=11000),112,112.02))
        capture.stop.assert_not_called()
        self.assertIs(session._input_capture,capture)
        self.assertTrue(session._input_clock_continuous)
        # What the capture says is wrong right now is kept for the recording screen.
        self.assertEqual(session.input_notices,[])
        capture.health.return_value=dict(state='recording',error=None,notices=['pad_unopened'])
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=12000),113,113.02))
        self.assertEqual(session.input_notices,['pad_unopened'])
        data=recorder.read(session.path/'input-clock.json')
        self.assertEqual(data['columns'],['system_seconds','video_seconds','uncertainty_seconds'])
        self.assertEqual([row[:2] for row in data['samples']],[[0,0],[5,5],[6.99,6],[12,11],[13,12]])

    def test_obs_query_jitter_is_tolerated_without_moving_original_clock_anchor(self):
        session=self.session()
        capture=MagicMock()
        session._input_capture=capture
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=0),100,100.1))
        # The actual OBS sample could have happened anywhere during this reply.
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=5100),105,105.8))
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=9950),110,110.1))
        self.assertEqual(session._input_clock_anchor,(100.05,0,.04999999999999716))
        capture.stop.assert_not_called()

    def test_one_reply_without_a_video_time_is_skipped(self):
        session=self.session()
        capture=MagicMock()
        session._input_capture=capture
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=4000),100,100.02))
        self.assertTrue(session.observe_input_clock(SimpleNamespace(output_duration=float('nan')),105,105.02))
        capture.stop.assert_not_called()
        self.assertEqual(len(recorder.read(session.path/'input-clock.json')['samples']),1)

    def test_recording_that_ends_badly_keeps_every_input_collected(self):
        from input_capture import InputRecorder
        session=self.session(media={'duration':12})
        clock=SimpleNamespace(value=100.)
        source=MagicMock()
        capture=InputRecorder(session.path,lambda:source,clock=lambda:clock.value,flush_interval=60)
        session._input_capture=capture
        session.observe_input_clock(SimpleNamespace(output_duration=0),100,100)
        capture.start(origin=100)
        self.addCleanup(capture.stop)
        capture.feed(dict(type='focus',timestamp=100,foreground=True))
        for seconds,code,down in [(1,'A',True),(2,'A',False),(6,'B',True),(11,'C',True),(13,'C',False)]:
            clock.value=100+seconds
            capture.feed(dict(type='button',device='keyboard',code=code,down=down,timestamp=clock.value,foreground=True))
        session.observe_input_clock(SimpleNamespace(output_duration=7000),107,107)
        clock.value=114
        session.finish_inputs(interrupted=True,error='与录制引擎的连接中断，操作采集已停止。')
        data=recorder.read(session.path/'input-events.json')
        # The engine last answered at 7 s; what was pressed after that is still what happened.
        self.assertEqual([(i['code'],i['start'],i['end']) for i in data['intervals']],[('A',1,2),('B',6,14),('C',11,13)])
        self.assertEqual(data['duration'],14)
        self.assertFalse((session.path/'input-events.revocation.json').exists())
        source.stop.assert_called_once()

    def test_record_whose_last_write_never_landed_is_rebuilt_from_its_log_when_the_video_is_prepared(self):
        from input_capture import InputRecorder
        session=self.session(media={'duration':3},input_state='failed')
        clock=SimpleNamespace(value=100.)
        capture=InputRecorder(session.path,lambda:MagicMock(),clock=lambda:clock.value,flush_interval=60)
        capture.start(origin=100)
        for seconds,down in ((1,True),(2,False)):
            clock.value=100+seconds
            capture.feed(dict(type='button',device='keyboard',code='A',down=down,timestamp=clock.value))
        capture._flush()  # what is on disk when the final write is refused: the log and a pointer to it
        self.assertEqual(recorder.read(session.path/'input-events.json')['intervals'],[])
        (session.path/'录像.mp4').write_bytes(b'synthetic published media')
        with patch.object(recorder,'probe',return_value={'duration':3}):session.prepare_video()
        data=recorder.read(session.path/'input-events.json')
        self.assertEqual([(i['code'],i['start'],i['end']) for i in data['intervals']],[('A',1,2)])
        self.assertEqual((data['state'],session.meta['input_state']),('interrupted','interrupted'))
        capture.stop()

    def test_restart_keeps_what_was_saved_and_preserves_completed_capture(self):
        session=self.session()
        recorder.write(session.path/'input-events.json',dict(version=1,state='recording',duration=5,timebase='video_seconds',
            intervals=[dict(id='a',device='keyboard',code='A',kind='button',start=2,end=4)],gaps=[]))
        session.finish_inputs(5,interrupted=True)
        data=recorder.read(session.path/'input-events.json')
        self.assertEqual((data['state'],data['intervals'][0]['end']),('interrupted',4))
        self.assertFalse((session.path/'input-events.revocation.json').exists())
        # A later transcription interruption is unrelated to already finalized input.
        data['state']='complete'
        recorder.write(session.path/'input-events.json',data)
        before=(session.path/'input-events.json').read_bytes()
        session.update(state='转写中')
        session.finish_inputs(interrupted=True,error='transcription interrupted')
        self.assertEqual((session.path/'input-events.json').read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
