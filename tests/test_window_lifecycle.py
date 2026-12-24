"""Window lifecycle units; native last-window exit is tested separately on Windows."""
import threading
import unittest
from unittest.mock import Mock
from types import SimpleNamespace
from window_manager import WindowManager


class Event:
    def __iadd__(self, handler):
        self.handler = handler
        return self


class LifecycleTests(unittest.TestCase):
    def test_review_starts_wide_enough_for_video_and_caps_to_monitor_work_area(self):
        large=SimpleNamespace(x=0,y=0,width=1920,height=1080,frame=SimpleNamespace(Width=1920,Height=1040))
        small=SimpleNamespace(x=-1280,y=0,width=1280,height=720,frame=SimpleNamespace(Width=1280,Height=680))
        manager=WindowManager(Mock(),SimpleNamespace(screens=[large,small]))
        manager.main=SimpleNamespace(x=100,y=100)
        self.assertEqual(manager._review_window_options(),dict(width=1728,height=956,screen=large))
        manager.main.x=-1000
        self.assertEqual(manager._review_window_options(),dict(width=1152,height=616,screen=small))

    def test_review_monitor_lookup_failure_does_not_prevent_opening(self):
        manager=WindowManager(Mock(),SimpleNamespace(screens=[]))
        self.assertEqual(manager._review_window_options(),dict(width=1720,height=1000))

    def test_review_on_ultrawide_monitor_uses_its_work_area(self):
        screen=SimpleNamespace(x=0,y=0,width=3440,height=1440,frame=SimpleNamespace(Width=3440,Height=1400))
        manager=WindowManager(Mock(),SimpleNamespace(screens=[screen]))
        options=manager._review_window_options()
        self.assertEqual((options['width'],options['height']),(3096,1288))
        self.assertLess(options['width'],screen.frame.Width)
        self.assertLess(options['height'],screen.frame.Height)

    def test_review_accepts_pywebviews_lazy_screen_list(self):
        # The real webview.screens is a Proxy, not a list or tuple.
        from proxy_tools import Proxy
        screen=SimpleNamespace(x=0,y=0,width=3440,height=1440,frame=SimpleNamespace(Width=3440,Height=1400))
        manager=WindowManager(Mock(),SimpleNamespace(screens=Proxy(lambda:[screen])))
        self.assertEqual(manager._review_window_options(),dict(width=3096,height=1288,screen=screen))

    def test_closed_main_position_does_not_discard_available_monitor(self):
        class ClosedWindow:
            @property
            def x(self):
                raise TypeError('native window no longer exists')
        screen=SimpleNamespace(x=0,y=0,width=3440,height=1440,frame=None)
        manager=WindowManager(Mock(),SimpleNamespace(screens=[screen]))
        manager.main=ClosedWindow()
        self.assertEqual(manager._review_window_options(),dict(width=3096,height=1324,screen=screen))

    def setup_manager(self):
        service, window = Mock(), Mock()
        window.events.closing = Event()
        window.events.closed = Event()
        manager = WindowManager(service, Mock())
        manager.bind_main(window)
        return manager, service, window

    def test_idle_main_closes_without_closing_other_windows(self):
        manager, service, window = self.setup_manager()
        service.close_allowed.return_value = True
        other = Mock()
        manager._viewers['review'] = other
        self.assertTrue(manager.close_main())
        other.destroy.assert_not_called()
        window.minimize.assert_not_called()

    def test_busy_close_waits_for_saving_then_closes_never_minimizes(self):
        manager, service, window = self.setup_manager()
        service.close_allowed.return_value = False
        service.close_reason.return_value = 'Synthetic recording'
        entered, release, destroyed = threading.Event(), threading.Event(), threading.Event()
        service.finish_for_close.side_effect = lambda: (entered.set(), release.wait(2))
        window.create_confirmation_dialog.return_value = True
        window.destroy.side_effect = destroyed.set
        try:
            self.assertFalse(manager.close_main())
            self.assertTrue(entered.wait(1))
            window.destroy.assert_not_called()
            self.assertFalse(manager.close_main())
            window.create_confirmation_dialog.assert_called_once()
            release.set()
            self.assertTrue(destroyed.wait(1))
            window.minimize.assert_not_called()
        finally:
            release.set()

    def test_cancel_keeps_work_and_window(self):
        manager, service, window = self.setup_manager()
        window.create_confirmation_dialog.return_value = False
        manager._confirm_close()
        window.destroy.assert_not_called()
        service.finish_for_close.assert_not_called()

    def test_closed_main_cleans_engine_once_while_review_windows_remain(self):
        manager, service, window = self.setup_manager()
        other = Mock()
        manager._viewers['review'] = other
        completed = threading.Event()
        service.shutdown.side_effect = completed.set
        window.events.closed.handler()
        self.assertTrue(completed.wait(1))
        window.events.closed.handler()
        manager._shutdown_thread.join(1)
        service.shutdown.assert_called_once_with()
        self.assertFalse(manager._shutdown_thread.daemon)
        other.destroy.assert_not_called()

    def test_rejected_main_close_does_not_schedule_engine_cleanup(self):
        manager, service, window = self.setup_manager()
        service.close_allowed.return_value = False
        window.create_confirmation_dialog.return_value = False
        self.assertFalse(manager.close_main())
        self.assertIsNone(manager._shutdown_thread)
        service.shutdown.assert_not_called()

    def test_update_close_requires_native_commit_and_closes_reviews_before_main(self):
        manager,service,window=self.setup_manager()
        other=Mock()
        manager._viewers['review']=other
        service.update_close_ready.return_value=False
        with self.assertRaisesRegex(RuntimeError,'安全退出'):manager.close_for_update(timeout=.02)
        other.destroy.assert_not_called()
        service.update_close_ready.return_value=True
        calls=[]
        def review_closed():
            calls.append('review')
            manager._viewers.pop('review')
        other.destroy.side_effect=review_closed
        window.destroy.side_effect=lambda:(calls.append('main'),window.events.closed.handler())
        manager.close_for_update(timeout=.2)
        self.assertEqual(calls,['review','main'])
        self.assertEqual(manager.review_count(),0)

    def test_unclosed_review_keeps_main_available_for_update_error(self):
        manager,service,window=self.setup_manager()
        service.update_close_ready.return_value=True
        manager._viewers['review']=Mock()
        with self.assertRaisesRegex(RuntimeError,'回看窗口尚未关闭'):manager.close_for_update(timeout=.01)
        window.destroy.assert_not_called()
        self.assertFalse(manager._updating)

    def test_manual_close_during_update_preparation_does_not_spawn_normal_exit(self):
        manager,service,window=self.setup_manager()
        service.update_in_progress.return_value=True
        service.close_allowed.return_value=False
        self.assertFalse(manager.close_main())
        window.create_confirmation_dialog.assert_not_called()
        service.finish_for_close.assert_not_called()

    def test_helper_ready_does_not_allow_manual_main_close_while_viewers_remain(self):
        manager,service,window=self.setup_manager()
        service.update_in_progress.return_value=True
        service.update_close_ready.return_value=True
        service.close_allowed.return_value=True
        viewer=Mock()
        manager._viewers['review']=viewer
        viewer.destroy.side_effect=lambda:self.assertFalse(manager.close_main())
        with self.assertRaisesRegex(RuntimeError,'回看窗口尚未关闭'):
            manager.close_for_update(timeout=.01)
        window.destroy.assert_not_called()
        service.close_allowed.assert_not_called()
        self.assertFalse(manager._update_main_closing)
        self.assertFalse(manager.close_main())


class DeskWindowTests(unittest.TestCase):
    """触发路径：主窗口点「场次库」「洞察」；场次库里点判断上的「洞察：…」链接；主窗口切换或删除游戏。"""
    def setUp(self):
        from pathlib import Path
        from unittest.mock import patch
        self.windows = []

        def create_window(title, **options):
            window = Mock(title=title, options=options, uid='w%d' % len(self.windows))
            window.events.loaded, window.events.closed = Event(), Event()
            self.windows.append(window)
            return window

        def desk(service, vault, root, tab):
            return Mock(vault=Path(vault).resolve(), tab=tab, _error=None, **{'_ready.wait.return_value': True})
        self.manager = WindowManager(Mock(root=Path('C:/app')), SimpleNamespace(screens=[], create_window=create_window))
        for target, value in (('desk_runtime.DeskAPI', desk), ('window_chrome.WindowChrome', Mock)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_sessions_and_insight_open_one_window_each_and_a_second_click_brings_it_forward(self):
        self.manager.open_desk('D:/库/燕云十六声', 'sessions')
        self.manager.open_desk('D:/库/燕云十六声', 'insight')
        self.manager.open_desk('D:/库/燕云十六声', 'sessions')
        self.assertEqual([w.title for w in self.windows], ['燕云十六声 · 场次库', '燕云十六声 · 洞察'])
        sessions, insight = self.windows
        self.assertTrue(sessions.options['url'].endswith('/ui/desk.html'))
        self.assertTrue(insight.options['url'].endswith('/ui/desk-insight.html'))
        self.assertEqual((sessions.options['width'], sessions.options['height']), (1280, 800), 'the library opens smaller than review')
        self.assertEqual(sessions.options['min_size'], (1040, 600))
        self.assertEqual(insight.options['min_size'], (900, 600))
        self.assertEqual(self.manager.review_count(), 2, 'the update flow closes both like reviews')

    def test_a_judgment_link_selects_its_evidence_in_the_insight_window(self):
        self.manager.open_desk('D:/库/燕云十六声', 'insight', ('s1', 'i1', 'TA-01'))
        api = self.manager._desks['insight'][1]
        self.assertEqual(api.focus, ('s1', 'i1', 'TA-01'), 'the page takes it once its library is read, even after a reload')
        self.windows[0].evaluate_js.assert_called_once_with('window.insightBridge&&window.insightBridge.pull()')

    def test_both_windows_follow_the_game_and_close_with_the_last_one(self):
        self.manager.open_desk('D:/库/燕云十六声', 'sessions')
        self.manager.open_desk('D:/库/燕云十六声', 'insight')
        self.manager.desk_follow('D:/库/另一个游戏')
        for window, word in zip(self.windows, ('场次库', '洞察')):
            window.set_title.assert_called_once_with('另一个游戏 · ' + word)
            window.evaluate_js.assert_called_once_with('location.reload()')
        self.manager.desk_follow(None)
        for window in self.windows:
            window.destroy.assert_called_once()
        for window in self.windows:
            window.events.closed.handler()
        self.assertEqual(self.manager._desks, {})


class LocateReviewTests(unittest.TestCase):
    """触发路径：1 → 设计师逐行核对导出表，每行在场次库里 Ctrl+G 粘贴定位码或开着跟随剪贴板 → 每行都开一扇新回看 → 核对几十行叠出几十扇窗。"""
    def setUp(self):
        from pathlib import Path
        from unittest.mock import patch
        self.windows = []

        def create_window(title, **options):
            window = Mock(title=title, uid='r%d' % len(self.windows))
            window.events.loaded, window.events.closed = Event(), Event()
            self.windows.append(window)
            return window

        def prepare_window(root, session, at, focus):
            page = Mock()
            page.as_uri.return_value = 'file:///review.html'
            return page, {'title': '游戏', 'id': session.path.name}
        self.manager = WindowManager(Mock(root=Path('C:/app')), SimpleNamespace(screens=[], create_window=create_window))
        api = lambda *args: Mock(_error=None, **{'_ready.wait.return_value': True})
        for target, value in (('review_runtime.ReviewAPI', api), ('review_runtime.prepare_window', prepare_window),
                              ('window_chrome.WindowChrome', Mock)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.session = lambda name: SimpleNamespace(path=Path('D:/库/场次') / name)

    def test_locate_keeps_one_review_window_and_other_entries_keep_their_own(self):
        self.manager.open_review(self.session('s1'), 40.0, None, locate=True)
        self.manager.open_review(self.session('s1'), 1118.5, None, locate=True)
        first = self.windows[0]
        self.assertEqual(len(self.windows), 1, 'the same session seeks in place')
        first.evaluate_js.assert_called_once_with('window.reviewSeek&&window.reviewSeek(1118.5)')
        self.manager.open_review(self.session('s2'), 12.0, None, locate=True)
        first.destroy.assert_called_once()
        first.events.closed.handler()
        self.assertEqual(len(self.windows), 2)
        self.assertIs(self.manager._located[0], self.windows[1], 'another session replaces the window')
        self.manager.open_review(self.session('s2'), 30.0, dict(tab='events', event='e1'))
        self.assertEqual(len(self.windows), 3, 'a problem row in the library still opens its own review')
        self.windows[1].destroy.assert_not_called()
        self.windows[1].events.closed.handler()
        self.assertIsNone(self.manager._located)
        self.manager.open_review(self.session('s2'), 5.0, None, locate=True)
        self.assertEqual(len(self.windows), 4, 'after the user closes it, the next code opens a fresh one')


if __name__ == '__main__':
    unittest.main()
