"""Missing foreground notification and pathological historical gap regressions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from input_capture import InputRecorder, compact_gaps, UNCERTAIN_INPUT, FOREGROUND_MISMATCH
from input_capture_windows import ForegroundLedger, ForegroundObserver, TargetWindow, WindowsInputSource
from review_runtime import input_payload


class GapRecoveryTests(unittest.TestCase):
    def test_long_legacy_focus_gap_absorbs_rejected_points_without_inventing_input(self):
        focus = dict(start=7., end=3700., type='focus', reason='目标窗口不在前台，操作采集已暂停')
        points = [dict(start=100+i/130., end=100+i/130., type='capture', reason=UNCERTAIN_INPUT) for i in range(466727)]
        result = compact_gaps([focus, *points])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['discarded_events'], 466727)
        self.assertEqual(result[0]['reason'], FOREGROUND_MISMATCH)
        self.assertEqual((result[0]['start'], result[0]['end']), (7., 3700.))
        self.assertEqual(focus['type'], 'focus')  # Does not edit source evidence.
        self.assertEqual(compact_gaps(result), result)

    def test_device_disconnect_does_not_hide_unrelated_gap_or_bridge_success(self):
        gaps = [dict(start=0,end=10,type='disconnect',device='xbox',reason='disconnect'),
                dict(start=1,end=1,type='capture',reason=UNCERTAIN_INPUT),
                dict(start=2,end=3,type='capture',reason='error'),
                dict(start=4,end=5,type='capture',reason='error')]
        self.assertEqual(compact_gaps(gaps), gaps)

    def test_missing_return_notification_is_recovered_from_the_live_window(self):
        target = TargetWindow(1,2,3,'test')
        observer = ForegroundObserver(target, lambda: 102.)
        ledger = observer.ledger
        ledger.note(False, 100)
        ledger.publish(101)
        observer._confirm_focus(True, 101.01)
        observer._confirm_focus(True, 101.04)
        self.assertFalse(ledger.transitions[-1][1])
        observer._confirm_focus(True, 101.08)
        self.assertEqual(observer.focus_reconciliations, 1)
        self.assertTrue(ledger.transitions[-1][1])
        source = WindowsInputSource(target, 'unused', lambda: 102.)
        source._observer = observer
        events = []
        source.callback = events.append
        source._pending = [dict(type='button',timestamp=t,device='keyboard',code='W',down=True) for t in (100.8,101.2)]
        source._flush_pending()
        self.assertEqual([e['timestamp'] for e in events if e['type']=='button'], [100.8,101.2])
        self.assertEqual([e['foreground'] for e in events if e['type']=='focus'], [False,True])

    def test_transient_focus_disagreement_does_not_override_notifications(self):
        observer = ForegroundObserver(TargetWindow(1,2,3,'test'),lambda: 102.)
        observer.ledger.note(False,100)
        observer._confirm_focus(True,101)
        observer._confirm_focus(False,101.03)
        observer._confirm_focus(True,101.04)
        observer._confirm_focus(True,101.07)
        self.assertEqual(observer.focus_reconciliations,0)
        self.assertEqual(observer.ledger.transitions,[(100,False)])

    def test_late_notification_only_leaves_a_doubtful_stretch_when_every_input_is_kept(self):
        ledger = ForegroundLedger()
        ledger.note(False,100)
        ledger.publish(101)
        ledger.reconcile(True,101.1)
        ledger.publish(102)
        ledger.note(False,100.9)  # the game stalled; this one arrives after a newer transition
        ledger.note(False,101.5)
        self.assertEqual(ledger.transitions,[(100,False),(101.1,True),(101.5,False)])

    def test_review_compacts_evidence_without_mutating_stored_sidecar(self):
        with TemporaryDirectory() as folder:
            data = dict(version=1,state='complete',duration=10,timebase='video_seconds',intervals=[],gaps=[
                dict(start=0,end=10,type='focus',reason='outside'),
                *[dict(start=1+i/1000,end=1+i/1000,type='capture',reason=UNCERTAIN_INPUT) for i in range(5000)]])
            path=Path(folder,'input-events.json'); raw=json.dumps(data).encode(); path.write_bytes(raw)
            result=input_payload(folder,dict(media=dict(duration=10)))
            self.assertEqual(len(result['gaps']),1)
            self.assertEqual(result['gaps'][0]['discarded_events'],5000)
            self.assertEqual(result['intervals'],[])
            self.assertEqual(path.read_bytes(),raw)


if __name__ == '__main__':
    unittest.main()
