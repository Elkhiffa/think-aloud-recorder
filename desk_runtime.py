"""Bridge for the 场次库 and 洞察 windows of the current game; each window has its own instance.

The insight methods are the existing InsightAPI, bound to the game's library. The session methods read
the recorder's own session list and delegate every action back to DesktopService, so recording
locks, background jobs and close guards stay in one place. Both windows follow the main window's
current game: `rebind` swaps the library without recreating the window.
"""
import ctypes
import json
import math
from pathlib import Path
import threading
import time

from insight_runtime import InsightAPI

REVIEW_TABS = ('problems', 'events')
EVENT_FIELDS = ('id', 'title', 'start', 'end', 'summary', 'issue', 'notes', 'manually_edited')
INSTANCE_FIELDS = ('id', 'event_id', 'kind', 'design_defect', 'secondary_defect', 'said', 'refers_to', 'compare_to', 'statement', 'screen',
                   'evidence_source', 'valence', 'intensity', 'owner')
DESK_METHODS = ('ready', 'get_overview', 'read_report', 'add_feedback', 'set_cover', 'edit_feedback', 'remove_feedback',
                'thumbnail', 'clip', 'open_review', 'desk_state', 'session_detail', 'review_session', 'rename_session',
                'process_session', 'package_session', 'open_folder', 'open_raw', 'recover_cloud_task', 'show_in_insight',
                'get_layout', 'save_layout', 'take_focus', 'set_acceptance', 'front_windows', 'set_game_windows',
                'locate', 'clipboard_code', 'set_follow', 'follow_state')
LAYOUT_KEYS = ('sessions', 'insight')
_LAYOUT_LOCK = threading.Lock()


def _ok(data=None):
    return {'ok': True, 'data': data}


def _error(error):
    return {'ok': False, 'error': str(error)[:2000]}


def _valid_ratio(ratio):
    return type(ratio) in (int, float) and math.isfinite(ratio) and .05 <= ratio <= .95


# ---- 定位码 on the clipboard (format: export_rows.parse_code) ----
def read_clipboard(last_sequence=None):
    """(sequence, text or None). Text is read only when the clipboard changed since last_sequence, holds Unicode
    text and is short enough to be one sheet cell; a clipboard held by another program reads as unchanged."""
    from ctypes import wintypes
    from export_rows import LOCATE_MAX_TEXT
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    user.GetClipboardSequenceNumber.restype = wintypes.DWORD
    user.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.GetClipboardData.argtypes = [wintypes.UINT]
    user.GetClipboardData.restype = wintypes.HANDLE
    kernel.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalSize.restype = ctypes.c_size_t
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    sequence = int(user.GetClipboardSequenceNumber())
    if sequence == last_sequence or not user.IsClipboardFormatAvailable(13):  # CF_UNICODETEXT
        return sequence, None
    if not user.OpenClipboard(None):
        return last_sequence, None  # Held by the program writing it: look again on the next tick.
    try:
        handle = user.GetClipboardData(13)
        size = kernel.GlobalSize(handle) if handle else 0
        if not size or size > (LOCATE_MAX_TEXT + 1) * 2:
            return sequence, None
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            return sequence, None
        try:
            return sequence, ctypes.wstring_at(pointer, size // 2).split('\0', 1)[0]
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()


class ClipboardFollower:
    """跟随剪贴板: every `interval` seconds look at the clipboard; a newly copied 定位码 opens its moment once.

    Off until started; what was on the clipboard when following started does not count. Text that is not a code is
    dropped at once. `jump(code)` returns the bridge response; the outcome is kept for the window to show."""

    def __init__(self, jump, reader=read_clipboard, interval=.5):
        self._jump, self._reader, self._interval = jump, reader, interval
        self._lock = threading.Lock()
        self._stop = None
        self._events = 0
        self._last = None

    def state(self):
        with self._lock:
            return dict(on=self._stop is not None, events=self._events, last=dict(self._last) if self._last else None)

    def start(self):
        with self._lock:
            if self._stop is not None:
                return
            self._stop = stop = threading.Event()
        threading.Thread(target=self._run, args=(stop, self._reader(None)[0]), name='clipboard-follow', daemon=True).start()

    def stop(self):
        with self._lock:
            stop, self._stop = self._stop, None
        if stop is not None:
            stop.set()

    def _run(self, stop, sequence):
        from export_rows import find_code
        jumped = None
        while not stop.wait(self._interval):
            sequence, text = self._reader(sequence)
            code = find_code(text) if text else None
            if code is None or code == jumped:
                continue
            jumped = code
            self.open(code)

    def open(self, code):
        response = self._jump(code)  # DeskAPI.locate: failures come back as {'ok': False, 'error': ...}
        outcome = dict(code=code, ok=response.get('ok') is True, error=response.get('error', ''))
        with self._lock:
            self._events += 1
            self._last = dict(outcome, at=time.time())


class DeskAPI:
    def __init__(self, service, vault, root, initial_tab='sessions'):
        self._service = service
        self._root = Path(root)
        self.tab = initial_tab
        self.rebind(vault)

    def rebind(self, vault):
        self.vault = Path(vault).resolve()
        previous = getattr(self, '_insight', None)
        self._insight = InsightAPI(self.vault, self._root, self._service.review_at)
        if previous is not None and previous._ready.is_set():
            self._insight._ready.set()

    # ---- 洞察 window: the existing insight bridge, always for the current library ----
    @property
    def _ready(self):
        return self._insight._ready

    @property
    def _error(self):
        return self._insight._error

    def ready(self, error=None):
        return self._insight.ready(error)

    def get_overview(self):
        return self._insight.get_overview()

    def read_report(self, name):
        return self._insight.read_report(name)

    def add_feedback(self, request):
        return self._insight.add_feedback(request)

    def set_cover(self, tag_id, session_id, at):
        return self._insight.set_cover(tag_id, session_id, at)

    def edit_feedback(self, ident, text):
        return self._insight.edit_feedback(ident, text)

    def remove_feedback(self, ident):
        return self._insight.remove_feedback(ident)

    def thumbnail(self, session_id, at, large=False):
        return self._insight.thumbnail(session_id, at, large)

    def clip(self, session_id, start, end):
        return self._insight.clip(session_id, start, end)

    def open_review(self, session_id, at, tab=None, event_id=None):
        """Path 1: a desk click opens review at that moment, on 问题 or on 体验事件 with the event expanded."""
        if tab is None:
            return self._insight.open_review(session_id, at)
        if type(at) not in (int, float) or not math.isfinite(at) or at < 0:
            return _error(ValueError('回看定位时间无效。'))
        if tab not in REVIEW_TABS or not isinstance(event_id, str) or len(event_id) > 200:
            return _error(ValueError('回看页签无效。'))
        return self._service.review_at(session_id, at, dict(tab=tab, event=event_id))

    # ---- 场次库 window ----
    def desk_state(self):
        """The same session rows as the main window, plus the game name."""
        state = self._service.get_state()
        if not state.get('ok'):
            return state
        data = state['data']
        presets = {row['id']: row['name'] for row in data.get('presets', [])}
        return _ok(dict(tab=self.tab, game=presets.get(data.get('active_preset_id')) or data['config'].get('game', ''),
                        sessions=data.get('sessions', []), background_jobs=data.get('background_jobs', []),
                        busy=bool(data.get('activity', {}).get('busy')), recording=data.get('activity', {}).get('kind') == 'recording',
                        insight=data.get('insight'), app_dir=data.get('app_dir')))

    def session_detail(self, ident):
        """The result in the shape review reads (ui/findings.js), its activities, and the insight issues citing each judgment."""
        try:
            from agent_protocol import preprocessing_status
            import recorder
            session = self._service._session(ident)
            meta = recorder.read(session.path / 'session.json')
            status = preprocessing_status(session.path, meta, include_result=True)
            result = status.get('result')
            view = None
            if isinstance(result, dict):
                # Only what the two views draw: evidence, receipts and analysis context stay in the session folder.
                view = dict(events=[{key: row.get(key) for key in EVENT_FIELDS if key in row} for row in result.get('events', [])],
                            coverage=result.get('coverage'))
                if 'instances' in result:
                    from agent_protocol import instance_clips
                    view['instances'] = [{**{key: row.get(key) for key in INSTANCE_FIELDS if key in row},
                                          **({'clips': clips} if (clips := instance_clips(row)) else {})}
                                         for row in result['instances']]
            # Version acceptance stays out of insight, so its judgments carry no 洞察 links.
            issues = (self._instance_issues(result, (status.get('editing') or {}).get('result_sha256'))
                      if isinstance(result, dict) and meta.get('acceptance') is not True else {})
            return _ok(dict(id=ident, state=status.get('state'), label=status.get('label', ''), kinds=status.get('kinds') or {},
                            result=view, activities=status.get('activities') or [], bugs=status.get('bugs') or {},
                            instance_issues=issues))
        except Exception as error:
            return _error(error)

    def _instance_issues(self, result, digest):
        """Instance id -> the insight issues citing it, for its 洞察 link. Only links bound to the result shown count
        (issue_registry._active); a library without insight work gives {} and the window shows nothing of it."""
        try:
            from issue_registry import read_links, read_registry
            links = read_links(self.vault)['links']
            if not links:
                return {}
            titles = {row['id']: row.get('title', row['id']) for row in read_registry(self.vault)['issues']}
        except (OSError, ValueError, KeyError, TypeError):
            return {}
        ids = {row.get('id') for row in result.get('instances') or []}
        found = {}
        for link in links:
            if (isinstance(link, dict) and link.get('session_id') == result.get('session_id') and link.get('result_sha256') == digest
                    and link.get('instance_id') in ids and link.get('issue') in titles):
                found.setdefault(link['instance_id'], []).append(
                    dict(id=link['issue'], title=titles[link['issue']], role=link.get('role', 'support')))
        return found

    def show_in_insight(self, session_id, instance_id, issue):
        return self._service.show_in_insight(session_id, instance_id, issue)

    def take_focus(self):
        """The 洞察 page asks for the evidence to select once its library is read. The window manager leaves it here
        rather than pushing it into the page: a newly created window loads its page twice, and a push into the first
        load is lost."""
        focus, self.focus = getattr(self, 'focus', None), None
        return _ok(list(focus) if focus else None)

    # ---- the column split of both windows, kept in the app's state folder for every game ----
    def _layout_file(self):
        return self._root / 'state' / 'desk-layout.json'

    def _read_layout(self):
        try:
            values = json.loads(self._layout_file().read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return ({key: value for key, value in values.items() if key in LAYOUT_KEYS and _valid_ratio(value)}
                if isinstance(values, dict) else {})

    def get_layout(self):
        with _LAYOUT_LOCK:
            return _ok(self._read_layout())

    def save_layout(self, key, ratio):
        try:
            if key not in LAYOUT_KEYS or not _valid_ratio(ratio):
                raise ValueError('分栏比例无效。')
            from recorder import write
            with _LAYOUT_LOCK:
                values = self._read_layout()
                values[key] = ratio
                write(self._layout_file(), values)
            return _ok()
        except Exception as error:
            return _error(error)

    # ---- 定位: a row of an exported sheet back to its moment ----
    def locate(self, code):
        """Path 1: a 定位码 pasted into the 定位 box (or picked up by 跟随剪贴板) opens review at that moment."""
        try:
            from export_rows import parse_code
            ident, at = parse_code(code)
            try:
                session = self._service._session(ident)
            except ValueError:
                raise ValueError('当前游戏的资料库里没有场次 ' + ident + '。如果是别的游戏的表，请先在主窗口切到那个游戏。') from None
            duration = (session.meta.get('media') or {}).get('duration')
            if type(duration) in (int, float) and at > duration + 1:
                raise ValueError(f'定位码的时间超出了这一场的长度（{int(duration // 60)} 分 {int(duration % 60)} 秒）。')
        except Exception as error:
            return _error(error)
        return self._service.review_at(ident, at, locate=True)

    def clipboard_code(self):
        """Path 1: Ctrl+G prefills the box when the clipboard holds a code; nothing else on the clipboard crosses."""
        from export_rows import find_code
        return _ok(find_code(self._read_clipboard()[1] or ''))

    _read_clipboard = staticmethod(read_clipboard)

    def _follower(self):
        follower = getattr(self, '_follow', None)
        if follower is None:
            follower = self._follow = ClipboardFollower(self.locate, self._read_clipboard)
        return follower

    def set_follow(self, on):
        """Path 1: 跟随剪贴板 on or off; it stays off until turned on, and stops when the window closes."""
        if type(on) is not bool:
            return _error(ValueError('跟随剪贴板只能开或关。'))
        follower = self._follower()
        follower.start() if on else follower.stop()
        return _ok(follower.state())

    def follow_state(self):
        return _ok(self._follower().state())

    def _window_closed(self):
        """The window closed: following the clipboard ends with it."""
        follower = getattr(self, '_follow', None)
        if follower is not None:
            follower.stop()

    def review_session(self, ident):
        return self._service.open_review(ident)

    def rename_session(self, ident, name):
        return self._service.rename_session(ident, name)

    def set_acceptance(self, ident, on, target=''):
        return self._service.set_acceptance(ident, on, target)

    def front_windows(self, ident):
        return self._service.front_windows(ident)

    def set_game_windows(self, ident, windows):
        return self._service.set_game_windows(ident, windows)

    def process_session(self, ident):
        return self._service.process_session(ident)

    def package_session(self, ident):
        return self._service.package_session(ident)

    def open_folder(self, ident=None):
        return self._service.open_folder(ident)

    def open_raw(self, ident):
        return self._service.open_raw(ident)

    def recover_cloud_task(self, ident, task_id):
        return self._service.recover_cloud_task(ident, task_id)
