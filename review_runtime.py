"""Render desktop and portable reviews from the same local player assets."""
import ctypes
import html
import json
import math
import os
from pathlib import Path
import threading
import time
import uuid
import re
import hashlib
from functools import cache
from app_paths import open_externally
from session_metadata import session_title, session_presentation, voice_notice, rename_session as rename_session_metadata

_LAYOUT_LOCK = threading.Lock()


def _safe_error(value):
    text = str(value or '')[:3000]
    text = re.sub(r'(?i)\b(?:sk|dsk)-[\w-]+', '[已隐藏]', text)
    text = re.sub(r'(?i)(authorization|api[_ -]?key|password|token)\s*[:=]\s*\S+', r'\1=[已隐藏]', text)
    return re.sub(r'https?://\S+\?\S+', '[临时链接已隐藏]', text)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def input_alignment(meta):
    """Offsets are presentation metadata, never rewritten capture timestamps."""
    manual = meta.get('input_offset_seconds')
    if not _number(manual) or abs(manual) > 30:
        manual = None
    measured = meta.get('input_alignment')
    measured = measured if isinstance(measured, dict) else {}
    offset, uncertainty = measured.get('offset_seconds'), measured.get('uncertainty_seconds')
    if (measured.get('method') != 'final_video_stop_boundary_v1'
            or not _number(offset) or abs(offset) > 30
            or not _number(uncertainty) or not 0 <= uncertainty <= .25):
        offset = uncertainty = None
    return dict(offset_seconds=manual if manual is not None else offset if offset is not None else 0.,
                source='manual' if manual is not None else 'measured' if offset is not None else 'uncalibrated',
                manual_offset_seconds=manual, measured_offset_seconds=offset,
                uncertainty_seconds=uncertainty)


def _input_corrections(folder, raw, data):
    """Reject only explicitly identified intervals; keep the source untouched.

    Bind corrections to exact file bytes and interval identity so a repaired or
    re-recorded file can never inherit unrelated exclusions.
    """
    path = Path(folder) / 'input-events.corrections.json'
    if not path.exists():
        return None
    import hashlib
    path = contained_file(folder, path.name)
    if path.stat().st_size > 65536:
        raise ValueError('操作校准文件过大。')
    correction = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(correction, dict) or correction.get('version') != 1
            or correction.get('source_sha256') != hashlib.sha256(raw).hexdigest()):
        raise ValueError('操作校准与原始记录不匹配，请核对；未使用可能失效的长按数据。')
    rows = correction.get('excluded')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError('操作校准条目无效。')
    identities = ('id', 'device', 'code', 'start', 'end')
    intervals = data.get('intervals')
    if not isinstance(intervals, list) or any(not isinstance(row, dict) for row in intervals):
        raise ValueError('待校准的操作记录无效。')
    rejected = set()
    for item in rows:
        if (not isinstance(item, dict) or any(k not in item for k in identities)
                or not isinstance(item.get('reason'), str) or not item['reason'].strip()):
            raise ValueError('操作校准缺少原因。')
        matches = [i for i, row in enumerate(intervals)
                   if all(row.get(k) == item.get(k) for k in identities)]
        if len(matches) != 1 or matches[0] in rejected:
            raise ValueError('操作校准无法唯一对应原始记录。')
        rejected.add(matches[0])
    data['intervals'] = [row for i, row in enumerate(data['intervals']) if i not in rejected]
    return dict(excluded_count=len(rejected),
                note=f'已排除 {len(rejected)} 段经人工确认的不可信操作；原始记录保留，真实松开时刻未知。')


def input_payload(folder, meta):
    """Only the review schema crosses into HTML; never include raw device data."""
    duration = (meta.get('media') or {}).get('duration', 0)
    duration = duration if _number(duration) and duration >= 0 else 0
    base = dict(version=1, state='disabled', duration=duration, timebase='video_seconds', intervals=[], gaps=[],
                alignment=input_alignment(meta), video_duration=duration)
    path = Path(folder) / 'input-events.json'
    if not path.exists():
        if (meta.get('settings') or {}).get('record_inputs'):
            base.update(state='interrupted', error='本场次的操作记录尚未保存或已中断。')
        else:
            base['error'] = '本场次未启用操作记录。' if 'record_inputs' in (meta.get('settings') or {}) else '旧场次没有操作记录。'
        return base
    try:
        raw = contained_file(folder, 'input-events.json').read_bytes()
        data = json.loads(raw.decode('utf-8'))
        if (not isinstance(data, dict) or data.get('version') != 1 or data.get('timebase') != 'video_seconds'
                or data.get('state') not in ('complete', 'recording', 'failed', 'interrupted', 'disabled')):
            raise ValueError('操作记录格式不正确。')
        end = data.get('duration')
        if not _number(end) or end < 0:
            raise ValueError('操作记录时长无效。')
        base.update(state=data['state'], duration=end)
        correction = _input_corrections(folder, raw, data)
        # A portable export already contains the corrected projection.
        correction = correction or data.get('input_corrections')
        if (isinstance(correction, dict) and type(correction.get('excluded_count')) is int
                and 0 < correction['excluded_count'] <= 100):
            base['input_corrections'] = dict(excluded_count=correction['excluded_count'],
                                             note=str(correction.get('note', ''))[:500])
        if data.get('recording_scope') == 'all':
            base['recording_scope'] = 'all'
            base['window_states'] = []
            rows = data.get('window_states', [])
            if not isinstance(rows, list):
                raise ValueError('窗口状态记录无效。')
            for row in rows:
                if (not isinstance(row, dict) or row.get('state') not in ('foreground','background','unknown')
                        or not _number(row.get('start')) or not _number(row.get('end'))
                        or not 0 <= row['start'] <= row['end'] <= end + .001):
                    raise ValueError('窗口状态时间位置无效。')
                base['window_states'].append({key:row[key] for key in ('start','end','state')})
            # 路径 1：录的是整个屏幕时，哪个窗口算游戏可以在录完后改；前台时间线原样留着，这里按当前选择重新判断。
            from input_capture import judged_window_states
            judged = judged_window_states(folder, meta, end, data.get('window_state_invalid_from') if _number(data.get('window_state_invalid_from')) else None)
            if judged is not None:
                base['window_states'] = judged
        for key in ('intervals', 'gaps'):
            rows = data.get(key, [])
            if not isinstance(rows, list):
                raise ValueError('操作记录条目无效。')
            for row in rows:
                if (not isinstance(row, dict) or not _number(row.get('start')) or not _number(row.get('end'))
                        or not 0 <= row['start'] <= row['end'] <= end + .001):
                    raise ValueError('操作记录时间位置无效。')
                clean = {field: row[field] for field in ('start', 'end')}
                strings = ('id', 'device', 'code', 'label', 'kind', 'direction') if key == 'intervals' else ('type', 'reason')
                for field in strings:
                    if field in row:
                        clean[field] = str(row[field])[:300]
                if key == 'gaps' and row.get('device') in ('keyboard','mouse','xbox','dualsense'):
                    clean['device'] = row['device']
                if key == 'gaps' and type(row.get('discarded_events')) is int and row['discarded_events'] > 0:
                    clean['discarded_events'] = row['discarded_events']
                for field in ('value', 'x', 'y') if key == 'intervals' else ():
                    if field in row and _number(row[field]):
                        clean[field] = row[field]
                if key == 'intervals' and row.get('resumed') is True:
                    clean['resumed'] = True
                if key == 'intervals' and row.get('end_reason') in ('release_unobserved', 'state_unavailable', 'recording_end'):
                    clean['end_reason'] = row['end_reason']
                    uncertainty = row.get('end_uncertainty_seconds')
                    if _number(uncertainty) and uncertainty >= 0:
                        clean['end_uncertainty_seconds'] = uncertainty
                base[key].append(clean)
        if data.get('error'):
            base['error'] = _safe_error(data['error'])
        from input_capture import capture_notice, compact_gaps
        base['gaps'] = compact_gaps(base['gaps'])
        notice = capture_notice(data, base['intervals'], base['gaps'], base.get('window_states'))
        if notice:
            base['capture_notice'] = notice
        return base
    except (OSError, ValueError, TypeError) as error:
        return {**base, 'state': 'failed', 'intervals': [], 'gaps': [], 'error': _safe_error(error)}


def contained_file(folder, name):
    folder = Path(folder).resolve()
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError('场次文件不存在或不属于此场次：' + name)
    return path


def transcription_status(folder, meta):
    """(state, error): pending / ready / failed / no_narration / not_started. Review shows it; agent_cli
    transcription-status lets an agent wait for it."""
    transcription_state = meta.get('transcription_state')
    if transcription_state not in ('pending', 'ready', 'failed'):
        transcription_state = 'failed' if meta.get('state') == '失败' else ('ready' if (Path(folder) / '录像.whisper.json').is_file() else 'pending')
    transcription_error = _safe_error(meta.get('error')) if transcription_state == 'failed' else ''
    if not (Path(folder) / '录像.whisper.json').is_file() and (transcription_state == 'ready' or
            (meta.get('transcription_state') is None and meta.get('state') == '可回看')):
        transcription_state='failed'
        transcription_error='已完成的逐字稿文件缺失，请恢复文件或重新转写；录像仍可回看。'
    if meta.get('narration') is False:
        # 路径 1：没有麦克风时只录了画面和操作，没有口述可转写。
        transcription_state = 'no_narration'
    elif transcription_state == 'pending' and meta.get('state') == '待整理' and not meta.get('background_processing'):
        # 路径 1（QA F1）：仅录制或转写未就绪时录的场次，停在“待整理”、没有排队：不是“转写中”。
        transcription_state = 'not_started'
    return transcription_state, transcription_error


def review_payload(folder, meta, segments, *, desktop=False):
    if not isinstance(segments, list):
        raise ValueError('逐字稿格式不正确，请恢复整理。')
    clean = []
    for row in segments:
        if not isinstance(row, dict):
            raise ValueError('逐字稿条目格式不正确。')
        start, end = row.get('start'), row.get('end')
        if (not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start <= end):
            raise ValueError('逐字稿时间位置无效，请恢复整理。')
        segment = {'start': start, 'end': end, 'text': str(row.get('text', ''))}
        from speaker_roles import valid_speaker
        if valid_speaker(row.get('speaker_id')):
            segment['speaker_id'] = row['speaker_id']
        clean.append(segment)
    clean.sort(key=lambda row: row['start'])
    transcription_state, transcription_error = transcription_status(folder, meta)
    from speaker_roles import speaker_payload
    from agent_protocol import preprocessing_status
    narration = None
    try:
        audio = contained_file(folder, '口述.flac')
        narration = audio.as_uri() if desktop else '口述.flac'
    except (OSError, ValueError):
        pass
    # Limit reuse to this response. On a cache miss let validation take its
    # snapshot before loading inputs, then reuse the same data for the timeline.
    @cache
    def read_inputs():
        return input_payload(folder, meta)

    preprocessing = preprocessing_status(folder, meta, include_result=True, read_inputs=read_inputs)
    return dict(id=str(meta.get('id', Path(folder).name)), **session_presentation(meta),
                game=str(meta.get('game', '')),
                created=str(meta.get('created', '')), test=bool(meta.get('test')),
                vault_path=str(Path(folder).resolve().parent.parent) if desktop else '../..',
                voice_notice=voice_notice(meta),
                inputs=read_inputs(), video_display=video_display_payload(folder),
                video_includes_mic_track=meta.get('recording_format')=='hybrid_mp4',
                preprocessing=preprocessing,
                transcription={'state': transcription_state, 'error': transcription_error},
                segments=clean, speakers=speaker_payload(folder,meta,clean), narration=narration, desktop=desktop,
                video=contained_file(folder, '录像.mp4').as_uri() if desktop else '录像.mp4')


def video_display_payload(folder):
    """Optional non-destructive crop of verified, baked-in letterboxing."""
    try:
        path=contained_file(folder,'video-display.json')
        if path.stat().st_size>4096:return None
        data=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or data.get('version')!=1:return None
        keys=('source_width','source_height','left','top','width','height')
        if any(type(data.get(k)) is not int for k in keys):return None
        sw,sh,x,y,w,h=(data[k] for k in keys)
        if not (16<=sw<=32768 and 16<=sh<=32768 and 0<=x and 0<=y
                and 16<=w<=sw-x and 16<=h<=sh-y):return None
        return dict(version=1,**{k:data[k] for k in keys})
    except (OSError,ValueError,TypeError):
        return None


def session_review_payload(folder, *, desktop=False):
    from recorder import read
    meta = read(contained_file(folder, 'session.json'))
    transcript = Path(folder) / '录像.whisper.json'
    try:
        if not transcript.is_file() and (meta.get('transcription_state') == 'ready' or
                (meta.get('transcription_state') is None and meta.get('state') == '可回看')):
            raise ValueError('已完成的逐字稿文件缺失，请恢复文件或重新转写；录像仍可回看。')
        segments = read(contained_file(folder, '录像.whisper.json')).get('segments', []) if transcript.is_file() else []
        return review_payload(folder, meta, segments, desktop=desktop)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        # A damaged or interrupted transcript never hides an already published
        # recording. Keep the failure explicit and permit a later snapshot retry.
        meta = {**meta, 'transcription_state': 'failed', 'error': '逐字稿暂不可用：' + _safe_error(error)}
        return review_payload(folder, meta, [], desktop=desktop)


def render_player(root, payload):
    root = Path(root)
    def read(name):
        return (root / name).read_text(encoding='utf-8')
    data = json.dumps(payload, ensure_ascii=False).replace('<', '\\u003c')
    values = {
        'TITLE': html.escape(payload['title']), 'DATA': data,
        'PLYR_CSS': read('ui/vendor/plyr/plyr.css'),
        'PLYR_JS': read('ui/vendor/plyr/plyr.min.js').replace('</script', '<\\/script'),
        'PLYR_SVG': read('ui/vendor/plyr/plyr.svg'),
        'LICENSE': read('licenses/Plyr-MIT.txt').replace('--', '—'),
        'CSS': read('ui/review.css'), 'JS': read('ui/review.js'),
        'FINDINGS_CSS': read('ui/findings.css'), 'FINDINGS_JS': read('ui/findings.js').replace('</script', '<\\/script'),
        # Inlined into a page under state/reviews: point the font faces at ui/fonts by absolute address.
        'FONTS': read('ui/fonts.css').replace('url(fonts/', 'url(' + (root / 'ui/fonts').resolve().as_uri() + '/'),
    }
    import re
    return re.sub(r'%%([A-Z_]+)%%', lambda match: values[match[1]], read('player.html'))


def _snapshot_revision(folder, expiry=None):
    files = []
    for name in ('session.json', '录像.whisper.json', 'input-events.json', 'input-events.corrections.json',
                 '录像.mp4', '口述.flac', 'agent-ready.json', 'agent-state.json', 'experience-events.json',
                 'experience-event-edits.json', 'front-windows.json', 'input-events.revocation.json'):
        try:
            info = (folder / name).stat()
            files.append((name, info.st_mtime_ns, info.st_size))
        except FileNotFoundError:
            files.append((name, 'missing'))
    if _number(expiry):
        files.append(('agent_lease_expired', time.time() >= expiry))
    # Only the fingerprint crosses the bridge, never native paths or user content.
    return hashlib.sha256(json.dumps(files, ensure_ascii=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def prepare_window(root, session, initial_time=None, focus=None):
    # The processing lock can span hours of transcription. Readers only consume
    # atomically published files, so opening a video never waits on that lock.
    # Fingerprint before reading so a concurrent publication still triggers a
    # refresh. An active lease adds its expiry on the first desktop poll.
    revision = _snapshot_revision(Path(session.path))
    payload = session_review_payload(session.path, desktop=True)
    payload['revision'] = revision
    if initial_time is not None:
        # Path 1: an insight evidence card opens this review at the cited moment.
        if type(initial_time) not in (int, float) or not math.isfinite(initial_time) or initial_time < 0:
            raise ValueError('回看定位时间无效。')
        payload['initial_time'] = float(initial_time)
    if focus is not None:
        # Path 1: a desk click opens 问题, or 体验事件 with its event expanded.
        if (not isinstance(focus, dict) or focus.get('tab') not in ('problems', 'events')
                or not isinstance(focus.get('event', ''), str) or len(focus.get('event', '')) > 200):
            raise ValueError('回看页签无效。')
        payload['initial_focus'] = dict(tab=focus['tab'], event=focus.get('event', ''))
    directory = Path(root) / 'state/reviews'
    directory.mkdir(parents=True, exist_ok=True)
    page = directory / (uuid.uuid4().hex + '.html')
    page.write_text(render_player(root, payload), encoding='utf-8')
    return page, payload


def copy_text(text):
    """Unicode clipboard transfer; ownership moves to Windows only on success."""
    from ctypes import wintypes
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user.SetClipboardData.restype = wintypes.HANDLE
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    data = (text + '\0').encode('utf-16-le')
    for _ in range(20):
        if user.OpenClipboard(None):
            break
        time.sleep(.025)
    else:
        raise RuntimeError('剪贴板正被其他程序使用，请重试。')
    handle = None
    try:
        handle = kernel.GlobalAlloc(0x0002, len(data))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.memmove(pointer, data, len(data))
        kernel.GlobalUnlock(handle)
        if not user.EmptyClipboard() or not user.SetClipboardData(13, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        handle = None
    finally:
        if handle:
            kernel.GlobalFree(handle)
        user.CloseClipboard()


class ReviewAPI:
    """A viewer accesses only its bound session, never recording/settings APIs."""
    def __init__(self, folder, payload, layout_path=None):
        self._folder = Path(folder).resolve()
        self._payload = payload
        self._ready = threading.Event()
        self._error = None
        self._layout_path = Path(layout_path) if layout_path is not None else None

    def _read_layout(self):
        if self._layout_path is None:
            return {}
        try:
            values = json.loads(self._layout_path.read_text(encoding='utf-8'))
            if not isinstance(values, dict):
                return {}
            return {axis: ratio for axis, ratio in values.items()
                    if axis in ('columns', 'rows') and self._valid_ratio(ratio)}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _valid_ratio(ratio):
        return (type(ratio) in (int, float) and math.isfinite(ratio)
                and .05 <= ratio <= .95)

    def get_layout(self):
        with _LAYOUT_LOCK:
            return {'ok': True, 'data': self._read_layout()}

    def get_playback_preferences(self):
        values = {'double_click_fullscreen': True}
        if self._layout_path is not None:
            with _LAYOUT_LOCK:
                try:
                    saved = json.loads(self._layout_path.with_name('review-playback.json').read_text(encoding='utf-8'))
                    if isinstance(saved, dict) and type(saved.get('double_click_fullscreen')) is bool:
                        values['double_click_fullscreen'] = saved['double_click_fullscreen']
                except (OSError, ValueError):
                    pass
        return {'ok': True, 'data': values}

    def save_playback_preferences(self, double_click_fullscreen):
        try:
            if type(double_click_fullscreen) is not bool:
                raise ValueError('双击全屏设置无效。')
            if self._layout_path is None:
                raise ValueError('回看设置保存位置尚未就绪。')
            from recorder import write
            with _LAYOUT_LOCK:
                write(self._layout_path.with_name('review-playback.json'),
                      {'double_click_fullscreen': double_click_fullscreen})
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def save_layout(self, axis, ratio):
        try:
            if axis not in ('columns', 'rows') or not self._valid_ratio(ratio):
                raise ValueError('回看布局比例无效。')
            if self._layout_path is None:
                raise ValueError('回看布局保存位置尚未就绪。')
            from recorder import write
            with _LAYOUT_LOCK:
                values = self._read_layout()
                values[axis] = ratio
                write(self._layout_path, values)
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def ready(self, error=None):
        self._error = str(error)[:500] if error else None
        self._ready.set()
        return {'ok': True}

    def get_snapshot(self, known_revision=None):
        try:
            revision = _snapshot_revision(self._folder, self._payload.get('preprocessing', {}).get('expires_at'))
            if isinstance(known_revision,str) and known_revision==revision:
                return {'ok': True,'data': {'unchanged': True,'revision': revision}}
            payload = session_review_payload(self._folder, desktop=True)
            # Use the pre-read version. If a publication raced this read, the
            # following poll observes its new stat and cannot cache stale data.
            payload['revision']=revision
            self._payload = payload
            return {'ok': True, 'data': payload}
        except Exception as error:
            return {'ok': False, 'error': _safe_error(error)}

    def rename_session(self, name):
        try:
            contained_file(self._folder, 'session.json')
            return {'ok': True, 'data': rename_session_metadata(self._folder, name)}
        except Exception as error:
            return {'ok': False, 'error': _safe_error(error)}

    def edit_event(self, request):
        try:
            contained_file(self._folder, 'session.json')
            from event_edits import save
            return {'ok': True, 'data': save(self._folder, request)}
        except Exception as error:
            return {'ok': False, 'error': _safe_error(error)}

    def set_input_offset(self, seconds):
        try:
            if seconds is not None and (not _number(seconds) or abs(seconds) > 30):
                raise ValueError('操作同步偏移需在 -30 到 30 秒之间。')
            from recorder import read, write
            from session_metadata import metadata_lock
            from agent_protocol import preserve_analysis_context, try_publish_ready
            with metadata_lock(self._folder):
                path = contained_file(self._folder, 'session.json')
                meta = read(path)
                preserve_analysis_context(self._folder, meta)
                meta['input_offset_seconds'] = None if seconds is None else round(seconds, 6)
                write(path, meta)
            try_publish_ready(self._folder)
            return {'ok': True, 'data': input_alignment(meta)}
        except Exception as error:
            return {'ok': False, 'error': _safe_error(error)}

    def set_recorder_speaker(self, speaker_id, expected_transcript, automatic=False):
        try:
            from recorder import read, write
            from session_metadata import metadata_lock
            from speaker_roles import speaker_payload, transcript_id, valid_speaker
            if type(automatic) is not bool or (speaker_id is not None and not valid_speaker(speaker_id)):
                raise ValueError('请选择有效的说话人。')
            with metadata_lock(self._folder):
                path=contained_file(self._folder,'session.json')
                transcript=read(contained_file(self._folder,'录像.whisper.json'))
                segments=transcript['segments']
                identity=transcript_id(segments)
                if expected_transcript != identity:
                    raise ValueError('逐字稿已更新，请刷新说话人列表后重新选择。')
                ids={s['speaker_id'] for s in segments if valid_speaker(s.get('speaker_id'))}
                if not ids or (speaker_id is not None and speaker_id not in ids):
                    raise ValueError('当前转写中没有这位说话人。')
                meta=read(path)
                current=speaker_payload(self._folder, meta, segments)
                # Saving an unchanged selection must not convert the default
                # recommendation into a manual override or invalidate analysis.
                if (automatic and current['source']=='auto' or
                        not automatic and speaker_id==current['selected_id']):
                    return {'ok':True,'data':current}
                from agent_protocol import preserve_analysis_context
                preserve_analysis_context(self._folder, meta)
                meta['recorder_speaker']=None if automatic else dict(
                    transcript_id=identity,speaker_id=speaker_id,source='manual',updated_at=time.time())
                write(path,meta)
            from agent_protocol import try_publish_ready
            try_publish_ready(self._folder)
            return {'ok':True,'data':session_review_payload(self._folder,desktop=True)['speakers']}
        except Exception as error:
            return {'ok':False,'error':_safe_error(error)}

    def open_folder(self):
        try:
            if not self._folder.is_dir():
                raise ValueError('资料文件夹已移动或不可用。')
            open_externally(self._folder, os.startfile)
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def copy_path(self, kind='folder'):
        try:
            if kind not in ('folder', 'video', 'transcript', 'vault'):
                raise ValueError('未知文件类型。')
            path = self._folder.parent.parent if kind == 'vault' else self._folder if kind == 'folder' else contained_file(
                self._folder, '录像.mp4' if kind == 'video' else '录像.whisper.json')
            copy_text(str(path))
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def open_document(self, kind):
        try:
            if kind not in ('notes', 'transcript'):
                raise ValueError('未知文件类型。')
            open_externally(contained_file(self._folder, '复盘.md' if kind == 'notes' else '逐字稿.md'), os.startfile)
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}
