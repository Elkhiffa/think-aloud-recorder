"""place_videos: operation clips go into a team table as file cards, one verified cell at a time."""
import importlib.util
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

path = Path(__file__).resolve().parents[1] / 'skills/think-aloud-export/scripts/place_videos.py'
spec = importlib.util.spec_from_file_location('place_videos', path)
place = importlib.util.module_from_spec(spec)
spec.loader.exec_module(place)


def card(row, col, name):
    return dict(row=row, col=col, cellType='attachment', value={'richText': [{'text': name, 'style': {'e': {'type': 'attachment', 'attachment': {'id': 'x', 'name': name, 'type': 6, 'size': 1}}}}]})


class PlaceVideosTests(unittest.TestCase):
    def test_names_stay_readable_when_the_cell_cuts_them(self):
        """触发路径：单元格不能换行，文件名按列宽截断 → 固定部分在前且不超过 10 字，编号被截也看得出是什么。"""
        self.assertEqual(place.video_name(3), '操作记录录屏03.mp4')
        self.assertLessEqual(len(place.video_name(3).removesuffix('.mp4')), 10)

    def test_numbers_follow_the_table_and_occupied_cells_are_left_alone(self):
        """触发路径：验收表只有一个截图列，视频放备注列，有一行备注已写了字 → 不覆盖，列出来；编号仍按表里的顺序。"""
        jobs = [dict(row=2, col=5, file='a.mp4'), dict(row=3, col=5, file='b.mp4'), dict(row=4, col=5, file='c.mp4')]
        ready, skipped, done = place.plan(jobs, [dict(row=3, col=5, value='备注文字'), dict(row=4, col=5, value='')])
        self.assertEqual([i['name'] for i in ready], ['操作记录录屏01.mp4', '操作记录录屏03.mp4'])
        self.assertEqual([i['name'] for i in skipped], ['操作记录录屏02.mp4'])
        self.assertEqual(done, [])

    def test_a_rerun_keeps_what_is_already_placed(self):
        """触发路径：放到一半接口出错，修好后重跑同一份清单 → 已放好的不重传，编号不变，只放剩下的。"""
        jobs = [dict(row=2, col=5, file='a.mp4'), dict(row=3, col=5, file='b.mp4')]
        ready, skipped, done = place.plan(jobs, [card(2, 5, '操作记录录屏01.mp4')])
        self.assertEqual(([i['name'] for i in done], [i['name'] for i in ready], skipped), (['操作记录录屏01.mp4'], ['操作记录录屏02.mp4'], []))

    def test_a_card_is_told_from_other_cells_by_its_name(self):
        """触发路径：每放一个就回读 → 只认这张文件卡片，文字和超链接单元格不算放上了。"""
        self.assertEqual(place.attachment_name(card(1, 1, '操作记录录屏01.mp4')), '操作记录录屏01.mp4')
        self.assertIsNone(place.attachment_name(dict(row=1, col=1, value='操作记录录屏01.mp4')))
        self.assertIsNone(place.attachment_name(None))

    def test_each_round_selects_the_cell_by_keyboard_and_only_opens_the_sheet_once(self):
        """触发路径：表很长、屏幕坐标不可靠 → 用 Ctrl+Home 加方向键选格；连放多个时不重复打开页面，也不碰会弹系统窗口的附件按钮。"""
        first = place.script('https://x', dict(row=2, col=1), r'D:\v\a.mp4', True)
        later = place.script('https://x', dict(row=2, col=1), r'D:\v\a.mp4', False)
        self.assertIn('i < 2', first)
        self.assertIn('Input.dispatchDragEvent', first)
        self.assertIn('page.goto', first)
        self.assertNotIn('page.goto', later)
        self.assertIn(r'D:\\v\\a.mp4', first)


class FakeSheet:
    """The sheet and ego, without a browser: a drop lands after `delay` seconds in the cell the plan says, or nowhere."""

    def __init__(self, landing):
        self.landing = landing  # name -> list of (delay or None, (row, col) or None) per drop
        self.clock, self.pending, self.cells, self.drops = 0, [], [], []

    def drop(self, item, fresh):
        self.drops.append((item['name'], fresh))
        delay, where = self.landing[item['name']].pop(0)
        if delay is not None:
            self.pending.append((self.clock + delay, item['name'], where or (item['row'], item['col'])))
        return ''

    def wait(self, seconds):
        self.clock += seconds

    def read(self):
        for due, name, (row, col) in [p for p in self.pending if p[0] <= self.clock]:
            self.cells.append(card(row, col, name))
        self.pending = [p for p in self.pending if p[0] > self.clock]
        return list(self.cells)


def jobs_named(*rows):
    return [dict(row=row, col=5, file=f'{row}.mp4', name=place.video_name(number)) for number, row in enumerate(rows, 1)]


def run(sheet, items):
    return place.place_all(items, items, sheet.drop, sheet.read, sheet.wait)


class PlaceAllTests(unittest.TestCase):
    def test_a_video_that_wont_land_is_retried_once_and_the_rest_still_go_in(self):
        """触发路径：2 → export skill 跑 place_videos.py → 第 1 个视频两次拖入都没落下 → 不再整批停下，只把这一个交给用户 → 否则后面能放的都要设计师手动拖。"""
        items = jobs_named(2, 3)
        sheet = FakeSheet({items[0]['name']: [(None, None), (None, None)], items[1]['name']: [(5, None)]})
        placed, failed, stopped, stray = run(sheet, items)
        self.assertEqual([d for d in sheet.drops], [(items[0]['name'], True), (items[0]['name'], True), (items[1]['name'], True)])
        self.assertEqual([p['name'] for p in placed], [items[1]['name']])
        self.assertEqual([(f['row'], f['name']) for f in failed], [(3, items[0]['name'])])
        self.assertIn('放了两次', failed[0]['reason'])
        self.assertEqual((stopped, stray), (None, []))

    def test_a_slow_first_upload_is_not_dropped_a_second_time(self):
        """触发路径：2 → place_videos.py 放一个大视频 → 上传超过 90 秒、在重试前的等待里才落下 → 不再拖第二次 → 否则同一格出现两张卡片。"""
        items = jobs_named(2)
        sheet = FakeSheet({items[0]['name']: [(place.UPLOAD_SECONDS + 5, None)]})
        placed, failed, stopped, stray = run(sheet, items)
        self.assertEqual(len(sheet.drops), 1)
        self.assertEqual(([p['name'] for p in placed], failed, stray), ([items[0]['name']], [], []))

    def test_a_card_in_the_wrong_row_stops_the_batch(self):
        """触发路径：2 → place_videos.py 在有隐藏行或合并格的表上按方向键选格 → 卡片落到别的行 → 不重试、剩下的不放并写明原因 → 否则后面每个视频都错一行。"""
        items = jobs_named(2, 3, 4)
        sheet = FakeSheet({items[0]['name']: [(3, (3, 5))], items[1]['name']: [], items[2]['name']: []})
        placed, failed, stopped, stray = run(sheet, items)
        self.assertEqual(len(sheet.drops), 1)
        self.assertEqual(placed, [])
        self.assertEqual([f['row'] for f in failed], [3, 4, 5])
        self.assertIn('落错了格子', stopped)
        self.assertTrue(all(f['reason'] == stopped for f in failed))
        self.assertEqual(stray, [dict(row=4, col=6, name=items[0]['name'], target_row=3)])

    def test_two_failures_in_a_row_stop_trying_the_rest(self):
        """触发路径：2 → place_videos.py 运行中 POPO 登录过期 → 拖入都不生效 → 连续两个重试后没放上就不再逐个试，剩下的列出原因 → 否则每个视频空等三分多钟。"""
        items = jobs_named(2, 3, 4)
        never = [(None, None), (None, None)]
        sheet = FakeSheet({items[0]['name']: list(never), items[1]['name']: list(never), items[2]['name']: []})
        placed, failed, stopped, stray = run(sheet, items)
        self.assertEqual(len(sheet.drops), 4)
        self.assertEqual([f['row'] for f in failed], [3, 4, 5])
        self.assertIn('连续 2 个', stopped)
        self.assertEqual(failed[2]['reason'], stopped)

    def test_an_unreadable_sheet_lists_the_rest_with_the_reason(self):
        """触发路径：2 → place_videos.py 放到一半 popo-cli 连续报错 → 表格读不了 → 剩下的列为没放上并写明原因，已放上的照常汇报 → 否则脚本直接退出，连放上了哪些都不知道。"""
        items = jobs_named(2, 3)
        sheet = FakeSheet({items[0]['name']: [(3, None)], items[1]['name']: [(3, None)]})
        reads = []

        def read():
            reads.append(1)
            if len(reads) > 2:
                raise place.Unavailable('表格读不了：popo-cli 失败')
            return sheet.read()
        placed, failed, stopped, stray = place.place_all(items, items, sheet.drop, read, sheet.wait)
        self.assertEqual([p['name'] for p in placed], [items[0]['name']])
        self.assertEqual([(f['row'], f['reason']) for f in failed], [(4, '表格读不了：popo-cli 失败')])
        self.assertEqual(stopped, '表格读不了：popo-cli 失败')

    def test_a_card_that_lands_after_giving_up_counts_as_placed(self):
        """触发路径：2 → place_videos.py 放一个视频，两次都超时 → 第二次的上传在放下一个时才落进目标格 → 最后回读一遍改记为放上 → 否则汇报让用户去拖一个已经在表里的视频。"""
        items = jobs_named(2, 3)
        sheet = FakeSheet({items[0]['name']: [(None, None), (place.UPLOAD_SECONDS + 20, None)], items[1]['name']: [(30, None)]})
        placed, failed, stopped, stray = run(sheet, items)
        self.assertEqual(sorted(p['name'] for p in placed), [items[0]['name'], items[1]['name']])
        self.assertEqual((failed, stopped, stray), ([], None, []))

    def test_ego_that_cannot_start_is_reported_as_unavailable(self):
        """触发路径：5 → place_videos.py 找到的 ego-browser 已被卸载或被杀软拦下 → 启动报 OSError → 当作环境不可用，剩下的列出原因 → 否则脚本崩溃、不输出结果。"""
        with tempfile.TemporaryDirectory() as folder:
            drop = place.ego_drop(str(Path(folder) / 'no-such-ego.exe'), 'https://x', Path(folder), Path(folder) / 'place-round.mjs')
            with self.assertRaises(place.Unavailable):
                drop(dict(row=1, col=1, name='操作记录录屏01.mp4'), True)

    def test_manual_preference_creates_a_readable_list_without_launching_ego(self):
        """触发路径：用户 → 通用设置里选手动 → 用随包 Python 从其他目录导出 → 按表顺序编号，仅提示未填的格，已有内容不能覆盖。"""
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            for name in ('agent_cli.py', 'portable.json', 'a.mp4', 'b.mp4', 'c.mp4'):
                (app / name).write_bytes(b'x')
            (app / 'config.json').write_text('{"video_insertion":"manual"}', encoding='utf-8')
            videos = app / 'videos.json'
            videos.write_text(json.dumps([dict(row=20, col=4, file=str(app / 'c.mp4')),
                                          dict(row=3, col=4, file=str(app / 'a.mp4')),
                                          dict(row=8, col=26, file=str(app / 'b.mp4'))]), encoding='utf-8')
            cells = [card(3, 4, place.video_name(1)), dict(row=20, col=4, value='已有说明')]
            out = io.StringIO()
            argv = ['place_videos.py', str(videos), '--doc', 'd'*32, '--work', str(app/'work')]
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(sys, 'executable', str(app/'runtime/python.exe')), \
                    mock.patch.object(place, 'read_cells', return_value=cells), mock.patch.object(place, 'ego_drop') as ego, redirect_stdout(out):
                place.main()
            ego.assert_not_called()
            report = json.loads(out.getvalue())
            text = Path(report['checklist']).read_text('utf-8-sig')
            self.assertEqual([v['cell'] for v in report['placed']], ['E4'])
            self.assertEqual([v['cell'] for v in report['skipped']], ['E21'])
            self.assertEqual([v['cell'] for v in report['failed']], ['AA9'])
            self.assertIn('AA9    ←    操作记录录屏02.mp4', text)
            self.assertNotIn('操作记录录屏01', text)
            self.assertNotIn('E21    ←', text)
            self.assertNotIn(str(app), text)

    def test_sheet_can_change_after_the_plan(self):
        """触发路径：用户 → 生成私人草稿后手工补了一个格 → 自动插入开始前回读该格 → 跳过已有内容，保留其他空格。"""
        items = jobs_named(2, 3)
        sheet = FakeSheet({items[1]['name']: [(3, None)]})
        sheet.cells.append(dict(row=2, col=5, value='已写入'))
        skipped = []
        placed, failed, stopped, stray = place.place_all(items,items,sheet.drop,sheet.read,sheet.wait,skipped=skipped)
        self.assertEqual(skipped,[items[0]])
        self.assertEqual(sheet.drops,[(items[1]['name'], True)])
        self.assertEqual((len(placed),failed,stopped,stray),(1,[],None,[]))

    def test_browser_error_stops_before_waiting_for_a_nonexistent_upload(self):
        """触发路径：操作系统 → ego 已安装但未能进入表格 → 登录页不能接收文件，立即留清单，不空等多轮上传。"""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            drop = place.ego_drop('ego-browser','https://x',base,base/'place-round.mjs')
            items = jobs_named(2, 3)
            run = mock.Mock(returncode=1, stderr='private test data')
            wait = mock.Mock()
            with mock.patch.object(place.subprocess,'run',return_value=run) as invoke:
                placed, failed, stopped, stray = place.place_all(items,items,drop,lambda:[],wait)
            wait.assert_not_called()
            invoke.assert_called_once()
            self.assertEqual((placed,len(failed),stray),([],2,[]))
            self.assertNotIn('private',stopped)
            script, = base.glob('*.mjs')
            body = script.read_text('utf-8')
            self.assertIn('elementFromPoint', body)
            self.assertNotIn('waitForTimeout', body)
            self.assertNotIn('1600, 700', body)

    def test_browser_error_names_the_real_cause(self):
        """触发路径：放录屏失败 → 没登录、表格没显示、其他错误各说各的，不再一律让人去查登录，也不带出 ego 原文。"""
        said = {'TA_LEFT_SHEET': '没登录 POPO', 'TA_NO_SHEET': '没有显示出表格', '其他': '中途出错'}
        for word, expected in said.items():
            with self.subTest(word), tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                drop = place.ego_drop('ego-browser', 'https://x', base, base / 'place-round.mjs')
                run = mock.Mock(returncode=1, stdout='', stderr=f'private Error: {word}')
                with mock.patch.object(place.subprocess, 'run', return_value=run):
                    with self.assertRaises(place.Unavailable) as caught:
                        drop(jobs_named(2)[0], True)
                self.assertIn(expected, str(caught.exception))
                self.assertNotIn('private', str(caught.exception))

    def test_the_sheet_is_found_inside_popo_s_own_frame_only(self):
        """触发路径：POPO 把表格放进 office.netease.com 的内嵌框 → 外层页面没有表格元素 → 认这个来源的内嵌框，等里面画出表格再按键。"""
        body = place.script('https://x', dict(row=2, col=1), 'a.mp4', True)
        self.assertIn('[role=grid],canvas,iframe', body)
        self.assertIn('new URL(grid.src).origin === "https://office.netease.com"', body)
        self.assertLess(body.index('await drawn(found)'), body.index('page.mouse.click'))

    def test_without_ego_every_video_is_numbered_and_listed_for_the_user(self):
        """触发路径：2 → 在没装 ego 的 agent 里跑 place_videos.py → 找不到 ego-browser → 视频照样按编号存好，全部列为没放上、写明原因 → 否则用户不知道该拖哪个文件。"""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ('a.mp4', 'b.mp4'):
                (base / name).write_bytes(b'x')
            videos = base / 'videos.json'
            videos.write_text(json.dumps([dict(row=2, col=5, file=str(base / 'a.mp4')), dict(row=3, col=5, file=str(base / 'b.mp4'))]), encoding='utf-8')
            out = io.StringIO()
            argv = ['place_videos.py', str(videos), '--doc', 'd' * 32, '--work', str(base / 'work')]
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(place, 'read_cells', return_value=[]), \
                    mock.patch.object(place.shutil, 'which', return_value=None), redirect_stdout(out):
                place.main()
            report = json.loads(out.getvalue())
            text = Path(report['checklist']).read_text('utf-8-sig')
            self.assertIn('F3    ←    操作记录录屏01.mp4',text)
            self.assertIn('F4    ←    操作记录录屏02.mp4',text)
            self.assertEqual(sorted(p.name for p in (base / 'work' / 'videos').iterdir()), ['操作记录录屏01.mp4', '操作记录录屏02.mp4'])
        self.assertEqual([(f['row'], f['name'], f['reason']) for f in report['failed']], [(3, '操作记录录屏01.mp4', '没有 ego 浏览器'), (4, '操作记录录屏02.mp4', '没有 ego 浏览器')])
        self.assertEqual((report['placed'], report['stopped'], report['stray']), ([], '没有 ego 浏览器', []))


if __name__ == '__main__':
    unittest.main()
