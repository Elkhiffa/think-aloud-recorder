import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from desk_runtime import ClipboardFollower, DeskAPI


class DeskOpenReviewTests(unittest.TestCase):
    def desk(self):
        desk = object.__new__(DeskAPI)
        desk._service = MagicMock()
        desk._service.review_at.return_value = {'ok': True, 'data': {'ready': True}}
        desk._insight = MagicMock()
        return desk

    def test_desk_rows_open_review_on_their_tab(self):
        """触发路径：资料库详情里点问题（进「问题」）或体验事件（进「体验事件」并展开）；洞察卡片仍只带时间。"""
        desk = self.desk()
        self.assertTrue(desk.open_review('s1', 30.5, 'events', 'e2')['ok'])
        desk._service.review_at.assert_called_once_with('s1', 30.5, dict(tab='events', event='e2'))
        desk.open_review('s1', 12, 'problems', '')
        self.assertEqual(desk._service.review_at.call_args.args[2], dict(tab='problems', event=''))
        desk.open_review('s1', 5)
        desk._insight.open_review.assert_called_once_with('s1', 5)

    def test_invalid_tab_or_time_never_opens_a_window(self):
        desk = self.desk()
        for args in (('s1', 1, 'inputs', ''), ('s1', 1, 'events', None), ('s1', -1, 'events', 'e1'),
                     ('s1', float('nan'), 'problems', ''), ('s1', '3', 'problems', ''), ('s1', 1, 'events', 'x' * 201)):
            self.assertFalse(desk.open_review(*args)['ok'], args)
        desk._service.review_at.assert_not_called()


class DeskInsightLinkTests(unittest.TestCase):
    def desk(self, folder):
        desk = object.__new__(DeskAPI)
        desk._service = MagicMock()
        desk.vault, desk._root = Path(folder), Path(folder)
        return desk

    def test_a_judgment_links_only_to_issues_that_still_cite_this_result(self):
        """触发路径：场次库详情读取一场的整理结果，每条判断旁边列出洞察里仍然引用它的议题。"""
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder)
            issue = lambda ident, title: dict(id=ident, title=title, status='confirmed', description='')
            (vault / 'issues.json').write_text(json.dumps(dict(version=1, issues=[issue('TA-01', '目标明确仍有摩擦'), issue('TA-02', '退层')])), encoding='utf-8')
            link = lambda issue_id, instance, digest='d1', session='s1', role='support': dict(
                issue=issue_id, session_id=session, instance_id=instance, result_sha256=digest, role=role)
            (vault / 'issue-links.json').write_text(json.dumps(dict(version=1, links=[
                link('TA-01', 'i1'), link('TA-02', 'i1', role='counter'), link('TA-01', 'i2', digest='old'),
                link('TA-01', 'i3', session='s2'), link('TA-09', 'i1')])), encoding='utf-8')
            result = dict(session_id='s1', instances=[dict(id='i1'), dict(id='i2')])
            self.assertEqual(self.desk(folder)._instance_issues(result, 'd1'), {'i1': [
                dict(id='TA-01', title='目标明确仍有摩擦', role='support'), dict(id='TA-02', title='退层', role='counter')]})

    def test_a_library_without_insight_work_shows_no_links(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.desk(folder)._instance_issues(dict(session_id='s1', instances=[dict(id='i1')]), 'd1'), {})

    def test_the_link_opens_insight_through_the_service(self):
        """触发路径：场次库里点判断上的「洞察：…」链接。"""
        with tempfile.TemporaryDirectory() as folder:
            desk = self.desk(folder)
            desk.show_in_insight('s1', 'i1', 'TA-01')
            desk._service.show_in_insight.assert_called_once_with('s1', 'i1', 'TA-01')
            self.assertEqual(desk.take_focus(), {'ok': True, 'data': None})
            desk.focus = ('s1', 'i1', 'TA-01')
            self.assertEqual(desk.take_focus(), {'ok': True, 'data': ['s1', 'i1', 'TA-01']})
            self.assertEqual(desk.take_focus()['data'], None, 'taken once')


class DeskLocateTests(unittest.TestCase):
    def desk(self, duration=3600):
        desk = object.__new__(DeskAPI)
        desk._service = MagicMock()
        desk._service.review_at.return_value = {'ok': True, 'data': {'ready': True}}
        sessions = {'20261015-232744-822945': SimpleNamespace(meta=dict(media=dict(duration=duration)))}
        def session(ident):
            if ident not in sessions:
                raise ValueError('场次不存在、编号重复或不属于当前资料库。')
            return sessions[ident]
        desk._service._session.side_effect = session
        return desk

    def test_a_pasted_code_opens_review_at_its_moment(self):
        """触发路径：1 → 设计师在场次库按 Ctrl+G 粘贴草稿表“核对”格的定位码回车 → 打开那一场回看并跳到那一秒。"""
        desk = self.desk()
        self.assertTrue(desk.locate(' "TA:20261015-232744-822945@1118.5"\n')['ok'])
        desk._service.review_at.assert_called_once_with('20261015-232744-822945', 1118.5, locate=True)

    def test_a_code_that_cannot_open_says_why_and_opens_nothing(self):
        """触发路径：1 → 粘贴了别的游戏的码、写错的码或超出时长的码 → 不说清原因，设计师不知道该切游戏还是表写错了。"""
        desk = self.desk(duration=600)
        for code, reason in (('TA:other-game@10', '当前游戏的资料库里没有场次 other-game'), ('hello', '这不是定位码'),
                             ('TA:20261015-232744-822945@1118', '超出了这一场的长度（10 分 0 秒）')):
            response = desk.locate(code)
            self.assertFalse(response['ok'], code)
            self.assertIn(reason, response['error'])
        desk._service.review_at.assert_not_called()

    def test_ctrl_g_prefill_hands_over_only_a_code(self):
        """触发路径：1 → 按 Ctrl+G 时剪贴板里是别的内容（聊天记录、密码等）→ 不能把它交给页面。"""
        desk = self.desk()
        for text, expected in (('TA:s1@3', 'TA:s1@3'), ('一段私人聊天', None), (None, None)):
            desk._read_clipboard = lambda last=None, text=text: (1, text)
            self.assertEqual(desk.clipboard_code(), {'ok': True, 'data': expected})


class ClipboardFollowerTests(unittest.TestCase):
    def test_follow_opens_each_newly_copied_code_once_and_ignores_other_text(self):
        """触发路径：1 → 打开跟随剪贴板后在 POPO 表里逐格复制定位码 → 每个新码跳一次，重复的码和别的文字不跳。"""
        clipboard = [0, 'TA:s1@1']  # sequence, text
        reader = lambda last=None: (clipboard[0], None if clipboard[0] == last else clipboard[1])
        opened, done = [], threading.Event()
        def jump(code):
            opened.append(code)
            if code == 'TA:s1@9':
                done.set()
            return {'ok': code != 'TA:gone@2', 'error': '' if code != 'TA:gone@2' else '当前游戏的资料库里没有场次 gone。'}
        follower = ClipboardFollower(jump, reader, interval=.01)
        self.assertFalse(follower.state()['on'], 'off until turned on')
        follower.start()
        self.addCleanup(follower.stop)
        for text in ('TA:s1@5', 'TA:s1@5', '别的文字', 'TA:gone@2', 'TA:s1@9'):
            clipboard[:] = [clipboard[0] + 1, text]
            time.sleep(.08)
        self.assertTrue(done.wait(2))
        self.assertEqual(opened, ['TA:s1@5', 'TA:gone@2', 'TA:s1@9'], 'what was there before following started does not count')
        state = follower.state()
        self.assertEqual((state['on'], state['events'], state['last']['ok']), (True, 3, True))
        follower.stop()
        time.sleep(.05)
        clipboard[:] = [clipboard[0] + 1, 'TA:s1@11']
        time.sleep(.08)
        self.assertNotIn('TA:s1@11', opened, 'off means off')
        self.assertFalse(follower.state()['on'])

    def test_follow_is_toggled_from_the_window_and_ends_when_it_closes(self):
        """触发路径：1 → 场次库里勾选跟随剪贴板后关掉窗口 → 窗口关了还在后台跳转就看不见、关不掉。"""
        desk = object.__new__(DeskAPI)
        desk._service = MagicMock()
        desk._read_clipboard = lambda last=None: (1, None)
        self.assertEqual(desk.follow_state()['data']['on'], False)
        self.assertTrue(desk.set_follow(True)['data']['on'])
        self.assertFalse(desk.set_follow('yes')['ok'])
        desk._window_closed()
        self.assertFalse(desk.follow_state()['data']['on'])


class DeskLayoutTests(unittest.TestCase):
    def test_column_split_is_kept_per_window_and_rejects_bad_values(self):
        """触发路径：拖动场次库或洞察窗口的分隔条，松手后保存；下次打开读取。"""
        with tempfile.TemporaryDirectory() as folder:
            desk = object.__new__(DeskAPI)
            desk._root = Path(folder)
            self.assertEqual(desk.get_layout(), {'ok': True, 'data': {}})
            self.assertTrue(desk.save_layout('sessions', .6)['ok'])
            self.assertTrue(desk.save_layout('insight', .45)['ok'])
            for key, ratio in (('review', .5), ('sessions', 1.2), ('insight', float('nan')), ('sessions', '0.5'), ('sessions', True)):
                self.assertFalse(desk.save_layout(key, ratio)['ok'], (key, ratio))
            self.assertEqual(desk.get_layout()['data'], {'sessions': .6, 'insight': .45})
            (Path(folder) / 'state' / 'desk-layout.json').write_text('{"sessions": 3, "insight": 0.5}', encoding='utf-8')
            self.assertEqual(desk.get_layout()['data'], {'insight': .5})


if __name__ == '__main__':
    unittest.main()
