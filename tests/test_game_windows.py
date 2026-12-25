"""Which window counts as the game can be picked again after a whole-screen recording.

Trigger path: the 场次库 detail lists the windows that were in front (front_windows) and saves the
ticked ones (set_game_windows); review and the agent export read "game in front" through
review_runtime.input_payload, which judges the kept front record by the current choice.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import recorder
from input_capture import front_candidates, game_windows, judged_window_states
from review_runtime import input_payload
from session_metadata import set_game_windows


def states(rows):
    return [(row['state'], row['start'], row['end']) for row in rows]


class GameWindowTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        recorder.write(self.folder / 'session.json', dict(id='synthetic', media=dict(duration=20)))
        recorder.write(self.folder / 'front-windows.json', dict(version=1, timebase='video_seconds',
            chosen=dict(window='Game [time 1]:GameClass:Game.exe', hwnd=11, pid=5, window_class='GameClass'),
            windows=[dict(start=1, hwnd=11, pid=5, exe='Game.exe', window_class='GameClass', title='Game [time 1]'),
                     dict(start=6, hwnd=22, pid=6, exe='Launcher.exe', window_class='Qt', title='Launcher'),
                     # the client crashed and was opened again: a new window of the same program
                     dict(start=10, hwnd=33, pid=9, exe='game.exe', window_class='GameClass', title='Game [time 2]'),
                     dict(start=16, hwnd=44, pid=9, exe='Game.exe', window_class='ConsoleWindowClass', title='log')]))
        recorder.write(self.folder / 'input-events.json', dict(version=1, state='complete', duration=20, timebase='video_seconds',
            recording_scope='all', intervals=[dict(id='a', device='keyboard', code='W', kind='button', start=7, end=8)], gaps=[],
            window_states=[dict(start=0, end=1, state='unknown'), dict(start=1, end=6, state='foreground'),
                           dict(start=6, end=20, state='background')]))

    def meta(self):
        return recorder.read(self.folder / 'session.json')

    def test_the_window_chosen_before_recording_is_the_game_even_after_it_was_opened_again(self):
        self.assertEqual(game_windows(self.folder, self.meta()), {('game.exe', 'GameClass')})
        self.assertEqual(states(judged_window_states(self.folder, self.meta(), 20)),
                         [('unknown', 0, 1), ('foreground', 1, 6), ('background', 6, 10), ('foreground', 10, 16), ('background', 16, 20)])
        self.assertEqual([(row['exe'], row['window_class'], row['seconds'], row['game']) for row in front_candidates(self.folder, self.meta(), 20)],
                         [('Game.exe', 'GameClass', 11, True), ('Launcher.exe', 'Qt', 4, False), ('Game.exe', 'ConsoleWindowClass', 4, False)])

    def test_picking_another_window_changes_what_review_and_the_agent_read_and_leaves_the_record_alone(self):
        kept = {path: path.read_bytes() for path in self.folder.glob('*.json') if path.name != 'session.json'}
        before = input_payload(self.folder, self.meta())
        self.assertEqual(states(before['window_states'])[3], ('foreground', 10, 16))
        set_game_windows(self.folder, [['Launcher.exe', 'Qt']])
        after = input_payload(self.folder, self.meta())
        self.assertEqual(states(after['window_states']), [('unknown', 0, 1), ('background', 1, 6), ('foreground', 6, 10), ('background', 10, 20)])
        self.assertEqual(after['intervals'], before['intervals'])
        self.assertEqual({path: path.read_bytes() for path in kept}, kept)
        self.assertEqual([row['game'] for row in front_candidates(self.folder, self.meta(), 20)], [False, True, False])
        with self.assertRaises(ValueError):
            set_game_windows(self.folder, [['Launcher.exe']])

    def test_time_after_the_front_record_stopped_stays_unknown(self):
        self.assertEqual(states(judged_window_states(self.folder, self.meta(), 20, invalid_from=12))[-2:],
                         [('foreground', 10, 12), ('unknown', 12, 20)])

    def test_a_session_without_a_front_record_keeps_the_states_stored_with_its_inputs(self):
        (self.folder / 'front-windows.json').replace(self.folder / 'elsewhere.json')
        self.assertIsNone(judged_window_states(self.folder, self.meta(), 20))
        self.assertEqual(states(input_payload(self.folder, self.meta())['window_states']),
                         [('unknown', 0, 1), ('foreground', 1, 6), ('background', 6, 20)])


class GameWindowReaderTests(unittest.TestCase):
    """The two places that read "game in front" for people and for agents follow the saved choice."""
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'library' / '场次' / 'synthetic'
        self.folder.mkdir(parents=True)
        recorder.write(self.folder / 'session.json', dict(id='synthetic', game='合成', state='可回看', test=True,
            transcription_state='ready', media=dict(duration=12), settings=dict(record_inputs=True)))
        recorder.write(self.folder / '录像.whisper.json', dict(segments=[dict(start=2, end=4, text='合成原话')]))
        (self.folder / '录像.mp4').write_bytes(b'synthetic placeholder, never claimed playable')
        recorder.write(self.folder / 'front-windows.json', dict(version=1, timebase='video_seconds', chosen=dict(window='Game:GameClass:Game.exe'),
            windows=[dict(start=0, hwnd=1, pid=2, exe='Game.exe', window_class='GameClass', title='Game'),
                     dict(start=5, hwnd=3, pid=4, exe='Notes.exe', window_class='Notes', title='Notes')]))
        recorder.write(self.folder / 'input-events.json', dict(version=1, state='complete', duration=12, timebase='video_seconds',
            recording_scope='all', intervals=[dict(id='raw1', start=2, end=2.2, device='keyboard', code='KeyX', label='X')], gaps=[],
            window_states=[dict(start=0, end=5, state='foreground'), dict(start=5, end=12, state='background')]))

    def test_an_open_review_window_shows_the_new_choice_at_its_next_refresh(self):
        from review_runtime import ReviewAPI
        api = ReviewAPI(self.folder, {})
        first = api.get_snapshot()['data']
        self.assertEqual(states(first['inputs']['window_states']), [('foreground', 0, 5), ('background', 5, 12)])
        set_game_windows(self.folder, [['Notes.exe', 'Notes']])
        second = api.get_snapshot(first['revision'])['data']
        self.assertNotEqual(second['revision'], first['revision'])
        self.assertEqual(states(second['inputs']['window_states']), [('background', 0, 5), ('foreground', 5, 12)])

    def test_the_agent_reads_the_new_choice_from_material_already_published(self):
        import agent_protocol as agent
        agent.publish_ready(self.folder)
        self.assertEqual(states(agent.evidence(self.folder)['coverage']['window_states']), [('foreground', 0, 5), ('background', 5, 12)])
        set_game_windows(self.folder, [['Notes.exe', 'Notes']])
        self.assertEqual(states(agent.evidence(self.folder)['coverage']['window_states']), [('background', 0, 5), ('foreground', 5, 12)])


    def test_the_agent_lists_and_changes_the_game_window_from_the_command_line(self):
        """触发路径：agent 整理时发现“游戏在前台”对不上画面 → game-windows 看候选 → --set 改掉 → 再读 evidence。"""
        import json, subprocess, sys
        import agent_cli
        import agent_protocol as agent
        from session_metadata import update_metadata

        def run(*extra):
            output = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(agent_cli.__file__)), 'game-windows', str(self.folder), *extra],
                                    capture_output=True, encoding='utf-8', timeout=60, creationflags=recorder.HIDDEN)
            return output.returncode, json.loads(output.stdout)
        agent.publish_ready(self.folder)
        code, listed = run()
        self.assertEqual(code, 0)
        self.assertFalse(listed['data']['chosen'])
        self.assertEqual([(row['exe'], row['seconds'], row['game']) for row in listed['data']['windows']], [('Notes.exe', 7, False), ('Game.exe', 5, True)])
        code, changed = run('--set', 'Notes.exe', 'Notes')
        self.assertEqual((code, changed['data']['chosen'], [row['game'] for row in changed['data']['windows']]), (0, True, [True, False]))
        self.assertEqual(states(agent.evidence(self.folder)['coverage']['window_states']), [('background', 0, 5), ('foreground', 5, 12)])
        update_metadata(self.folder, dict(state='录制中'))
        code, refused = run('--set', 'Game.exe', 'GameClass')
        self.assertEqual((code, refused['ok']), (1, False))
        self.assertEqual(recorder.read(self.folder / 'session.json')['game_windows'], [['Notes.exe', 'Notes']])


if __name__ == '__main__':
    unittest.main()
