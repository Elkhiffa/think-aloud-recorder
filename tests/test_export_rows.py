"""export-rows: one flat row per judgment for filling a team spreadsheet (skill think-aloud-export)."""
from copy import deepcopy
import unittest

import agent_protocol as protocol
from export_rows import export_rows, find_code, format_code, parse_code
from tests import test_issue_registry as registry


class ExportRowsTests(unittest.TestCase):
    setUp = registry.IssueRegistryTests.setUp
    make_session = registry.IssueRegistryTests.make_session

    def test_rows_carry_what_a_table_needs(self):
        """触发路径：同事在 agent 里说“把这一场导出到手柄跑测表”→ agent 先取这一场的行再按表的列填。"""
        folder = self.make_session('s1', '2026-10-08T12:00:00+08:00', [], screen='同游/止戈')
        result = protocol._load(folder, protocol.RESULT)
        later = deepcopy(result['instances'][0])
        # A judgment about an earlier session has no referred moment here and no checked frame.
        later.update(id='i2', kind='observation', evidence=[], refers_to=dict(start=None, end=None, basis='earlier_session', note='上周那场'))
        result['instances'].append(later)
        protocol._write(folder, protocol.RESULT, result)
        data = export_rows(self.vault, ['s1'])
        self.assertEqual([row['session_id'] for row in data['sessions']], ['s1'])
        first, second = data['rows']
        self.assertEqual((first['screen'], first['screen_path'], first['kind'], first['problem']), ('同游/止戈', ['同游', '止戈'], 'confusion', True))
        self.assertEqual((first['quote'], first['frame_at'], first['refers_start'], first['event_title']), ('不知道应该去哪里。', 3, 2, '寻找目标'))
        self.assertEqual((second['problem'], second['frame_at'], second['refers_start']), (False, 2, None), 'falls back to when it was said')
        self.assertEqual(data['sessions'][0]['folder'], str(folder.resolve()))

    def test_each_row_carries_a_locate_code_the_app_reads_back(self):
        """触发路径：2 → 导出 skill 用 export-rows 的 locate 写进表的“核对”列 → 设计师在应用里粘贴它回到那一刻 → 写法和读法不一致 → 定位不到或跳错时刻。"""
        folder = self.make_session('s1', '2026-10-08T12:00:00+08:00', [])
        result = protocol._load(folder, protocol.RESULT)
        earlier = deepcopy(result['instances'][0])
        earlier.update(id='i2', evidence=[], refers_to=dict(start=None, end=None, basis='earlier_session', note='上周那场'))
        result['instances'].append(earlier)
        protocol._write(folder, protocol.RESULT, result)
        rows = {row['instance_id']: row for row in export_rows(self.vault, ['s1'])['rows']}
        self.assertEqual((rows['i1']['locate'], rows['i1']['frame_at']), ('TA:s1@2', 3), 'the referred moment, not the checked frame')
        self.assertEqual(rows['i2']['locate'], format_code('s1', rows['i2']['frame_at']), 'no referred moment: the screenshot moment')
        for row in rows.values():
            self.assertEqual(parse_code(row['locate']), ('s1', float(row['refers_start'] if row['refers_start'] is not None else row['frame_at'])))

    def test_locate_codes_round_trip_and_bad_ones_say_why(self):
        """触发路径：1 → 设计师从 POPO 表复制“核对”格（可能带引号、换行或别的字）粘进定位框 → 读不出或读错 → 跳不到那一刻。"""
        self.assertEqual(format_code('20261015-232744-822945', 1118), 'TA:20261015-232744-822945@1118')
        self.assertEqual(format_code('a', 12.34), 'TA:a@12.3')
        self.assertEqual(format_code('a', 7.0), 'TA:a@7')
        for text, expected in (('TA:20261015-232744-822945@1118', ('20261015-232744-822945', 1118.0)),
                               ('"TA:s_1@12.5"\r\n', ('s_1', 12.5)),
                               ('第 3 行 核对 TA:s1@40。', ('s1', 40.0)),
                               ('TA:s1@40\tTA:s1@40', ('s1', 40.0))):
            self.assertEqual(parse_code(text), expected, text)
        for text, reason in (('', '请粘贴定位码'), ('hello', '这不是定位码'), ('TA:s1@', '格式不对'), ('TA:s1@-3', '格式不对'),
                             ('TA:s1@12x', '格式不对'), ('TA:s1@1\nTA:s2@1', '好几个定位码'), ('x' * 600, '太长')):
            with self.assertRaises(ValueError) as caught:
                parse_code(text)
            self.assertIn(reason, str(caught.exception), text)
            self.assertIsNone(find_code(text))
        self.assertEqual(find_code('请看 TA:s1@40 这一行'), 'TA:s1@40')

    def test_acceptance_sessions_are_exported_and_unknown_ids_reported(self):
        """触发路径：版本验收场次不进跨场次分析，但它本身的问题要能导出到验收表。"""
        self.make_session('s1', '2026-10-08T12:00:00+08:00', [], acceptance=True, acceptance_target='新手引导')
        self.make_session('s2', '2026-10-09T12:00:00+08:00', [], test=True)
        data = export_rows(self.vault, all_sessions=True)
        self.assertEqual([(row['session_id'], row['acceptance'], row['acceptance_target']) for row in data['sessions']], [('s1', True, '新手引导')],
                         'a synthetic test session is left out of --all')
        missing = export_rows(self.vault, ['s1', 'nope'])
        self.assertEqual(missing['skipped'], [dict(session_id='nope', reason='资料库里没有这一场。')])
        with self.assertRaises(ValueError):
            export_rows(self.vault)

    def test_bug_marks_from_the_library_count_and_unorganized_sessions_are_skipped(self):
        """触发路径：洞察里挂到 BUG 下的判断，导出时同样算 bug；还没整理的场次说明原因。"""
        folder = self.make_session('s1', '2026-10-08T12:00:00+08:00', ['BUG'])
        result = protocol._load(folder, protocol.RESULT)
        result['instances'][0]['bug'] = 'explicit'
        protocol._write(folder, protocol.RESULT, result)
        raw = self.vault / '场次' / 'raw'
        raw.mkdir()
        protocol._write(raw, 'session.json', dict(id='raw', game='合成游戏', created='2026-10-10T12:00:00+08:00',
                                                  state='可回看', media=dict(duration=12)))
        data = export_rows(self.vault, all_sessions=True)
        self.assertEqual([(row['instance_id'], row['bug']) for row in data['rows']], [('i1', 'explicit')])
        self.assertEqual([row['session_id'] for row in data['skipped']], ['raw'])


if __name__ == '__main__':
    unittest.main()
