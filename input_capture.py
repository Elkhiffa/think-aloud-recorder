"""Session-scoped physical input and independent window state on the video clock.

The native source is deliberately lazy: importing, readiness checks and preparing a
recorder do not install listeners. Tests inject a source/clock and never capture
this computer's input.
"""
from __future__ import annotations

import bisect
import json
import math
import os
from pathlib import Path
import threading
import time
import traceback


class InputCaptureError(RuntimeError):
    pass


FAILURE_MESSAGES = {
    'raw_input': '键鼠输入读取失败，操作采集已停止，录像仍在继续。',
    'controller_poll': '手柄输入读取失败，操作采集已停止，录像仍在继续。',
    'source_thread': '操作采集线程意外退出，录像仍在继续。',
    'writer_thread': '操作保存线程意外退出，录像仍在继续。',
}


def failure_event(component, error=None):
    """Bounded diagnostics without traceback locals, source text or credentials."""
    from review_runtime import _safe_error
    detail = dict(component=str(component)[:80])
    if error is not None:
        detail.update(exception_type=type(error).__name__[:80], message=_safe_error(error)[:1000],
                      frames=[dict(file=Path(frame.filename).name, line=frame.lineno, function=frame.name)
                              for frame in traceback.extract_tb(error.__traceback__)[-12:]])
        for key in ('errno', 'winerror', 'replace_attempts'):
            value = getattr(error, key, None)
            if type(value) is int: detail[key] = value
    return dict(type='error', diagnostic=detail)


DEVICES = {'keyboard', 'mouse', 'xbox', 'dualsense'}
KINDS = {'button', 'motion', 'axis', 'trigger'}
GAP_REASONS = {'disconnect': '输入设备已断开'}
UNCERTAIN_INPUT = '前台归属无法确认，此次输入未记录'
ELEVATED_FOREGROUND = '前台程序以管理员身份运行，键鼠操作未采集；以管理员身份打开 Think Aloud 可以采集'
FOREGROUND_MISMATCH = '前台状态校验异常，此区间没有可靠操作记录'
BLOCK_CHECK = 'keyboard_mouse_block_check'
KEYBOARD_MOUSE_NOTICE = '本场录制时键鼠可能未采集，空白不代表没操作'
TRIGGERS_ONLY_NOTICE = '本场手柄只记到扳机，摇杆、按键和键鼠可能未采集，空白不代表没操作'
_SWITCH_MARGIN = 2.


def capture_notice(recording, intervals, gaps, window_states=None):
    """路径 4：早期场次没有检查前台程序权限，键鼠被 Windows 拦下时不留缺口。

    Foreground keyboard/mouse input far from a window switch proves input reached
    us. Without that proof the session only says capture is unconfirmed; it never
    infers gaps or input, because a controller-only session looks identical.
    """
    if recording.get(BLOCK_CHECK) is True or any(g.get('reason') == ELEVATED_FOREGROUND for g in gaps):
        return None
    if window_states is None:
        spans = None
        edges = sorted(t for g in gaps if g.get('type') == 'focus' or '前台' in str(g.get('reason', ''))
                       for t in (g['start'], g['end']))
    else:
        spans = [(w['start'], w['end']) for w in window_states if w['state'] == 'foreground']
        edges = sorted(t for w in window_states for t in (w['start'], w['end']))
    for row in intervals:
        if row.get('device') not in ('keyboard', 'mouse'):
            continue
        at = row['start']
        if spans is not None and not any(a <= at < b for a, b in spans):
            continue
        index = bisect.bisect(edges, at)
        if all(abs(at - edges[i]) > _SWITCH_MARGIN for i in (index - 1, index) if 0 <= i < len(edges)):
            return None
    codes = {row.get('code') for row in intervals if row.get('device') == 'xbox'}
    return TRIGGERS_ONLY_NOTICE if codes and codes <= {'LT', 'RT'} else KEYBOARD_MOUSE_NOTICE


def compact_gaps(gaps):
    """Collapse redundant gap evidence, never infer or reconstruct input.

    Legacy collectors wrote a point for every rejected sample even inside an
    existing whole-session focus gap. Retain that evidence as a count on the
    covering gap instead of sending hundreds of thousands of marks to review.
    Device-specific disconnects cannot cover other devices' missing samples.
    """
    rows = sorted((dict(g) for g in gaps), key=lambda g: g['start'])
    covers = [g for g in rows if g['end'] > g['start'] and not g.get('device')
              and g.get('type') in ('focus', 'capture')]
    cursor, cover, kept = 0, None, []
    for row in rows:
        if row['start'] == row['end'] and row.get('type') == 'capture' and row.get('reason') == UNCERTAIN_INPUT:
            while cursor < len(covers) and covers[cursor]['start'] <= row['start']:
                candidate = covers[cursor]
                if cover is None or candidate['end'] > cover['end']:
                    cover = candidate
                cursor += 1
            if cover is not None and cover['end'] >= row['end']:
                cover['discarded_events'] = cover.get('discarded_events', 0) + row.get('discarded_events', 1)
                if cover['type'] == 'focus':
                    cover.update(type='capture', reason=FOREGROUND_MISMATCH)
                continue
        kept.append(row)
    result, last = [], {}
    for row in kept:
        key = (row.get('type'), row.get('reason'), row.get('device'))
        previous = last.get(key)
        if (previous is not None and row['start'] <= previous['end'] + 1e-6
                and row.get('reason') != '录像启动确认前尚未采集操作'):
            previous['end'] = max(previous['end'], row['end'])
            count = previous.get('discarded_events', 0) + row.get('discarded_events', 0)
            if count:
                previous['discarded_events'] = count
        else:
            result.append(row)
            last[key] = row
    return result


def enabled(settings):
    return settings.get('record_inputs') is True


def capture_readiness(settings, root=None):
    result = {'enabled': enabled(settings), 'ready': True, 'error': ''}
    if not result['enabled']:
        return result
    try:
        from input_capture_devices import resolve_sdl
        _target(settings)
        resolve_sdl(root)
    except Exception as exc:
        result.update(ready=False, error=str(exc) if isinstance(exc, InputCaptureError)
                      else '无法准备操作采集，请重新选择游戏窗口。')
    return result


def _target(settings):
    """The window whose turns in front count as 'in the game'.

    Recording one window, that window must be found. Recording the whole screen,
    every input is kept whichever window is in front, so a window that is not
    open, or was never chosen, only leaves nothing marked as the game.
    """
    from input_capture_windows import TargetWindow, resolve_target
    if settings.get('source') == '游戏窗口':
        if not settings.get('window'):
            raise InputCaptureError('请先选择需要记录操作的游戏窗口。')
        return resolve_target(settings['window'])
    try:
        return resolve_target(settings['window']) if settings.get('window') else TargetWindow(0, 0, 0., '')
    except InputCaptureError:
        return TargetWindow(0, 0, 0., '')


def prepare_capture(settings, session_path, *, root=None, clock=time.perf_counter):
    if not enabled(settings):
        return None
    check = capture_readiness(settings, root)
    if not check['ready']:
        raise InputCaptureError(check['error'])
    from input_capture_windows import WindowsInputSource
    from input_capture_devices import resolve_sdl
    target = _target(settings)
    chosen = dict(window=settings.get('window') or '', hwnd=target.hwnd, pid=target.pid, window_class=target.window_class)
    return InputRecorder(session_path, lambda: WindowsInputSource(target, resolve_sdl(root), clock),
                         clock=clock, block_check=True, chosen_window=chosen)


def direction(x, y):
    if not x and not y:
        return ''
    return ('→', '↘', '↓', '↙', '←', '↖', '↑', '↗')[round(math.atan2(y, x) / (math.pi / 4)) % 8]


class InputRecorder:
    """Translate sanitized source events to intervals; no raw key/text log."""

    def __init__(self, session_path, source_factory, *, clock=time.perf_counter,
                 flush_interval=1.0, block_check=False, chosen_window=None):
        self.block_check = block_check
        # 路径 1：录的是整个屏幕时，选错游戏窗口不能让操作记录作废。
        # 前台是哪个窗口原样留档，录完可以换一个窗口重新判断。
        self.chosen_window = chosen_window
        self._fronts = []
        self._fronts_written = 0
        self.fronts_path = Path(session_path) / 'front-windows.json'
        self.path = Path(session_path) / 'input-events.json'
        self.source_factory = source_factory
        self.clock = clock
        self.flush_interval = flush_interval
        self._focus_invalid_from = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._writer_stop = threading.Event()
        self._writer = self._source = None
        self._active = {}
        self._intervals = []
        self._gaps = []
        self._journal_records = 0
        self._interval_count = 0
        self._gap_count = 0
        self._final = None
        self._owns_journal = False
        self._durable_until = None
        self.journal_path = self.path.with_name('input-events.journal')
        self._open_gaps = {}
        self._seq = 0
        self._control_times = {}
        self._origin = None
        self._offset = self._last = 0.0
        self._state = 'prepared'
        self.error = None
        self._failure = None
        self._window_failure = None
        self._last_motion = None
        # What is wrong right now without ending capture; the recording screen shows each as a banner.
        self._notices = set()
        self._unwritten_since = None

    def _time(self, stamp=None):
        supplied = stamp is not None
        stamp = self.clock() if stamp is None else float(stamp)
        value = max(0.0, stamp - self._origin + self._offset)
        self._last = max(self._last, value)
        # Event timestamps may precede a recent disk snapshot; preserving them
        # is essential for two short transitions drained in one message batch.
        return value if supplied else self._last

    def start(self, origin=None, video_offset=0.0):
        with self._lock:
            if self._state != 'prepared':
                raise InputCaptureError('操作采集已启动，不能重复开始。')
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                raise InputCaptureError('本场次已有操作记录，不能覆盖。')
            try:
                with self.journal_path.open('x', encoding='utf-8'):
                    pass
            except FileExistsError as exc:
                raise InputCaptureError('本场次已有操作日志，不能覆盖。') from exc
            self._owns_journal = True
            self._origin = self.clock() if origin is None else float(origin)
            self._offset = max(0.0, float(video_offset))
            self._state = 'recording'
            self._open_gaps['capture:startup'] = {'start': 0., 'type': 'capture', 'reason': '录像启动确认前尚未采集操作'}
            self._open_gaps['window'] = {'start': self._time(), 'type': 'window', 'state': 'unknown'}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._source = self.source_factory()
            self._source.start(self.feed)
            with self._lock:
                self._end_gap('capture:startup', self._time())
            if self.error:
                raise InputCaptureError(self.error)
            self._flush()
            self._writer = threading.Thread(target=self._write_loop, name='InputSidecarWriter', daemon=True)
            self._writer.start()
        except Exception as exc:
            self.stop(error=str(exc) if isinstance(exc, InputCaptureError) else '操作采集启动失败。')
            raise InputCaptureError(self.error) from exc
        return self

    def _close(self, key, at):
        current = self._active.pop(key, None)
        if current:
            current['end'] = round(max(current['start'], at), 6)
            self._intervals.append(current)

    def _close_all(self, at, device=None):
        for key in list(self._active):
            if device is None or key[0] == device:
                self._close(key, at)

    def _end_gap(self, kind, at):
        gap = self._open_gaps.pop(kind, None)
        if gap and at > gap['start']:
            self._gaps.append(dict(gap, end=round(at, 6)))

    def _expire_motion(self, at):
        # A motion interval ends at its last observed sample. The quiet threshold
        # only decides when to commit it; it never invents an extra held duration.
        if self._last_motion is not None and at - self._last_motion > .08:
            self._close(('mouse', 'MouseMove'), self._last_motion)
            self._last_motion = None

    def feed(self, event):
        """Only the source calls this. Every input is kept; which window was in front is a label beside it."""
        with self._lock:
            if self._state != 'recording':
                return
            at = self._time(event.get('timestamp'))
            self._expire_motion(at)
            typ = event.get('type')
            if typ == 'notice':
                (self._notices.add if event.get('on') else self._notices.discard)(str(event.get('code'))[:40])
                return
            if typ == 'front':
                self._fronts.append(dict(start=round(at, 6), **{key: event.get(key) for key in
                                                               ('hwnd', 'pid', 'exe', 'window_class', 'title')}))
                return
            if typ == 'focus_error':
                if self._window_failure is None:
                    self._window_failure = dict(event.get('diagnostic') or {'component': 'foreground_context'},
                                                unknown_from_seconds=round(at, 6))
                    try:
                        _atomic_json(self.path.with_name('window-state-diagnostic.json'), self._window_failure)
                    except (OSError, ValueError):
                        pass
                self._focus_invalid_from = at if self._focus_invalid_from is None else min(at, self._focus_invalid_from)
                # Foreground uncertainty invalidates only window annotations.
                # Physical input and its video-clock timestamps remain facts.
                return
            if typ == 'error':
                if self.error:
                    return  # Preserve the first cause; cleanup can fail too.
                diagnostic = event.get('diagnostic') or {'component': 'unknown'}
                self.error = FAILURE_MESSAGES.get(diagnostic.get('component'), '操作采集中断，视频录制不受影响。')
                # An observer failure can be reported after its last confirmed
                # fence. Unknown time must become a gap, not a longer hold.
                covered = min(at, self._durable_until) if self._durable_until is not None else at
                self._close_all(covered)
                self._open_gaps.setdefault('capture', {'start': covered, 'type': 'capture', 'reason': self.error})
                self._failure = dict(diagnostic, occurred_seconds=round(at, 6),
                                     confirmed_until_seconds=round(covered, 6))
                try:
                    # A separate, one-time receipt can survive failure to replace
                    # the live input checkpoint. Storage failure may affect both.
                    _atomic_json(self.path.with_name('input-capture-diagnostic.json'), self._failure)
                except (OSError, ValueError):
                    pass
                return
            if self.error:
                return
            if typ == 'watermark':
                self._durable_until = at if self._durable_until is None else max(self._durable_until, at)
                return
            if typ == 'ready':
                self._end_gap('capture:startup', at)
                return
            if typ == 'blocked':
                # 路径 1：游戏以管理员身份运行而本软件没有：Windows 不把它在前台时的键鼠输入交给我们。
                # 如实标出缺口，不让这段时间看起来像“没有按键”。手柄不受影响。
                for device in ('keyboard', 'mouse'):
                    if event.get('blocked') is True:
                        self._close_all(at, device)
                        self._open_gaps.setdefault('blocked:' + device, {'start': at, 'type': 'capture',
                                                                           'reason': ELEVATED_FOREGROUND, 'device': device})
                    else:
                        self._end_gap('blocked:' + device, at)
                return
            if typ == 'focus':
                state = 'foreground' if event.get('foreground') is True else 'background'
                if self._open_gaps.get('window', {}).get('state') != state:
                    self._end_gap('window', at)
                    self._open_gaps['window'] = dict(start=at, type='window', state=state)
                return
            if typ == 'tick':
                return
            if typ == 'disconnect':
                device = event.get('device')
                if device in DEVICES:
                    self._close_all(at, device)
                    self._open_gaps.setdefault('disconnect:' + device,
                        {'start': at, 'type': 'disconnect', 'reason': GAP_REASONS['disconnect'], 'device': device})
                return
            if typ == 'connect':
                self._end_gap('disconnect:' + str(event.get('device')), at)
                return
            device, code = event.get('device'), event.get('code')
            kind = event.get('kind', 'button')
            if device not in DEVICES or kind not in KINDS or not isinstance(code, str):
                return
            if not code or len(code) > 32 or not code.isascii() or not all(c.isalnum() or c in '_-' for c in code):
                return
            key = (device, code)
            if at < self._control_times.get(key, -1):
                return
            self._control_times[key] = at
            if typ == 'button' and event.get('down') is not True:
                current = self._active.get(key)
                if current and event.get('end_reason') in ('release_unobserved', 'state_unavailable', 'recording_end'):
                    current['end_reason'] = event['end_reason']
                    uncertainty = event.get('end_uncertainty_seconds', 0.)
                    if isinstance(uncertainty, (int, float)) and math.isfinite(uncertainty):
                        current['end_uncertainty_seconds'] = round(max(0., uncertainty), 6)
                self._close(key, at)
                return
            props = {'device': device, 'code': code, 'label': str(event.get('label', code))[:32], 'kind': kind}
            if typ in ('axis', 'motion'):
                x = max(-1., min(1., float(event.get('x', 0))))
                y = max(-1., min(1., float(event.get('y', 0))))
                value = max(0., min(1., float(event.get('value', math.hypot(x, y)))))
                if not all(math.isfinite(n) for n in (x, y, value)):
                    return
                threshold = .08 if kind == 'trigger' else (.0 if kind == 'motion' else .18)
                if value <= threshold:
                    self._close(key, at)
                    return
                props.update(x=round(x, 3), y=round(y, 3), value=round(value, 3), direction=direction(x, y))
                if typ == 'motion':
                    self._last_motion = at
            current = self._active.get(key)
            if current:
                if typ == 'button':
                    return  # Key auto-repeat is not another physical press.
                # Preserve continuous holds while direction/value are unchanged.
                if all(current.get(k) == v for k, v in props.items()):
                    return
                self._close(key, at)
            self._seq += 1
            interval = dict(props, id='i' + str(self._seq), start=round(at, 6), end=round(at, 6))
            if event.get('resumed'):
                interval['resumed'] = True
            if typ == 'pulse':
                self._intervals.append(interval)
            else:
                self._active[key] = interval

    def _metadata(self, at):
        value = {'version': 1, 'state': self._state, 'duration': round(at, 6),
                 'timebase': 'video_seconds', 'capture_source': 'windows-raw-input+sdl2',
                 'clock': {'basis': 'monotonic', 'offset_seconds': self._offset}}
        if self.block_check:
            value[BLOCK_CHECK] = True
        value['recording_scope'] = 'all'
        if self._focus_invalid_from is not None:
            value['window_state_invalid_from'] = self._focus_invalid_from
        if self.error:
            value['error'] = self.error
        if self._failure:
            value['failure'] = dict(self._failure)
        if self._window_failure:
            value['window_state_failure'] = dict(self._window_failure)
        return value

    def health(self):
        """Cheap live state: never read/materialize the accumulated input log."""
        with self._lock:
            if self._state == 'recording' and not self.error:
                healthy = getattr(self._source, 'healthy', None)
                if callable(healthy) and healthy() is False:
                    self.feed(failure_event('source_thread'))
                elif self._writer is not None and not self._writer.is_alive():
                    self.feed(failure_event('writer_thread'))
            return dict(state='failed' if self.error else self._state, error=self.error,
                        confirmed_until_seconds=self._durable_until, notices=sorted(self._notices))

    def snapshot(self):
        # A diagnostic snapshot can materialize history, but disk reads/sorting
        # never hold the capture lock. The live writer uses only a small checkpoint.
        with self._write_lock:
            with self._lock:
                if self._final is not None:
                    return self._final
                at = self._time() if self._state == 'recording' else self._last
                if self._durable_until is not None and self._state == 'recording':
                    at = min(at, self._durable_until)
                self._expire_motion(at)
                pending_intervals = [dict(i) for i in self._intervals]
                pending_gaps = [dict(g) for g in self._gaps]
                active = [dict(i, end=round(max(i['start'], at), 6)) for i in self._active.values()]
                open_gaps = [dict(g, end=round(at, 6)) for g in self._open_gaps.values()]
                value = self._metadata(at)
                count = self._journal_records
            intervals, gaps, _ = _read_journal(self.journal_path, count)
            value['intervals'] = sorted(intervals + pending_intervals + active, key=lambda i: (i['start'], i['id']))
            history = gaps + pending_gaps + open_gaps
            value['gaps'] = compact_gaps(g for g in history if g.get('type') != 'window')
            value['window_states'] = _window_states(history, at, self._focus_invalid_from)
            return value

    def _flush(self):
        with self._write_lock:
            with self._lock:
                at = self._time() if self._state == 'recording' else self._last
                if self._durable_until is not None and self._state == 'recording':
                    at = min(at, self._durable_until)
                self._expire_motion(at)
                intervals, self._intervals = self._intervals, []
                gaps, self._gaps = self._gaps, []
                value = self._metadata(at)
                active = [dict(i, end=round(max(i['start'], at), 6)) for i in self._active.values()]
                open_gaps = [dict(g, end=round(at, 6)) for g in self._open_gaps.values()]
                fronts = list(self._fronts) if len(self._fronts) != self._fronts_written else None
            if fronts is not None:
                try:
                    _atomic_json(self.fronts_path, dict(version=1, timebase='video_seconds',
                                                        chosen=self.chosen_window, windows=fronts))
                    self._fronts_written = len(fronts)
                except (OSError, ValueError):
                    pass  # retried at the next flush; input records do not depend on it
            records = [('interval', i) for i in intervals] + [('window' if g.get('type') == 'window' else 'gap', g) for g in gaps]
            if records:
                size = self.journal_path.stat().st_size
                try:
                    with self.journal_path.open('a', encoding='utf-8', newline='\n') as handle:
                        for kind, item in records:
                            handle.write(json.dumps({'type': kind, 'value': item}, ensure_ascii=False,
                                                   separators=(',', ':'), allow_nan=False) + '\n')
                        handle.flush()
                        os.fsync(handle.fileno())
                except Exception:
                    # Path 2: the rows stay in memory for the next write; a half-written
                    # line must not sit between the rows already counted and the next ones.
                    try:
                        os.truncate(self.journal_path, size)
                    except OSError:
                        pass
                    with self._lock:
                        self._intervals[:0] = intervals
                        self._gaps[:0] = gaps
                    raise
            self._journal_records += len(records)
            self._interval_count += len(intervals)
            self._gap_count += len(gaps)
            value.update(state='recording', journal='input-events.journal', journal_records=self._journal_records,
                         interval_count=self._interval_count, gap_count=self._gap_count,
                         active=active, open_gaps=open_gaps, intervals=[], gaps=[])
            _atomic_json(self.path, value)

    def _write_loop(self):
        while not self._writer_stop.wait(self.flush_interval):
            try:
                self._flush()
                self._unwritten_since = None
                with self._lock:
                    self._notices.discard('unwritten')
            except Exception:
                # Path 2: another program holding the file (a reader, a virus scan) outlasts the
                # short retries now and then. Nothing is lost in memory; the next round writes it.
                # Still refused ten seconds on, it is no passing hold: the disk is gone or full.
                now = self.clock()
                if self._unwritten_since is None:
                    self._unwritten_since = now
                elif now - self._unwritten_since >= 10:
                    with self._lock:
                        self._notices.add('unwritten')

    def stop(self, duration=None, interrupted=False, error=None):
        with self._lock:
            if not self._owns_journal:
                return {'version': 1, 'state': 'failed' if error else 'interrupted', 'duration': 0.,
                        'timebase': 'video_seconds', 'intervals': [], 'gaps': [], 'error': error or '操作采集尚未启动。'}
            if self._final is not None:
                return self._final
        if self._source:
            try:
                self._source.stop()
            except Exception:
                error = error or '操作采集未能正常结束。'
        self._writer_stop.set()
        if self._writer and self._writer is not threading.current_thread():
            self._writer.join(timeout=3)
        with self._lock:
            if self._origin is None:
                self._origin = self.clock()
            at = self._time()
            if duration is not None:
                at = self._last = max(at, float(duration))
            covered = min(at, self._durable_until) if self._durable_until is not None else at
            self._close_all(covered)
            if covered < at:
                self._gaps.append({'start': covered, 'end': at, 'type': 'capture', 'reason': '操作事件确认结束后的录像区间'})
            for gap in list(self._open_gaps):
                self._end_gap(gap, at)
            self.error = error or self.error
            self._state = 'failed' if self.error else ('interrupted' if interrupted else 'complete')
        # Path 2: the file can be held by another program for longer than one write's short
        # retries; the whole record is still in memory, so ask again before giving up.
        for wait in (0, 1, 2, 2):
            time.sleep(wait)
            try:
                self._flush()
                value = self.snapshot()
                _atomic_json(self.path, value)
                with self._lock:
                    self._last = value['duration']
                    self._final = value
                return value
            except (OSError, ValueError):
                continue
        self.error = '操作记录文件写入失败。'
        self._state = 'failed'
        # Keep last durable checkpoint recoverable; no broad rewrite on failure.
        return {'version': 1, 'state': 'failed', 'duration': self._last,
                'timebase': 'video_seconds', 'intervals': [], 'gaps': [], 'error': self.error}


def _replace_journal(path, value):
    temp = path.with_suffix('.journal.tmp')
    with temp.open('w', encoding='utf-8', newline='\n') as handle:
        for kind, items in (('interval', value.get('intervals', [])), ('gap', value.get('gaps', [])),
                            ('window', [dict(g,type='window') for g in value.get('window_states', [])])):
            for item in items:
                handle.write(json.dumps({'type': kind, 'value': item}, ensure_ascii=False,
                                        separators=(',', ':'), allow_nan=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    _replace_checkpoint(temp, path)


def _replace_checkpoint(temp, path):
    """Retry only Windows access/sharing conflicts on the same completed file.

    Readers can temporarily deny replacement even when the directory is writable.
    Never retry the journal append or remove the last committed checkpoint. The
    routine checkpoint writer holds its serialization lock, not the input lock.
    Exhaustion keeps the original OS error and the existing failure/gap behavior.
    """
    delays = (.01, .02, .04, .08, .16, .32)  # At most 0.63 seconds of backoff.
    for attempt in range(len(delays) + 1):
        try:
            os.replace(temp, path)
            return
        except OSError as error:
            if getattr(error, 'winerror', None) not in (5, 32, 33):
                raise
            if attempt == len(delays):
                error.replace_attempts = attempt + 1
                raise
            time.sleep(delays[attempt])


def _atomic_json(path, value):
    temp = path.with_suffix('.json.tmp')
    with temp.open('w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    _replace_checkpoint(temp, path)


def _read_journal(path, count):
    intervals, gaps = [], []
    complete = 0
    if count == 0:
        return intervals, gaps, True
    try:
        with path.open('r', encoding='utf-8') as handle:
            for line in handle:
                if complete >= count:
                    break
                if not line.endswith('\n'):
                    break
                record = json.loads(line)
                kind, value = record.get('type'), record.get('value')
                if kind not in ('interval', 'gap', 'window') or not isinstance(value, dict):
                    break
                if not all(isinstance(value.get(k), (int, float)) and math.isfinite(value[k]) for k in ('start', 'end')):
                    break
                if value['start'] < 0 or value['end'] < value['start']:
                    break
                (intervals if kind == 'interval' else gaps).append(dict(value,type='window') if kind == 'window' else value)
                complete += 1
    except (OSError, ValueError):
        pass
    return intervals, gaps, complete == count


def _trim(value, cutoff):
    value = dict(value)
    value['duration'] = round(min(value['duration'], cutoff), 6)
    for collection in ('intervals', 'gaps', 'window_states'):
        if collection not in value:
            continue
        value[collection] = [dict(item, end=min(item['end'], value['duration']))
                             for item in value.get(collection, []) if item['start'] < value['duration']]
    return value


def recover_capture(session_path, duration=None, *, error=None):
    """Reconstruct only the committed journal prefix; never resume listeners."""
    path = Path(session_path) / 'input-events.json'
    try:
        checkpoint = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        checkpoint = {'version': 1, 'duration': 0., 'intervals': [], 'gaps': [], 'timebase': 'video_seconds'}
    # A record that is there but cannot be read just now is left as it is, never rewritten as empty.
    durable = max(0., float(checkpoint.get('duration', 0)))
    if checkpoint.get('journal') == 'input-events.journal':
        intervals, gaps, valid = _read_journal(path.with_name('input-events.journal'), int(checkpoint.get('journal_records', 0)))
        if valid:
            intervals.extend(checkpoint.get('active', []))
            gaps.extend(checkpoint.get('open_gaps', []))
        else:
            durable = max([0.] + [i['end'] for i in intervals + gaps])
            error = error or '操作日志不完整，缺失区间已标记。'
        value = {key: checkpoint[key] for key in ('version', 'timebase', 'capture_source', 'clock', 'recording_scope', 'window_state_invalid_from', BLOCK_CHECK) if key in checkpoint}
        value.update(duration=durable, intervals=intervals, gaps=[g for g in gaps if g.get('type') != 'window'])
        if value.get('recording_scope') == 'all':
            value['window_states'] = _window_states(gaps, durable, value.get('window_state_invalid_from'))
    else:
        value = dict(checkpoint)
    value = _trim(value, durable)
    end = max(value['duration'], float(duration or 0))
    if end > value['duration']:
        value['gaps'].append({'type': 'capture', 'start': value['duration'], 'end': end,
                              'reason': '录制异常中断，此区间没有可靠操作数据'})
    value.update(state='interrupted', duration=end)
    if error:
        value['error'] = error
    value['intervals'].sort(key=lambda i: (i['start'], i['id']))
    value['gaps'].sort(key=lambda i: i['start'])
    if checkpoint.get('journal') == 'input-events.journal':
        _replace_journal(path.with_name('input-events.journal'), value)
    _atomic_json(path, value)
    return value


def _front_rows(folder):
    try:
        data = json.loads((Path(folder) / 'front-windows.json').read_text(encoding='utf-8'))
        rows = [row for row in data.get('windows', []) if isinstance(row, dict)
                and isinstance(row.get('start'), (int, float)) and math.isfinite(row['start']) and row['start'] >= 0]
    except (OSError, ValueError, AttributeError):
        return None, []
    return data.get('chosen') if isinstance(data.get('chosen'), dict) else {}, sorted(rows, key=lambda row: row['start'])


def _front_key(row):
    return str(row.get('exe') or '').casefold(), str(row.get('window_class') or '')


def game_windows(folder, meta):
    """Which windows count as the game: picked after the recording, else the one chosen before it.

    A window is named by its program and window class, so a client that crashed
    and was opened again is still the game, and its console window is not.
    """
    picked = meta.get('game_windows')
    if isinstance(picked, list):
        return {(str(item[0]).casefold(), str(item[1])) for item in picked
                if isinstance(item, (list, tuple)) and len(item) == 2}
    chosen, _ = _front_rows(folder)
    try:
        from input_capture_windows import parse_obs_window
        _, window_class, exe = parse_obs_window((chosen or {}).get('window') or '')
    except InputCaptureError:
        return set()
    return {(exe.casefold(), window_class)}


def front_candidates(folder, meta, end):
    """Every window that was in front during the recording, longest first, to pick the game from."""
    _, rows = _front_rows(folder)
    game, found = game_windows(folder, meta), {}
    for row, following in zip(rows, rows[1:] + [None]):
        if not row.get('exe'):
            continue
        item = found.setdefault(_front_key(row), dict(exe=row['exe'], window_class=row.get('window_class') or '', title='', seconds=0.))
        item['title'] = str(row.get('title') or '')[:120] or item['title']
        item['seconds'] += max(0., (following['start'] if following else max(end, row['start'])) - row['start'])
    return [dict(item, seconds=round(item['seconds'], 3), game=key in game)
            for key, item in sorted(found.items(), key=lambda pair: -pair[1]['seconds'])]


def judged_window_states(folder, meta, end, invalid_from=None):
    """'Game in front' from the kept record of which window was in front; None when a session has no such record.

    From `invalid_from` on the front record stopped being kept, so the rest is unknown, not the last window.
    """
    known = end if invalid_from is None else max(0., min(end, float(invalid_from)))
    _, rows = _front_rows(folder)
    if not rows:
        return None
    game, states = game_windows(folder, meta), []
    if rows[0]['start'] > 0:
        states.append(dict(start=0., end=min(known, rows[0]['start']), state='unknown'))
    for row, following in zip(rows, rows[1:] + [None]):
        start, stop = min(known, row['start']), min(known, following['start']) if following else known
        state = 'foreground' if _front_key(row) in game else 'background'
        if states and states[-1]['state'] == state:
            states[-1]['end'] = max(states[-1]['end'], stop)
        elif stop > start:
            states.append(dict(start=round(start, 6), end=round(stop, 6), state=state))
    if known < end:
        states.append(dict(start=round(known, 6), end=end, state='unknown'))
    return states


def _window_states(history, end, invalid_from=None):
    rows = sorted((dict(start=round(g['start'],6), end=round(g['end'],6), state=g['state']) for g in history
                   if g.get('type') == 'window'), key=lambda row: row['start'])
    if invalid_from is not None:
        rows = [dict(row,end=min(row['end'],invalid_from)) for row in rows if row['start'] < invalid_from]
        if end > invalid_from:
            rows.append(dict(start=invalid_from,end=end,state='unknown'))
    return rows
