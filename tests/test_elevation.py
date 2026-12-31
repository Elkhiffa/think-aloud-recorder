import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app_paths import ELEVATED, NORMAL_LEVEL, open_externally
import portable_entry
from portable_entry import ELEVATION_TRIED, restart_elevated, warn_normal_level


class RestartElevatedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'app'
        self.root.mkdir()
        (self.root.parent / 'Think Aloud.exe').write_bytes(b'MZ')
        patcher = patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(ELEVATED, None)
        os.environ.pop(NORMAL_LEVEL, None)

    def test_normal_start_asks_once_through_uac_and_hands_over(self):
        # 路径 1：从资源管理器打开安装版 → 普通权限 → 通过 UAC 以管理员身份重开启动器，本进程退出。
        shell32 = Mock(IsUserAnAdmin=Mock(return_value=0), ShellExecuteW=Mock(return_value=42))
        self.assertTrue(restart_elevated(self.root, shell32))
        args = shell32.ShellExecuteW.call_args.args
        self.assertEqual((args[1], args[2], args[3]), ('runas', str(self.root.parent / 'Think Aloud.exe'), ELEVATION_TRIED))
        self.assertNotIn(ELEVATED, os.environ)
        self.assertNotIn(NORMAL_LEVEL, os.environ)

    def test_restarted_instance_without_rights_never_restarts_again(self):
        # 路径 1：公司电脑关闭了 UAC，文件管理器没有管理员权限 → runas 报成功但重开的实例仍是普通权限 → 不再重开，否则无限循环。
        shell32 = Mock(IsUserAnAdmin=Mock(return_value=0), ShellExecuteW=Mock(return_value=42))
        self.assertFalse(restart_elevated(self.root, shell32, tried=True))
        shell32.ShellExecuteW.assert_not_called()
        self.assertEqual(os.environ[NORMAL_LEVEL], '1')
        self.assertNotIn(ELEVATED, os.environ)

    def test_launcher_argument_reaches_the_check_and_not_the_app(self):
        # 路径 1：重开的启动器带着标记 → main 认出来，并从参数里去掉，界面照常启动。
        argv = ['Think Aloud.exe', ELEVATION_TRIED]
        with patch.object(portable_entry.sys, 'argv', argv), patch.object(portable_entry.os, 'chdir'), \
                patch.object(portable_entry, 'restart_elevated', return_value=True) as restart:
            self.assertEqual(portable_entry.main(), 0)
        self.assertTrue(restart.call_args.kwargs['tried'])
        self.assertEqual(argv, ['Think Aloud.exe'])

    def test_warning_appears_once_only_at_the_normal_level(self):
        # 路径 1：普通权限打开后，界面加载完弹一次提醒；页面重新加载不再弹，管理员身份不弹。
        show = Mock()
        warn_normal_level(show)
        show.assert_not_called()
        os.environ[NORMAL_LEVEL] = '1'
        warn_normal_level(show)
        warn_normal_level(show)
        show.assert_called_once()
        self.assertIn('以管理员身份运行', show.call_args.args[0])

    def test_declined_prompt_keeps_running_at_the_normal_level(self):
        # 路径 1：用户在 UAC 里点“否”（ShellExecute 返回 5）→ 照常以普通权限运行。
        shell32 = Mock(IsUserAnAdmin=Mock(return_value=0), ShellExecuteW=Mock(return_value=5))
        self.assertFalse(restart_elevated(self.root, shell32))
        self.assertNotIn(ELEVATED, os.environ)
        self.assertEqual(os.environ[NORMAL_LEVEL], '1')

    def test_elevated_instance_runs_and_marks_itself(self):
        # 路径 1：UAC 重开的那个实例：不再重开，并标记为管理员身份。
        shell32 = Mock(IsUserAnAdmin=Mock(return_value=1))
        self.assertFalse(restart_elevated(self.root, shell32))
        shell32.ShellExecuteW.assert_not_called()
        self.assertEqual(os.environ[ELEVATED], '1')
        self.assertNotIn(NORMAL_LEVEL, os.environ)

    def test_source_checkout_without_launcher_is_left_alone(self):
        (self.root.parent / 'Think Aloud.exe').unlink()
        shell32 = Mock(IsUserAnAdmin=Mock(return_value=0))
        self.assertFalse(restart_elevated(self.root, shell32))
        shell32.ShellExecuteW.assert_not_called()
        self.assertNotIn(NORMAL_LEVEL, os.environ)


class OpenExternallyTests(unittest.TestCase):
    def test_elevated_recorder_opens_through_the_shell(self):
        # 路径 1：以管理员身份运行时点“百炼控制台”等 → 浏览器由外壳以普通权限打开，不继承管理员身份。
        fallback = Mock()
        with patch.dict(os.environ, {ELEVATED: '1'}), patch('subprocess.Popen') as popen:
            self.assertTrue(open_externally('https://example.invalid/', fallback))
        popen.assert_called_once_with(['explorer.exe', 'https://example.invalid/'])
        fallback.assert_not_called()

    def test_normal_level_keeps_the_usual_opener(self):
        fallback = Mock(return_value=True)
        with patch.dict(os.environ, {}, clear=False), patch('subprocess.Popen') as popen:
            os.environ.pop(ELEVATED, None)
            self.assertTrue(open_externally('D:/synthetic-only/folder', fallback))
        fallback.assert_called_once_with('D:/synthetic-only/folder')
        popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
