"""Encoder selection and single-start guarantees with a synthetic OBS endpoint."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import portable_config
import recorder


class RecordingEncoderTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.cfg = dict(vault=str(self.root), game='Synthetic', encoder='nvenc', record_inputs=False)
        self.ws = MagicMock()
        self.ws.get_record_status.return_value.output_active = False
        self.ws.get_stream_status.return_value.output_active = False
        self.ws.get_scene_collection_list.return_value.current_scene_collection_name = 'Experience'
        self.profiles = SimpleNamespace(current_profile_name='Experience',
                                        profiles=['Experience', recorder.SOFTWARE_PROFILE, recorder.NVENC_PROFILE])
        self.ws.get_profile_list.return_value = self.profiles
        self.ws.set_current_profile.side_effect = lambda name: setattr(self.profiles, 'current_profile_name', name)
        self.ws.get_profile_parameter.return_value.parameter_value = recorder.NVENC_ENCODER
        self.starts = []

    def start(self, failure=None):
        def prepare(ws, cfg, test_file, mark, *, profile=recorder.SOFTWARE_PROFILE):
            recorder.ensure_idle(ws, profile)

        def begin():
            self.starts.append(self.profiles.current_profile_name)
            if failure and len(self.starts) == 1:
                failure()
            self.ws.get_record_status.return_value.output_active = True

        self.ws.start_record.side_effect = begin
        with patch.object(recorder, 'client', return_value=self.ws), \
             patch.object(recorder, '_nvenc_supported', return_value=True), \
             patch.object(recorder, 'configure_scene', side_effect=prepare), \
             patch.object(recorder.shutil, 'disk_usage', return_value=SimpleNamespace(free=10*1024**3)), \
             patch.object(recorder.Session, 'ensure_microphone_monitor'):
            return recorder.Session.start(self.cfg)

    def test_upgrade_keeps_software(self):
        """触发路径：旧版本 → 原地升级 → 首次打开 → 已有软件配置 → 硬件选项缺失或旧参数被覆盖。"""
        (self.root / 'portable.json').write_text('{}')
        portable_config._initialize_locked(self.root, 'same-machine')
        profiles = self.root / 'tools/obs/config/obs-studio/basic/profiles'
        old = profiles / 'Experience/recordEncoder.json'
        portable_config._write(old, {'crf': 19})
        portable_config.initialize(self.root, 'same-machine')
        self.assertEqual(portable_config._read(old), {'crf': 19})
        hardware = profiles / recorder.NVENC_PROFILE
        self.assertIn('RecEncoder=' + recorder.NVENC_ENCODER, (hardware / 'basic.ini').read_text(encoding='utf8'))
        self.assertEqual(portable_config._read(hardware / 'recordEncoder.json')['cqp'], 23)
        for name in (recorder.NVENC_PROFILE, recorder.SOFTWARE_PROFILE):
            ini = (profiles / name / 'basic.ini').read_text(encoding='utf8')
            self.assertIn('RecFormat2=hybrid_mp4', ini)
            self.assertIn('RecTracks=3', ini)
            self.assertEqual(portable_config._read(profiles / name / 'recordEncoder.json')['keyint_sec'], 2)

    def test_default_hardware(self):
        """触发路径：用户 → 首次录制 → 未选编码方式 → 硬件可用 → 仍然启用软件编码。"""
        self.cfg.pop('encoder')
        session = self.start()
        self.assertEqual(self.starts, [recorder.NVENC_PROFILE])
        self.assertEqual(session.meta['recording_format'], 'hybrid_mp4')
        self.assertEqual(session.meta['encoder'], 'nvenc')

    def test_driver_probe(self):
        """触发路径：操作系统 → 显卡驱动 → 检测硬件 → 仅其他编码可用或驱动无响应 → 误用 NVENC H.264。"""
        report = b'[general]\nnvenc_supported=true\r\n[h264]\r\ncodec_supported=0\r\n[hevc]\ncodec_supported=1'
        with patch.object(recorder.subprocess, 'run') as probe:
            probe.return_value = SimpleNamespace(returncode=0, stdout=report)
            self.assertFalse(recorder._nvenc_supported())
            probe.return_value.stdout = report.replace(b'supported=0', b'supported=1')
            self.assertTrue(recorder._nvenc_supported())
            probe.side_effect = recorder.subprocess.TimeoutExpired('probe', 5)
            self.assertFalse(recorder._nvenc_supported())

    def test_missing_profile(self):
        """触发路径：用户 → 开始录制 → 优先硬件 → 正在运行的旧 OBS 没有硬件配置 → 开录失败。"""
        self.profiles.profiles = ['Experience', recorder.SOFTWARE_PROFILE]
        session = self.start()
        self.assertEqual(self.starts, [recorder.SOFTWARE_PROFILE])
        self.assertEqual(session.meta['settings']['encoder'], 'nvenc')
        self.assertEqual(session.meta['encoder'], 'x264')

    def test_rejected_start(self):
        """触发路径：操作系统 → 驱动资源不足 → OBS 明确拒绝启动 → 尚未写出录像 → 本场无法保存。"""
        def reject():
            raise recorder.OBSSDKRequestError('StartRecord', 701, 'synthetic rejection')
        session = self.start(reject)
        self.assertEqual(self.starts, [recorder.NVENC_PROFILE, recorder.SOFTWARE_PROFILE])
        self.assertEqual(session.meta['encoder'], 'x264')
        self.assertEqual(self.cfg['encoder'], 'nvenc')
        directories = [args[1]['recordDirectory'] for args, _ in self.ws.send.call_args_list
                       if args[0] == 'SetRecordDirectory']
        self.assertEqual(directories, [str(session.path)] * 2)

    def test_uncertain_start(self):
        """触发路径：操作系统 → 开录时连接异常 → OBS 回执丢失或已有输出 → 再次开录 → 重复录像。"""
        for case in ('timeout', 'active', 'mkv', 'mp4'):
            with self.subTest(case=case):
                self.starts.clear()
                self.ws.get_record_status.return_value.output_active = False
                def fail():
                    if case == 'timeout':
                        raise TimeoutError()
                    if case == 'active':
                        self.ws.get_record_status.return_value.output_active = True
                    if case in ('mkv', 'mp4'):
                        path = self.ws.send.call_args.args[1]['recordDirectory']
                        (Path(path) / ('synthetic.' + case)).touch()
                    raise recorder.OBSSDKRequestError('StartRecord', 701, 'synthetic')
                with self.assertRaises((TimeoutError, recorder.OBSSDKRequestError)):
                    self.start(fail)
                self.assertEqual(self.starts, [recorder.NVENC_PROFILE])
