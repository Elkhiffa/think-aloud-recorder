"""Optional, local agent handoff. Recording never waits for an agent.

The ready manifest is published last; a result is one atomic commit. A leased
claim fences late workers. Source revisions deliberately exclude session names,
job state and user notes, so presenting a result cannot enqueue itself again.
"""
from session_metadata import acceptance as session_acceptance, session_naming
from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid

VERSION = 1
READY = 'agent-ready.json'
STATE = 'agent-state.json'
RESULT = 'experience-events.json'
ANALYSIS_CONTEXT = 'analysis-context.json'
OLD_REVOCATION = 'input-events.revocation.json'
FILES = ('录像.mp4', '口述.flac', '录像.whisper.json',
         'input-events.json')
MAX_RESULT = 2 * 1024 * 1024
CLIP_SECONDS = (2, 20)
MAX_CLIPS_PER_INSTANCE = 2
_CACHE = OrderedDict()
_CACHE_LOCK = threading.Lock()
_RESULT_STORE = None  # (directory, version) once the desktop app configures it
STATUS_CACHE_VERSION = 3  # 3: problem counts and kind keys for the design-defect types
CHECKING = dict(state='checking', label='核对中', reason='正在核对整理结果，完成后显示问题分布。')


def _path(folder, name):
    folder = Path(folder).resolve()
    path = folder / name
    if path.resolve().parent != folder:
        raise ValueError('接口文件必须位于当前场次内。')
    return path


def _load(folder, name, limit=65536):
    path = _path(folder, name)
    if path.stat().st_size > limit:
        raise ValueError(name + ' 超过大小限制。')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError(name + ' 必须是 JSON 对象。')
    return data


def _write(folder, name, data):
    path = _path(folder, name)
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = _path(folder, name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8', newline='\n') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(40):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(.05)
    finally:
        tmp.unlink(missing_ok=True)


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _text(value, limit, label, empty=False):
    if (not isinstance(value, str) or len(value) > limit or
            (not empty and not value.strip()) or
            any(ord(c) < 32 and c not in '\n\t' for c in value)):
        raise ValueError(label + ' 为空、过长或含无效字符。')
    return value.strip()


def _rows(value, limit, label):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(label + ' 必须是有数量上限的列表。')
    return value


def _span(row, duration):
    if not isinstance(row, dict):
        raise ValueError('时间段必须是对象。')
    start, end = row.get('start'), row.get('end')
    if not (_number(start) and _number(end) and 0 <= start <= end <= duration + .001):
        raise ValueError('证据或事件时间超出录像范围。')
    return dict(start=start, end=min(end, duration))


def _stats(folder, names):
    values = {}
    for name in names:
        path = _path(folder, name)
        try:
            info = path.stat()
            if not path.is_file():
                raise ValueError(name + ' 不是文件。')
            values[name] = dict(bytes=info.st_size, mtime_ns=info.st_mtime_ns)
        except FileNotFoundError:
            values[name] = None
    return values


def _material_revision(material):
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode('utf-8')).hexdigest()


def _identity(folder, meta=None):
    meta = meta if meta is not None else _load(folder, 'session.json', 1024 * 1024)
    ident = meta.get('id')
    duration = (meta.get('media') or {}).get('duration')
    if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ident):
        raise ValueError('场次编号无效。')
    if not _number(duration) or duration <= 0:
        raise ValueError('场次时长无效。')
    sources = _stats(folder, FILES)
    # Conditional to preserve the revisions of unaffected historical sessions.
    corrections = _stats(folder, ('input-events.corrections.json',))
    if corrections['input-events.corrections.json']:
        sources.update(corrections)
    material = dict(version=VERSION, id=ident, game=meta.get('game', ''), duration=duration,
                    sources=sources)
    revision = _material_revision(material)
    complete = (meta.get('state') == '可回看' and meta.get('transcription_state') in (None, 'ready')
                and all(sources[name] and sources[name]['bytes'] > 0
                        for name in ('录像.mp4', '录像.whisper.json')))
    return meta, material, revision, complete


def _current_analysis_context(meta):
    from review_runtime import input_alignment
    role = meta.get('recorder_speaker')
    role = {k: role.get(k) for k in ('transcript_id', 'speaker_id', 'source')} if isinstance(role, dict) else None
    return dict(alignment=input_alignment(meta), recorder_speaker=role)


def _legacy_revision(folder, meta=None, material=None, analysis_context=None):
    """Old publications remain readable with their original analysis settings."""
    if material is None:
        meta, material, _, _ = _identity(folder, meta)
    context = analysis_context if analysis_context is not None else _current_analysis_context(meta)
    return _material_revision(dict(material, **context))


def _analysis_context(folder, value):
    """Read the embedded snapshot, then the byte-bound upgrade sidecar."""
    context = value.get('analysis_context')
    if context is None:
        # Path 1+4: upgrading an old result must not rewrite its correction-bound bytes.
        sidecar = _optional_object(folder, ANALYSIS_CONTEXT)
        if (sidecar and _path(folder, RESULT).is_file()
                and sidecar.get('result_sha256') == _file_hash(_path(folder, RESULT))
                and value == _load(folder, RESULT, MAX_RESULT)):
            context = {key: sidecar.get(key) for key in ('alignment', 'recorder_speaker')}
    if context is None:
        return None
    # Paths 3/4: saved or submitted snapshots determine the evidence time projection.
    if (not isinstance(context, dict) or not isinstance(context.get('alignment'), dict)
            or not _number(context['alignment'].get('offset_seconds'))
            or abs(context['alignment']['offset_seconds']) > 30
            or context.get('recorder_speaker') is not None and not isinstance(context['recorder_speaker'], dict)):
        raise ValueError('整理时的同步偏移或记录者快照无效。')
    alignment = {key: context['alignment'].get(key) for key in
                 ('offset_seconds', 'source', 'manual_offset_seconds', 'measured_offset_seconds', 'uncertainty_seconds')}
    role = context.get('recorder_speaker')
    role = {key: role.get(key) for key in ('transcript_id', 'speaker_id', 'source')} if role is not None else None
    return dict(alignment=alignment, recorder_speaker=role)


def _read_materials(folder, material):
    yield material
    # Path 4: before 0.12 even an absent revocation marker contributed a null
    # source. A real marker excluded untrusted input, so never invent its absence.
    if _file_stat(Path(folder) / OLD_REVOCATION) is None:
        yield dict(material, sources={**material['sources'], OLD_REVOCATION: None})


def _revision_matches(folder, candidate, meta, material, revision, analysis_context=None):
    if candidate == revision:
        return True
    for source in _read_materials(folder, material):
        if source is not material and candidate == _material_revision(source):
            return True
        if candidate == _legacy_revision(folder, meta, source):
            return True
        if analysis_context is not None and candidate == _legacy_revision(folder, meta, source, analysis_context):
            return True
    return False


def preserve_analysis_context(folder, meta):
    """Called under the metadata lock, before a UI setting changes an old result."""
    raw = _optional_object(folder, RESULT, MAX_RESULT)
    # Path 1+4: only a matching old revision proves which settings produced this result.
    if raw and 'analysis_context' not in raw and _analysis_context(folder, raw) is None:
        material = _identity(folder, meta)[1]
        if any(raw.get('revision') == _legacy_revision(folder, meta, source)
               for source in _read_materials(folder, material)):
            _write(folder, ANALYSIS_CONTEXT, dict(result_sha256=_file_hash(_path(folder, RESULT)),
                                                 **_current_analysis_context(meta)))


def _transcript_rows(folder):
    raw = _load(folder, '录像.whisper.json', 32 * 1024 * 1024)
    return _rows(raw.get('segments'), 100000, '逐字稿')


def _transcript(folder, duration):
    rows = _transcript_rows(folder)
    from speaker_roles import valid_speaker
    result = []
    for i, row in enumerate(rows):
        item = dict(id=f't{i + 1:06d}', **_span(row, duration),
                    text=_text(row.get('text'), 20000, '原话', empty=True))
        item['text'] = row['text']  # Preserve exact text for speaker identity and quotation.
        if valid_speaker(row.get('speaker_id')):
            item['speaker_id'] = row['speaker_id']
        result.append(item)
    return result


def _quote_word_source(rows, ref, duration):
    """Validate one original segment without filtering or renumbering its words."""
    if not isinstance(ref, str) or not re.fullmatch(r't[0-9]{6}', ref):
        raise ValueError('原话引用不存在。')
    index = int(ref[1:]) - 1
    if not 0 <= index < len(rows):
        raise ValueError('原话引用不存在。')
    row = rows[index]
    parent = dict(**_span(row, duration), text=row.get('text'))
    _text(parent['text'], 20000, '原话', empty=True)
    from speaker_roles import valid_speaker
    if valid_speaker(row.get('speaker_id')):
        parent['speaker_id'] = row['speaker_id']
    raw_words = _rows(row.get('words'), 20000, '原话词级时间戳')
    if not raw_words:
        raise ValueError('原话没有可用的词级时间戳，请引用整段原话。')
    words = []
    for i, word in enumerate(raw_words):
        if not isinstance(word, dict):
            raise ValueError('原话词级时间戳格式无效，请引用整段原话。')
        start, end = word.get('start'), word.get('end')
        # Qwen accepts a word at most 50 ms outside its parent sentence. Keep
        # those source times exactly, but never manufacture or clip a timestamp.
        if not (_number(start) and _number(end) and 0 <= start <= end <= duration
                and start >= parent['start'] - .05 - 1e-9
                and end <= parent['end'] + .05 + 1e-9
                and (not words or start >= words[-1]['start'])):
            raise ValueError('原话词级时间戳无效或超出范围，请引用整段原话。')
        token = word.get('word')
        _text(token, 20000, '原话词文本')
        words.append(dict(index=i, start=start, end=end, text=token))
    normalize = lambda text: ''.join(text.split())
    if normalize(''.join(word['text'] for word in words)) != normalize(parent['text']):
        raise ValueError('原话词文本与整段原话不一致，不能确定节选，请引用整段原话。')
    return parent, words


def quote_words(folder, ref, offset=0, limit=80):
    """Read bounded original words for one ref; default evidence stays compact."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('词级读取 offset 必须为非负整数，limit 必须为 1–200 的整数。')
    meta, material, revision, _ = _ready(folder)
    parent, words = _quote_word_source(_transcript_rows(folder), ref, material['duration'])
    if offset > len(words):
        raise ValueError('词级读取 offset 超出当前原话的词数。')
    stop = min(offset + limit, len(words))
    value = dict(version=VERSION, session_id=meta['id'], revision=revision,
                 ref=ref, timebase='video_seconds', parent=parent, total=len(words),
                 offset=offset, next_offset=stop if stop < len(words) else None,
                 words=words[offset:stop])
    if _ready(folder)[2] != revision:
        raise ValueError('读取期间素材已更新，请重试。')
    return value


def publish_ready(folder):
    """Idempotent explicit publication, also usable to enroll older sessions."""
    from session_metadata import metadata_lock
    with metadata_lock(folder):
        meta, material, revision, complete = _identity(folder)
        if not complete:
            raise ValueError('录像和转写尚未整理完成；不会发布素材就绪信号。')
        # Validate the required structured artifact before advertising readiness.
        segments = _transcript(folder, material['duration'])
        try:
            old = _load(folder, READY)
            if old.get('version') == VERSION and old.get('revision') == revision:
                return old
        except (OSError, ValueError):
            pass
        value = dict(version=VERSION, session_id=meta['id'], revision=revision,
                     published_at=time.time(), timebase='video_seconds',
                     duration_seconds=material['duration'], sources=material['sources'],
                     transcript_segments=len(segments), test=bool(meta.get('test')))
        _write(folder, READY, value)
        return value


def try_publish_ready(folder):
    """Optional integration errors cannot fail ASR, playback or metadata saves."""
    try:
        publish_ready(folder)
        return True
    except Exception:
        # An external worker can inspect/publish again; do not turn this into a
        # recording error or expose implementation details in the recorder UI.
        return False


def _ready(folder):
    meta, material, revision, complete = _identity(folder)
    manifest = _load(folder, READY)
    matches = _revision_matches(folder, manifest.get('revision'), meta, material, revision)
    if not matches:
        # Path 1+4: optional ready publication can fail after the upgrade snapshot was saved.
        raw = _optional_object(folder, RESULT, MAX_RESULT)
        context = _analysis_context(folder, raw)
        matches = _revision_matches(folder, manifest.get('revision'), meta, material, revision, context)
    if (not complete or manifest.get('version') != VERSION or
            manifest.get('session_id') != meta['id'] or not matches):
        raise ValueError('素材已改变或尚未就绪，请重新发布并领取当前版本。')
    return meta, material, revision, manifest


def _normalized_inputs(folder, meta, duration, alignment=None, *, read_inputs=None):
    from review_runtime import input_payload
    path = _path(folder, 'input-events.json')
    if path.is_file() and path.stat().st_size > 128 * 1024 * 1024:
        return dict(state='failed', intervals=[], gaps=[], window_states=[],
                    error='操作文件过大，接口未展开；不能据此推断没有操作。')
    # The review also needs the original, unshifted intervals. Shifted rows
    # and lists below are new, so only the outer mapping needs a copy.
    inputs = dict(read_inputs()) if read_inputs is not None else input_payload(folder, meta)
    if alignment is not None:
        inputs['alignment'] = alignment
    offset = inputs['alignment']['offset_seconds']
    def shift(row, leading=False):
        start = 0 if leading and row['start'] == 0 else row['start'] + offset
        end = row['end'] + offset
        if end < 0 or start > duration:
            return None
        return {**row, 'start': max(0, start), 'end': min(duration, max(0, end)),
                'source_start': row['start'], 'source_end': row['end']}
    for field in ('intervals', 'gaps', 'window_states'):
        rows = []
        for i, row in enumerate(inputs.get(field, [])):
            shifted = shift(row, field != 'intervals')
            if shifted:
                if field == 'intervals':
                    shifted['source_id'] = shifted.get('id')
                    shifted['id'] = f'i{i + 1:07d}'
                rows.append(shifted)
        inputs[field] = rows
    inputs['timebase'] = 'video_seconds_aligned'
    return inputs


def _summary_ranges(ranges, duration):
    if not isinstance(ranges, list) or not ranges:
        raise ValueError('请提供操作区间，例如 [[2, 5], [10, 12]]。')
    seconds = 0
    for span in ranges:
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            raise ValueError('每个操作区间需要开始和结束秒数。')
        start, end = span
        _span(dict(start=start, end=end), duration)
        seconds += end - start
    if seconds > 600:
        raise ValueError('每次最多汇总 10 分钟的操作记录。')


def input_summary(folder, start, end, gap=0.5):
    """Single reads don't need to build an index."""
    meta, material, revision, _ = _ready(folder)
    _summary_ranges([(start, end)], material['duration'])
    inputs = _normalized_inputs(folder, meta, material['duration'])
    rows = sorted((row for row in inputs.get('intervals', []) if row['end'] >= start and row['start'] <= end),
                  key=lambda row: row['start'])
    return _summarize(meta, revision, inputs, rows, start, end, gap)


class InputSummaryIndex:
    """One session per reader. No event data is saved outside the process."""

    def __init__(self, folder):
        self.folder = folder
        self.signature = None

    def _snapshot(self):
        from review_runtime import input_alignment
        meta, material, revision, _ = _ready(self.folder)
        # Path 2: the revision omits presentation settings. Both alignment and
        # foreground selection can change while an agent is reading the session.
        signature = (revision, input_alignment(meta), meta.get('game_windows'),
                     (meta.get('settings') or {}).get('record_inputs'),
                     _stats(self.folder, ('front-windows.json',)))
        if self.signature is not None and self.signature != signature:
            raise ValueError('操作记录或场次设置已更新，请重新查询。')
        return meta, material, signature

    def _build(self, meta, duration):
        inputs = _normalized_inputs(self.folder, meta, duration)
        self.info = {k: inputs[k] for k in ('state', 'alignment', 'capture_notice') if k in inputs}
        rows = inputs['intervals']
        # Assign references before the stable sort. A long press may start
        # many blocks earlier, so skip a block only if its last release is past.
        rows.sort(key=lambda row: row['start'])
        self.blocks = []
        for i in range(0, len(rows), 512):
            block = rows[i:i+512]
            self.blocks.append((block[0]['start'], max(row['end'] for row in block), block))

    def _rows(self, start, end):
        for first, last, block in self.blocks:
            if first > end:
                break
            if last >= start:
                yield from (row for row in block if row['end'] >= start and row['start'] <= end)

    def query(self, ranges):
        meta, material, signature = self._snapshot()
        _summary_ranges(ranges, material['duration'])
        if self.signature is None:
            self._build(meta, material['duration'])
            self.signature = signature
        results = [_summarize(meta, signature[0], self.info, list(self._rows(a, b)), a, b)
                   for a, b in ranges]
        self._snapshot()
        return results


def _summarize(meta, revision, inputs, rows, start, end, gap=0.5):
    """Merge runs of the same control into readable segments; refs stay citable as input evidence."""
    segments = []
    for row in rows:
        last = segments[-1] if segments else None
        key = (row.get('device'), row.get('code'), row.get('kind'))
        if last is not None and last['key'] == key and row['start'] - last['end'] <= gap:
            last['end'] = max(last['end'], row['end'])
            last['count'] += 1
            last['last_ref'] = row['id']
        else:
            last = dict(key=key, start=row['start'], end=row['end'], count=1, first_ref=row['id'],
                        last_ref=row['id'], directions={})
            segments.append(last)
        if row.get('direction'):
            last['directions'][row['direction']] = last['directions'].get(row['direction'], 0) + 1
    for segment in segments:
        device, code, kind = segment.pop('key')
        directions = segment.pop('directions')
        segment.update(device=device, label=code, kind=kind)
        if directions:
            segment['directions'] = ''.join(d for d, _ in sorted(directions.items(), key=lambda item: -item[1])[:3])
    value = dict(session_id=meta['id'], revision=revision, range=dict(start=start, end=end), gap_seconds=gap,
                 state=inputs.get('state'), alignment=inputs.get('alignment'), raw_intervals=len(rows), segments=segments)
    if inputs.get('capture_notice'):
        value['capture_notice'] = inputs['capture_notice']
    return value


def evidence(folder, start=None, end=None):
    """Summary by default; bounded detailed inputs only for an explicit range."""
    meta, material, revision, manifest = _ready(folder)
    duration = material['duration']
    if start is not None or end is not None:
        if start is None or end is None:
            raise ValueError('请同时提供时间段的开始与结束。')
        _span(dict(start=start, end=end), duration)
        if end - start > 600:
            raise ValueError('每次最多读取 10 分钟的操作证据。')
    segments = _transcript(folder, duration)
    import transcript_corrections
    # Path 3: agents quote the confirmed wording (corrected_text) and still see the transcript (text).
    transcript_corrections.annotate(folder, meta['id'], segments)
    inputs = _normalized_inputs(folder, meta, duration)
    from speaker_roles import speaker_payload
    speakers = speaker_payload(folder, meta, segments)
    value = dict(version=VERSION, session_id=meta['id'], revision=revision,
                 # An automatic name comes from the previous organising pass, not from the material; a manual one is the recorder's.
                 title=session_naming(meta)['manual_name'] or str(meta.get('game') or '体验回看'),
                 test=bool(meta.get('test')), **session_acceptance(meta), duration_seconds=duration,
                 timebase='video_seconds', speakers=speakers,
                 paths={name: str(_path(folder, name)) for name in material['sources'] if material['sources'][name]},
                 transcript=segments, inputs={k: inputs[k] for k in
                     ('state', 'error', 'alignment', 'recording_scope', 'timebase', 'input_corrections', 'capture_notice') if k in inputs},
                 coverage=dict(transcript_segments=len(segments),
                               last_transcript_end=max((s['end'] for s in segments), default=None),
                               input_intervals=len(inputs['intervals']), gaps=inputs['gaps'],
                               window_states=inputs['window_states']),
                 cautions=['原话可能误转写；未讲述不等于没有体验问题。',
                           '设备输入不证明游戏收到操作；后台手柄可能有效。',
                           'end_reason 标记的按键区间未收到松开消息；只保留到最后确认按下，不能推断精确长按时长。',
                           '自动推荐的记录者身份需要核对；原声与画面优先。'])
    from event_edits import context as correction_context
    value['manual_corrections'] = correction_context(folder)
    if start is not None:
        inside = lambda row: row['end'] >= start and row['start'] <= end
        value['range'] = dict(start=start, end=end)
        value['transcript'] = [s for s in segments if inside(s)]
        rows = [row for row in inputs['intervals'] if inside(row)]
        value['inputs']['intervals'] = rows[:10000]
        value['inputs']['truncated'] = len(rows) > 10000
        value['inputs']['matching_intervals'] = len(rows)
        for field in ('gaps', 'window_states'):
            value['coverage'][field] = [row for row in inputs[field] if inside(row)]
    from session_metadata import voice_notice
    notice = voice_notice(meta)
    if notice:
        value['coverage']['mic_quiet_ranges'] = [dict(span, source=notice['source']) for span in notice['ranges']
                                                 if start is None or inside(span)]
    # Do not return a mixture when transcription or synchronization changes
    # during a read. The caller can retry with the new ready manifest.
    if _ready(folder)[2] != revision:
        raise ValueError('读取期间素材已更新，请重试。')
    return value


def validate_result(folder, value, meta=None, material=None, revision=None, *, read_inputs=None):
    """Validate references and return an allowlisted, display-safe projection."""
    if meta is None:
        meta, material, revision, _ = _ready(folder)
    if not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] not in (1, 2):
        raise ValueError('不支持的预处理结果版本。')
    analysis_context = _analysis_context(folder, value)
    if (value.get('session_id') != meta['id'] or
            not _revision_matches(folder, value.get('revision'), meta, material, revision, analysis_context)):
        raise ValueError('结果不属于当前场次或素材版本。')
    duration = material['duration']
    coverage = value.get('coverage')
    if not isinstance(coverage, dict):
        raise ValueError('请说明实际检查过的素材范围。')
    ranges = [_span(row, duration) for row in _rows(coverage.get('video_ranges'), 1000, '画面检查范围')]
    for key in ('transcript', 'inputs'):
        if coverage.get(key) not in ('full', 'partial', 'none'):
            raise ValueError('请说明逐字稿和操作记录的检查范围。')
    limitations = [_text(s, 1000, '资料限制') for s in _rows(coverage.get('limitations'), 30, '资料限制')]
    transcript = {s['id']: s for s in _transcript(folder, duration)}
    word_rows, word_sources = None, {}
    def quote_reference(item):
        nonlocal word_rows
        if not isinstance(item, dict) or item.get('kind') not in ('quote', 'quote_words'):
            raise ValueError('判断原话必须引用 quote 或 quote_words。')
        kind = item['kind']
        quote = transcript.get(item.get('ref')) if isinstance(item.get('ref'), str) else None
        if quote is None or coverage['transcript'] == 'none':
            raise ValueError('原话引用不存在或未检查逐字稿。')
        ref = dict(kind=kind, ref=quote['id'], start=quote['start'], end=quote['end'], text=quote['text'])
        if 'speaker_id' in quote:
            ref['speaker_id'] = quote['speaker_id']
        if kind == 'quote_words':
            selected = item.get('word_range')
            if (not isinstance(selected, list) or len(selected) != 2 or
                    any(type(index) is not int for index in selected)):
                raise ValueError('原话节选 word_range 必须是两个原始词序号组成的列表。')
            if quote['id'] not in word_sources:
                if word_rows is None:
                    word_rows = _transcript_rows(folder)
                word_sources[quote['id']] = _quote_word_source(word_rows, quote['id'], duration)[1]
            words = word_sources[quote['id']]
            first, stop = selected
            if not 0 <= first < stop <= len(words):
                raise ValueError('原话节选 word_range 超出原始词范围或为空。')
            selection = words[first:stop]
            ref.update(word_range=[first, stop], start=min(word['start'] for word in selection),
                       end=max(word['end'] for word in selection),
                       text=''.join(word['text'] for word in selection))
        return ref
    input_rows = None

    def input_reference(item):
        nonlocal input_rows
        if coverage['inputs'] == 'none':
            raise ValueError('未检查操作记录，不能引用操作证据。')
        if input_rows is None:
            alignment = analysis_context['alignment'] if analysis_context is not None else None
            aligned = _normalized_inputs(folder, meta, duration, alignment, read_inputs=read_inputs)
            input_rows = {r['id']: r for r in aligned['intervals']}
        source = input_rows.get(item.get('ref')) if isinstance(item.get('ref'), str) else None
        if source is None:
            raise ValueError('操作引用不存在或已被撤销。')
        return dict(kind='input', ref=source['id'], start=source['start'], end=source['end'],
                    text=str(source.get('label') or source.get('code') or '操作'),
                    device=source.get('device', ''), source_start=source['source_start'], source_end=source['source_end'])
    events, identifiers, expanded_bytes = [], set(), 0
    for row in _rows(value.get('events'), 300, '体验事件'):
        span = _span(row, duration)
        ident = _text(row.get('id'), 80, '事件编号')
        if ident in identifiers:
            raise ValueError('事件编号重复。')
        identifiers.add(ident)
        if row.get('basis') not in ('explicit', 'observed', 'inferred'):
            raise ValueError('事件需区分明确表达、可见现象和推测。')
        if row.get('kind') not in ('friction', 'positive', 'routine', 'question'):
            raise ValueError('事件类型无效。')
        refs = []
        for item in _rows(row.get('evidence'), 30, '事件证据'):
            if not isinstance(item, dict):
                raise ValueError('证据格式无效。')
            kind = item.get('kind')
            if kind in ('quote', 'quote_words'):
                ref = quote_reference(item)
            elif kind == 'video':
                ref = dict(kind=kind, **_span(item, duration),
                           text=_text(item.get('observation', item.get('text')), 2000, '画面事实'))
                if not any(r['start'] <= ref['start'] and r['end'] >= ref['end'] for r in ranges):
                    raise ValueError('画面证据不在已检查范围内。')
            elif kind == 'input':
                ref = input_reference(item)
            else:
                raise ValueError('未知证据类型。')
            if ref['start'] < span['start'] - .001 or ref['end'] > span['end'] + .001:
                raise ValueError('证据必须位于它所支持的事件时间段内。')
            expanded_bytes += len(json.dumps(ref, ensure_ascii=False).encode('utf-8'))
            if expanded_bytes > MAX_RESULT:
                raise ValueError('展开证据超过 2 MB，请减少重复引用。')
            refs.append(ref)
        if not refs:
            raise ValueError('每个体验事件至少需要一条可回溯证据。')
        if row['basis'] == 'explicit' and not any(ref['kind'] in ('quote', 'quote_words') for ref in refs):
            raise ValueError('明确表达的事件必须引用原话。')
        events.append(dict(id=ident, **span, title=_text(row.get('title'), 160, '事件标题'),
                           summary=_text(row.get('summary'), 3000, '事件描述'),
                           context=_text(row.get('context', ''), 2000, '上下文', empty=True),
                            issue=_text(row.get('issue', ''), 3000, '问题与感受', empty=True),
                            notes=_text(row.get('notes', ''), 2000, '备注', empty=True),
                           basis=row['basis'], kind=row['kind'], evidence=refs))
    def related(field, text_key, limit):
        result, ids = [], set()
        for row in _rows(value.get(field, []), limit, field):
            if not isinstance(row, dict):
                raise ValueError('问题或想法格式无效。')
            ident = _text(row.get('id'), 80, '编号')
            if ident in ids or row.get('event_id') not in identifiers | {None}:
                raise ValueError('问题或想法的编号重复，或引用的事件不存在。')
            ids.add(ident)
            result.append(dict(id=ident, event_id=row.get('event_id'),
                               **{text_key: _text(row.get(text_key), 2000, text_key)},
                               reason=_text(row.get('reason'), 2000, '依据')))
        return result
    result = dict(version=value['version'], session_id=meta['id'], revision=revision,
                summary=_text(value.get('summary'), 4000, '整理概述'),
                coverage=dict(video_ranges=ranges, transcript=coverage['transcript'],
                              inputs=coverage['inputs'], limitations=limitations),
                events=sorted(events, key=lambda e: e['start']),
                questions=related('questions', 'question', 30), ideas=related('ideas', 'idea', 100))
    if value['version'] == 2:
        # Path 3: external agents submit judgment references for review and library queries.
        from issue_registry import read_registry
        from game_catalog import session_catalog
        issues = {row['id'] for row in read_registry(Path(folder).resolve().parent.parent)['issues']}
        catalog = session_catalog(folder)
        # 路径 3：目录改名后旧编号留作别名，引用旧编号的已提交结果仍然有效。
        screens = {name for row in catalog['screens'] for name in [row['id']] + row.get('aliases', [])} if catalog is not None else set()
        instances, instance_ids = [], set()
        for row in _rows(value.get('instances'), 300, '判断实例'):
            if not isinstance(row, dict):
                raise ValueError('判断实例必须是对象。')
            ident = _text(row.get('id'), 80, '判断实例编号')
            if ident in instance_ids:
                raise ValueError('判断实例编号重复。')
            instance_ids.add(ident)
            if not isinstance(row.get('event_id'), str) or row['event_id'] not in identifiers:
                raise ValueError('判断实例引用的事件不存在。')
            if not isinstance(row.get('said'), list) or not row['said']:
                raise ValueError('判断实例至少需要一条说出口的原话。')
            said = [quote_reference(item) for item in row['said']]
            target = row.get('refers_to')
            if not isinstance(target, dict) or target.get('basis') not in (
                    'same_time', 'retrospective', 'unknown', 'earlier_session'):
                raise ValueError('判断实例的所指依据无效。')
            if target['basis'] == 'earlier_session':
                # 路径 3：记录者回指本场之前的游玩，本场没有对应时刻，必须写明所指。
                if target.get('start') is not None or target.get('end') is not None:
                    raise ValueError('指向本场之前的判断不填本场时间。')
                refers_to = dict(start=None, end=None, basis='earlier_session',
                                 note=_text(target.get('note'), 200, '所指说明'))
            else:
                refers_to = _span(target, duration)
                refers_to['basis'] = target['basis']
                if 'note' in target:
                    refers_to['note'] = _text(target['note'], 200, '所指说明', empty=True)
            if target['basis'] == 'retrospective' and refers_to['end'] > min(item['start'] for item in said):
                raise ValueError('回顾判断的所指时间不能晚于说出口的时间。')
            compare_to = row.get('compare_to')
            if compare_to is not None:
                # 路径 3：比较两个时刻的判断需要第二个所指时刻。
                compared = _span(compare_to, duration)
                if 'note' in compare_to:
                    compared['note'] = _text(compare_to['note'], 200, '对照说明', empty=True)
                compare_to = compared
            screen, proposed = row.get('screen'), row.get('screen_proposed', False)
            if screen is not None and (not isinstance(screen, str) or not screen.strip() or len(screen) > 200):
                raise ValueError('判断实例的 screen 必须是界面编号或 null。')
            if type(proposed) is not bool or (proposed and screen is None):
                raise ValueError('screen_proposed 只能在填写了界面时为 true。')
            # 路径 3：新场次常有目录里还没有的界面；标为提议的名称留待用户确认，未标注的必须在目录中。
            if catalog is not None and screen and not proposed and screen not in screens:
                raise ValueError('判断实例引用的界面不在目录中；新界面请标 screen_proposed。')
            route = row.get('route', [])
            if (not isinstance(route, list) or len(route) > 20
                    or any(not isinstance(item, str) or not item.strip() or len(item) > 200 for item in route)):
                raise ValueError('route 必须是不超过 20 个界面名称的列表。')
            screen_context = row.get('screen_context')
            if screen_context is not None and (screen is not None or screen_context not in (
                    'hud', 'multi_screen', 'outside_game', 'unknown')):
                raise ValueError('screen_context 只在 screen 为 null 时使用，取值为 hud、multi_screen、outside_game 或 unknown。')
            selected_elements, tags = row.get('elements'), row.get('issue_tags')
            # 元素记录画面上的文字，不要求在目录中登记。
            if (not isinstance(selected_elements, list) or len(selected_elements) > 20
                    or any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in selected_elements)):
                raise ValueError('判断实例的 elements 必须是画面文字列表。')
            if not isinstance(tags, list) or any(not isinstance(tag, str) or tag not in issues for tag in tags):
                raise ValueError('判断实例引用的议题标签不存在。')
            # 路径 3：按设计缺陷整理的结果写 design_defect，问题实例带表象、证据来源、正负与强度、落地方；旧场次的结果写 kind，没有这些。
            defect, kind = row.get('design_defect'), row.get('kind')
            if defect is not None and kind is not None:
                raise ValueError('判断实例写 design_defect 就不要再写 kind。')
            if defect is None and kind not in LEGACY_KINDS:
                raise ValueError(f'判断实例要写 design_defect：取值为 {"、".join(DESIGN_DEFECTS)}。')
            judged = {}
            if defect is not None:
                judged = _judged_fields(row, defect)
            # 路径 3：bug 与类型并列（设计没问题、实现出了问题）。明说的同时挂 BUG 标签，疑似的不挂；旧结果只有标签，按明说。
            said_bug = any(tag == 'BUG' or tag.startswith('BUG.') for tag in tags)
            bug = row.get('bug', 'explicit' if said_bug else None)
            if bug not in (None, 'explicit', 'suspected'):
                raise ValueError('判断实例的 bug 只能是 explicit（记录者明说）或 suspected（agent 判断）。')
            if bug == 'explicit' and not said_bug:
                raise ValueError('明说的 bug 要同时在 issue_tags 里写 BUG。')
            if defect == 'display_error' and not bug:
                raise ValueError('表现错误 display_error 一定带 bug：明说填 explicit 并在 issue_tags 写 BUG，否则填 suspected。')
            if bug == 'suspected' and said_bug:
                raise ValueError('疑似 bug 不挂 BUG 标签：BUG 表示记录者明说是 bug。')
            if row.get('confidence') not in ('high', 'medium', 'low'):
                raise ValueError('判断实例的 confidence 必须是 high、medium 或 low。')
            refs = []
            for item in _rows(row.get('evidence'), 12, '判断实例证据'):
                if isinstance(item, dict) and item.get('kind') == 'input':
                    # 路径 3：手柄场“点不到、连按没反应”这类判断，关键证据在操作记录里。
                    refs.append(input_reference(item))
                    continue
                if not isinstance(item, dict) or item.get('kind') != 'video':
                    raise ValueError('判断实例的补充证据必须是 video 或 input。')
                ref = dict(kind='video', **_span(item, duration),
                           observation=_text(item.get('observation'), 300, '判断实例画面事实'))
                if not any(checked['start'] <= ref['start'] and checked['end'] >= ref['end'] for checked in ranges):
                    raise ValueError('画面证据不在已检查范围内。')
                if 'clip' in item:
                    # 路径 3：走焦、按键没反应这类判断要看“按了什么、然后发生什么”，一张静帧说不清，这段由提交时生成视频。
                    if item['clip'] is not True:
                        raise ValueError('画面证据的 clip 只能是 true。')
                    if not CLIP_SECONDS[0] <= ref['end'] - ref['start'] <= CLIP_SECONDS[1]:
                        raise ValueError(f'视频片段长度需在 {CLIP_SECONDS[0]}–{CLIP_SECONDS[1]} 秒之间：只截这次操作和它的结果。')
                    if sum(1 for other in refs if other.get('clip')) >= MAX_CLIPS_PER_INSTANCE:
                        raise ValueError(f'每条判断实例最多 {MAX_CLIPS_PER_INSTANCE} 段视频。')
                    ref['clip'] = True
                refs.append(ref)
            expanded_bytes += len(json.dumps(said + refs, ensure_ascii=False).encode('utf-8'))
            if expanded_bytes > MAX_RESULT:
                raise ValueError('展开证据超过 2 MB，请减少重复引用。')
            extra = {key: val for key, val in (('compare_to', compare_to), ('route', list(route)),
                                               ('screen_context', screen_context)) if val}
            if proposed:
                extra['screen_proposed'] = True
            if bug:
                extra['bug'] = bug
            extra.update(judged)
            instances.append(dict(id=ident, event_id=row['event_id'], said=said, refers_to=refers_to, **extra,
                                  screen=screen, elements=list(selected_elements), **({'design_defect': defect} if defect else {'kind': kind}),
                                  statement=_text(row.get('statement'), 300, '判断陈述'), issue_tags=list(tags),
                                  evidence=refs, confidence=row['confidence']))
        result['instances'] = instances
    if analysis_context is not None:
        result['analysis_context'] = analysis_context
    return result


def _lease_seconds(seconds):
    if type(seconds) is not int or not 60 <= seconds <= 86400:
        raise ValueError('领取有效期需为 60–86400 秒。')
    return seconds


def _optional_object(folder, name, limit=65536):
    try:
        return _load(folder, name, limit)
    except (OSError, ValueError):
        return {}


def _committed(job, result):
    receipt = result.get('receipt')
    token = job.get('token')
    return (isinstance(token, str) and bool(token) and isinstance(receipt, dict)
            and receipt.get('token') == token)


def _active_lease(job, result):
    # The result receipt is the commit marker; STATE may still say processing.
    return (job.get('state') == 'processing' and _number(job.get('expires_at'))
            and job['expires_at'] > time.time() and not _committed(job, result))


def _file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_result(folder):
    """Preserve exact bytes exclusively and verify them before changing a lease."""
    previous = _path(folder, RESULT)
    history = Path(folder).resolve() / 'agent-history'
    if history.resolve().parent != Path(folder).resolve():
        raise ValueError('结果历史目录不属于当前场次。')
    history.mkdir(exist_ok=True)
    backup = history / (uuid.uuid4().hex + '.json')
    digest, size = hashlib.sha256(), 0
    # Never replace a previous history entry, even if a filename collides.
    with previous.open('rb') as source, backup.open('xb') as target:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            target.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        target.flush()
        os.fsync(target.fileno())
    expected = digest.hexdigest()
    if _file_hash(backup) != expected:
        raise ValueError('旧结果备份校验失败；当前结果与领取状态未更改。')
    return dict(path=str(backup), sha256=expected, bytes=size)


def _baseline_preserved(folder, job):
    baseline = job.get('baseline')
    if not job.get('redo') or not isinstance(baseline, dict):
        return False
    try:
        path = Path(baseline['path']).resolve()
        history = Path(folder).resolve() / 'agent-history'
        if path.parent != history or history.resolve() != history:
            return False
        digest = baseline.get('sha256')
        return _file_hash(path) == digest == _file_hash(_path(folder, RESULT))
    except (KeyError, OSError, TypeError, ValueError):
        return False


def claim(folder, worker, seconds=1800):
    from session_metadata import metadata_lock
    worker = _text(worker, 160, '处理者名称')
    seconds = _lease_seconds(seconds)
    with metadata_lock(folder):
        meta, material, revision, _ = _ready(folder)
        result = _optional_object(folder, RESULT, MAX_RESULT)
        old = _optional_object(folder, STATE)
        if (_active_lease(old, result) and
                (old.get('revision') == revision or old.get('redo'))):
            return dict(claimed=False, reason='busy', revision=revision, expires_at=old['expires_at'])
        try:
            if _revision_matches(folder, result.get('revision'), meta, material, revision,
                                 _analysis_context(folder, result)):
                validate_result(folder, result, meta, material, revision)
                return dict(claimed=False, reason='complete', revision=revision)
        except (OSError, ValueError, TypeError):
            pass
        job = dict(version=VERSION, session_id=meta['id'], revision=revision,
                   state='processing', worker=worker, token=uuid.uuid4().hex,
                   updated_at=time.time(), expires_at=time.time() + seconds)
        _write(folder, STATE, job)
        return dict(claimed=True, **job)


def reprocess(folder, worker, reason, seconds=1800):
    """Explicitly lease another analysis while the previous result stays readable."""
    from session_metadata import metadata_lock
    from review_runtime import _safe_error
    worker = _text(worker, 160, '处理者名称')
    reason = _safe_error(_text(reason, 2000, '重新分析原因'))
    seconds = _lease_seconds(seconds)
    with metadata_lock(folder):
        meta, _, revision, _ = _ready(folder)
        result = _optional_object(folder, RESULT, MAX_RESULT)
        old = _optional_object(folder, STATE)
        if _active_lease(old, result):
            return dict(claimed=False, reason='busy', revision=revision, expires_at=old['expires_at'])
        if not _path(folder, RESULT).is_file():
            raise ValueError('尚无旧预处理结果，请使用 claim 领取首次分析。')
        baseline = _backup_result(folder)
        now = time.time()
        job = dict(version=VERSION, session_id=meta['id'], revision=revision,
                   state='processing', worker=worker, token=uuid.uuid4().hex,
                   updated_at=now, expires_at=now + seconds, redo=True,
                   redo_reason=reason, baseline=baseline)
        _write(folder, STATE, job)
        return dict(claimed=True, **job)


def _owned(folder, token):
    meta, material, revision, manifest = _ready(folder)
    job = _load(folder, STATE)
    if (not isinstance(token, str) or not token or job.get('token') != token or
            job.get('revision') != revision or job.get('state') != 'processing' or
            not _number(job.get('expires_at')) or job['expires_at'] <= time.time()):
        raise ValueError('领取已到期、已结束或属于其他处理者，请重新领取。')
    try:
        result = _load(folder, RESULT, MAX_RESULT)
    except (OSError, ValueError):
        result = {}
    receipt = result.get('receipt')
    if (isinstance(receipt, dict) and receipt.get('token') == token
            and _revision_matches(folder, result.get('revision'), meta, material, revision,
                                  _analysis_context(folder, result))):
        raise ValueError('此任务已经提交，不能再次更改。')
    return meta, material, revision, job


def renew(folder, token, seconds=1800):
    from session_metadata import metadata_lock
    seconds = _lease_seconds(seconds)
    with metadata_lock(folder):
        _, _, _, job = _owned(folder, token)
        job.update(updated_at=time.time(), expires_at=time.time() + seconds)
        _write(folder, STATE, job)
        return job


def fail(folder, token, reason):
    from session_metadata import metadata_lock
    from review_runtime import _safe_error
    reason = _safe_error(_text(reason, 2000, '未完成原因'))
    with metadata_lock(folder):
        _, _, _, job = _owned(folder, token)
        job.update(state='failed', reason=reason, updated_at=time.time(), expires_at=0)
        _write(folder, STATE, job)
        return dict(state='failed', reason=reason)


def submit(folder, token, value):
    from session_metadata import metadata_lock
    if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')) > MAX_RESULT:
        raise ValueError('预处理结果超过 2 MB。')
    with metadata_lock(folder):
        meta, material, revision, job = _owned(folder, token)
        # Path 3: submission uses the program's current settings, never agent-provided ones.
        candidate = dict(value, analysis_context=_current_analysis_context(meta))
        result = validate_result(folder, candidate, meta, material, revision)
        from event_edits import reviewed
        correction_review = reviewed(folder, value)
        if correction_review:
            result['corrections_review'] = correction_review
        # Recheck after potentially expensive evidence validation. No old worker
        # can overwrite a newer lease, even after a filesystem watcher restart.
        _owned(folder, token)
        previous = _path(folder, RESULT)
        if previous.is_file() and not _baseline_preserved(folder, job):
            _backup_result(folder)
        result['receipt'] = dict(worker=job['worker'], completed_at=time.time(), token=token)
        if len(json.dumps(result, ensure_ascii=False).encode('utf-8')) > MAX_RESULT:
            raise ValueError('展开证据后的结果超过 2 MB，请减少重复引用。')
        _write(folder, RESULT, result)
    summary = dict(state='complete', revision=revision, events=len(result['events']),
                   questions=len(result['questions']), ideas=len(result['ideas']), instances=len(result.get('instances', [])))
    summary['standalone_page'] = refresh_standalone(folder)
    if result.get('instances'):
        # 路径 3：提交写入后在锁外核对界面编号与画面上亮着的页签（每刻约 2 秒识别），只提醒不拦截。
        from context_track import check_screens
        summary['screen_check'] = check_screens(folder, result['instances'])
        summary['statement_check'] = statement_check(result['instances'])
        if clip_spans(result):
            # 路径 3：结果写入后在锁外生成；生成失败只写进回执，判断已经提交成功，可用 clips-build 补。
            from clip_export import build_clips
            summary['clips'] = build_clips(folder, result)
    return summary


def instance_clips(instance):
    """An instance's clip spans, for the views that offer them."""
    return [dict(start=row['start'], end=row['end']) for row in instance.get('evidence') or [] if row.get('clip')]


def clip_spans(result):
    """The distinct (start, end) spans an organized result marks as clips, in time order."""
    return sorted({(row['start'], row['end']) for instance in result.get('instances') or [] for row in instance.get('evidence') or [] if row.get('clip')})


def _activity_name_source(folder):
    """Read naming context under the caller's metadata lock; never return settings."""
    meta, material, revision, _ = _ready(folder)
    try:
        raw = _load(folder, RESULT, MAX_RESULT)
    except FileNotFoundError as error:
        raise ValueError('尚无已完成的预处理结果，请先提交体验事件再整理活动类型。') from error
    job = _optional_object(folder, STATE)
    if _active_lease(job, raw):
        raise ValueError('本场次仍在预处理，请完成提交后再整理活动类型。')
    result = validate_result(folder, raw, meta, material, revision)
    digest = _file_hash(_path(folder, RESULT))
    name = meta.get('session_name') or ''
    if not isinstance(name, str):
        raise ValueError('当前场次名称格式无效。')
    previous = meta.get('activity_naming')
    previous = previous if isinstance(previous, dict) else {}
    from session_metadata import session_naming
    manual_name = session_naming(meta)['manual_name']
    if not isinstance(manual_name, str):
        raise ValueError('已保存的手动名称格式无效。')
    return meta, result, dict(version=1, session_id=meta['id'], revision=revision,
                             result_sha256=digest, expected_name=name,
                             naming_policy='separate-title-v3', manual_name=manual_name,
                             can_auto_name=not manual_name,
                             activity_naming=previous)


def refresh_standalone(folder):
    """Path 3: 独立回看.html in the session folder is written at transcription and opened without the app;
    rewrite it after a result, activity names or a calibration land, outside the metadata lock.

    The page is a copy for offline viewing: a failure is reported, never undoes the committed change."""
    try:
        from recorder import make_player
        from review_runtime import session_review_payload
        make_player(Path(folder), None, None, session_review_payload(folder))
        return 'updated'
    except Exception as error:
        return 'not_updated: ' + str(error)[:200]


def name_activities(folder, value=None, *, apply=False):
    response = _name_activities(folder, value, apply=apply)
    if apply and response.get('state') == 'complete' and not response.get('replayed'):
        refresh_standalone(folder)
    return response


def _name_activities(folder, value=None, *, apply=False):
    """Give completed events a short title and separate, traceable content details.

    The result hash fences reanalysis with unchanged materials; expected_name
    fences concurrent manual edits. The optional projection never rewrites the
    source result, ready marker, lease, media or directory.
    """
    from session_metadata import MAX_SESSION_NAME, metadata_lock
    with metadata_lock(folder):
        meta, result, context = _activity_name_source(folder)
        if value is None:
            if apply:
                raise ValueError('应用活动命名需要 --file 候选文件。')
            return context
        if (not isinstance(value, dict) or type(value.get('version')) is not int
                or value['version'] != 1):
            raise ValueError('不支持的活动命名版本。')
        for key in ('session_id', 'revision', 'result_sha256'):
            if value.get(key) != context[key]:
                raise ValueError('活动命名不属于当前场次、素材或预处理结果，请重新核对。')
        worker = _text(value.get('worker'), 160, '处理者名称')
        expected = value.get('expected_name')
        if not isinstance(expected, str):
            raise ValueError('请提供读取时的 expected_name，未命名时为空字符串。')
        known_events = {event['id'] for event in result['events']}
        activities, seen = [], set()
        for row in _rows(value.get('activities'), 32, '活动类型'):
            if not isinstance(row, dict):
                raise ValueError('活动类型须包含名称和依据事件。')
            name = _text(row.get('name'), 24, '活动类型名称')
            if any(ord(c) < 32 or ord(c) == 127 or c in '+＋【】[]' for c in name):
                raise ValueError('活动类型名称不能包含控制字符、方括号或加号。')
            if name.casefold() in seen:
                raise ValueError('活动类型重复，请合并同义类型并保留全部依据。')
            seen.add(name.casefold())
            refs = _rows(row.get('event_ids'), 300, '活动依据事件')
            if not refs or any(not isinstance(ref, str) or ref not in known_events for ref in refs):
                raise ValueError('每种活动类型至少引用一个当前预处理结果中的事件。')
            activities.append(dict(name=name, event_ids=list(dict.fromkeys(refs))))
        if not activities:
            raise ValueError('暂无有依据的活动类型，请保留未命名并说明资料限制。')
        previous = context['activity_naming']
        # Older callers can still update content labels, but cannot recreate
        # a long combined title. New callers explicitly supply a short title.
        short_title = value.get('title', previous.get('short_title', ''))
        if not isinstance(short_title, str) or len(short_title) > 60 or any(ord(c) < 32 or ord(c) == 127 for c in short_title):
            raise ValueError('概括标题最多60字，不能包含换行或控制字符。')
        short_title = short_title.strip()
        suggested = '【' + '+'.join(row['name'] for row in activities) + '】'
        proposal = dict(version=1, session_id=context['session_id'], revision=context['revision'],
                        result_sha256=context['result_sha256'], expected_name=expected,
                        worker=worker, title=short_title, activities=activities, naming_policy=context['naming_policy'])
        fingerprint = hashlib.sha256(json.dumps(proposal, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
        replayed = (previous.get('proposal_sha256') == fingerprint
                    and previous.get('display_name') == context['expected_name']
                    and previous.get('manual_name') == context['manual_name'])
        if expected != context['expected_name'] and not replayed:
            raise ValueError('场次名称已被修改，请重新读取；不会覆盖新的手动名称。')
        manual_name = context['manual_name']
        display_name = manual_name or short_title
        if len(display_name) > MAX_SESSION_NAME:
            raise ValueError('组合名称超过4096字，请精简重复内容；原名称保持不变。')
        response = dict(session_id=context['session_id'], revision=context['revision'],
                        result_sha256=context['result_sha256'], activities=activities,
                        suggested_name=suggested, session_name=display_name,
                        title=display_name or meta.get('game') or meta['id'], short_title=short_title,
                        activity_details=' + '.join(row['name'] for row in activities),
                        manual_name=manual_name, manual_name_preserved=bool(manual_name),
                        manual_summary_appended=False, replayed=replayed)
        if not apply:
            return dict(response, state='preview')
        if replayed:
            return dict(response, state='complete')
        # Validation can read a large transcript: check material and result again
        # immediately before the single metadata commit.
        if (_ready(folder)[2] != context['revision']
                or _file_hash(_path(folder, RESULT)) != context['result_sha256']):
            raise ValueError('命名期间素材或整理结果已更新，请重新核对。')
        meta['activity_naming'] = dict(proposal_sha256=fingerprint, version=1,
                                      revision=context['revision'], result_sha256=context['result_sha256'],
                                      worker=worker, activities=activities, suggested_name=suggested,
                                      short_title=short_title,
                                      naming_policy=context['naming_policy'], manual_name=manual_name,
                                      display_name=display_name, applied_name=display_name,
                                      previous_name=context['expected_name'], updated_at=time.time())
        meta.update(session_name=display_name,
                    session_name_source='manual' if manual_name else 'agent')
        if len(json.dumps(meta, ensure_ascii=False).encode('utf-8')) > 1024 * 1024:
            raise ValueError('活动分类使场次信息超过1 MB，请减少重复事件引用。')
        _write(folder, 'session.json', meta)
        return dict(response, state='complete')


def _reanalysis_status(job, raw):
    if not job.get('redo') or _committed(job, raw):
        return None
    value = dict(reason=str(job.get('redo_reason') or '')[:2000])
    if job.get('state') == 'processing':
        if _active_lease(job, raw):
            return dict(value, state='processing', expires_at=job['expires_at'])
        return dict(value, state='interrupted')
    return dict(value, state='failed', failure_reason=str(job.get('reason') or '')[:2000])


# Judgment kinds by the link of the interaction cycle that broke (skills/think-aloud-judgments); `value` is a problem
# only when negative. Results organized before 11-05 keep the legacy kinds and stay readable until they are redone.
PROBLEM_DEFECTS = ('missing_info', 'unclear_meaning', 'wrong_expectation', 'no_feedback', 'visual_hierarchy', 'blocked', 'hard_to_operate',
                   'missing_feature', 'value', 'display_error')
DESIGN_DEFECTS = PROBLEM_DEFECTS + ('observation',)
SYMPTOMS = ('goal_unclear', 'unnoticed', 'hard_to_perceive', 'not_found', 'not_understood', 'unsupported', 'cant_execute', 'costly', 'outcome_unclear', 'value')
LEGACY_KINDS = ('confusion', 'obstacle', 'cost', 'positive', 'negative', 'expectation', 'suggestion', 'self_correction', 'observation')
PROBLEM_KINDS = ('confusion', 'obstacle', 'cost', 'negative')
JUDGED_FIELDS = dict(evidence_source=('behavior', 'spoken', 'expert'), valence=('positive', 'negative', 'neutral'), intensity=(1, 2, 3),
                     owner=('ui_interaction', 'visual_hierarchy', 'copy', 'tutorial', 'system', 'input', 'implementation', 'gameplay', 'art'))
# Headline quote: the defects that stop a player first.
QUOTE_ORDER = ('blocked', 'missing_feature', 'wrong_expectation', 'missing_info', 'unclear_meaning', 'no_feedback', 'visual_hierarchy',
               'hard_to_operate', 'display_error', 'value', 'obstacle', 'cost', 'confusion', 'negative')
_FILLER = ('呃', '嗯', '哎', '啊', '哦', '好', '然后', '但是', '那', '对', '就是')


def instance_type(item):
    """A judgment's type across both generations: design_defect, or kind on results from before it."""
    return item.get('design_defect') or item.get('kind')


def is_problem(item):
    kind = instance_type(item)
    return kind in PROBLEM_DEFECTS or kind in PROBLEM_KINDS


def _judged_fields(row, defect):
    if defect not in DESIGN_DEFECTS:
        raise ValueError(f'判断实例的 design_defect 无效：取值为 {"、".join(DESIGN_DEFECTS)}。')
    judged = {}
    for field, allowed in JUDGED_FIELDS.items():
        if field in row or defect != 'observation':
            if row.get(field) not in allowed:
                raise ValueError(f'判断实例的 {field} 无效：取值为 {"、".join(map(str, allowed))}。')
            judged[field] = row[field]
    if defect == 'value' and judged['valence'] == 'positive':
        raise ValueError('正面评价不是缺陷：记成 observation，valence 填 positive，写好在哪。')
    symptom = row.get('symptom')
    if symptom is None and defect not in ('display_error', 'observation'):
        raise ValueError(f'判断实例要写 symptom（玩家卡在哪一环）：取值为 {"、".join(SYMPTOMS)}。')
    if symptom is not None:
        if symptom not in SYMPTOMS:
            raise ValueError(f'判断实例的 symptom 无效：取值为 {"、".join(SYMPTOMS)}。')
        judged['symptom'] = symptom
    secondary = row.get('secondary_defect')
    if secondary is not None:
        if secondary not in PROBLEM_DEFECTS or secondary == defect:
            raise ValueError('secondary_defect 要写另一个缺陷，不能和主缺陷相同，也不能是 observation。')
        judged['secondary_defect'] = secondary
    return judged


# Writing checks the skill asks for but prose rules do not hold reliably; reported, never blocking (like screen_check).
_HIDDEN = re.compile(r'另一条|另条|见上|见下|见同场|第\s*\d+(\.\d+)?\s*秒|OCR|理解时刻')


def statement_check(instances):
    warnings = []
    for item in instances:
        statement = str(item.get('statement') or '')
        quotes = statement.count('“')
        hidden = _HIDDEN.search(statement)
        if quotes > 3:
            warnings.append(dict(instance=item.get('id'), problem='quotes', detail=f'陈述里引了 {quotes} 处原话，只留最能说明问题的一两句'))
        if hidden:
            warnings.append(dict(instance=item.get('id'), problem='hidden_reference', detail=f'陈述里有读者看不到的“{hidden.group(0)}”'))
    return dict(checked=len(instances), warnings=warnings)


def _digest(result):
    """Small, list-ready summary of a validated result: kind counts, one verbatim quote, event titles.

    The quote is the recorder's own words, never rewritten: the first high-confidence
    problem instance in QUOTE_ORDER whose first quoted line is 8-24 characters and does not
    open with a filler word.
    """
    instances = result.get('instances') or []
    kinds = {}
    for item in instances:
        kinds[instance_type(item)] = kinds.get(instance_type(item), 0) + 1
    quote = None
    for kind in QUOTE_ORDER:
        for item in instances:
            said = (item.get('said') or [{}])[0]
            text = str(said.get('text') or '').strip()
            if (instance_type(item) == kind and is_problem(item) and item.get('confidence') == 'high' and 8 <= len(text) <= 24
                    and not text.startswith(_FILLER)):
                quote = dict(text=text, at=said.get('start'), kind=kind, instance=item.get('id'))
                break
        if quote:
            break
    titles = [str(event.get('title') or '') for event in (result.get('events') or [])[:2]]
    return dict(kinds=kinds, quote=quote, event_titles=titles)


def _status(folder, meta, validate=True, *, read_inputs=None):
    meta, material, revision, complete = _identity(folder, meta)
    try:
        marker = _load(folder, READY)
    except FileNotFoundError:
        return dict(state='none')
    has_result = _path(folder, RESULT).exists()
    try:
        job = _load(folder, STATE)
    except FileNotFoundError:
        job = {}
    if not has_result and not job:
        return dict(state='none')
    raw = _load(folder, RESULT, MAX_RESULT) if has_result else {}
    context = _analysis_context(folder, raw)
    if (not complete or marker.get('version') != VERSION
            or not _revision_matches(folder, marker.get('revision'), meta, material, revision, context)):
        return dict(state='stale', label='需重新整理', reason='素材已更新，旧整理结果已保留。')
    if has_result:
        if _revision_matches(folder, raw.get('revision'), meta, material, revision, context):
            if not validate:
                # Path 1: the session list never presents an unvalidated result as complete.
                return dict(CHECKING)
            result = validate_result(folder, raw, meta, material, revision, read_inputs=read_inputs)
            from event_edits import project
            try:
                result, editing = project(folder, result, _file_hash(_path(folder, RESULT)))
            except (OSError, ValueError, TypeError):
                editing = dict(error='手动校准记录无法读取，暂时显示原整理结果；校准文件已保留。')
            import transcript_corrections
            try:
                # Path 3: quotes gain the user-confirmed wording beside the transcript; nothing is rewritten.
                result = transcript_corrections.project(folder, result)
            except (OSError, ValueError, TypeError, KeyError):
                pass  # A damaged corrections file leaves quotes as transcribed; the file itself is kept.
            problems = sum(1 for item in result.get('instances', []) if is_problem(item))
            value = dict(state='complete', label=(f'已整理 · {problems} 个问题' if 'instances' in result
                                                  else f'已整理 · {len(result["events"])} 个体验事件'),
                         events=len(result['events']), questions=len(result['questions']),
                         ideas=len(result['ideas']), instances=len(result.get('instances', [])), result=result, editing=editing,
                         **_digest(result))
            if context is not None and context != _current_analysis_context(meta):
                value['notice'] = '整理后同步偏移／记录者已改动，整理结果里的操作时间可能有偏差'
            redo = _reanalysis_status(job, raw)
            if redo:
                value['reanalysis'] = redo
                label = '重新分析中' if redo['state'] == 'processing' else '重新分析未完成'
                value['label'] += f' · {label}，旧结果仍可回看'
            return value
    if job.get('revision') != revision:
        return dict(state='stale', label='需重新整理', reason='素材已更新，旧整理结果已保留。')
    if job.get('state') == 'processing':
        if _number(job.get('expires_at')) and job['expires_at'] > time.time():
            return dict(state='processing', label='整理中', expires_at=job['expires_at'])
        return dict(state='interrupted', label='整理未完成', reason='处理者未续期，可由外部会话重新领取。')
    return dict(state='failed', label='整理未完成', reason=str(job.get('reason') or '外部整理没有完成。')[:2000])


def _unavailable(folder):
    try:
        attempted = _path(folder, RESULT).exists() or _path(folder, STATE).exists()
    except Exception:
        attempted = False
    return dict(state='invalid', label='整理结果不可用', reason='结果格式或证据引用无效；原始录像仍可回看。') if attempted else dict(state='none')


def _expiry(value):
    return value.get('expires_at', value.get('reanalysis', {}).get('expires_at', time.time() + 86400))


def _file_stat(path):
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return [info.st_size, info.st_mtime_ns, stat.S_ISREG(info.st_mode)]


def _library_stats(folder, meta):
    """Vault files a version 2 result is checked against or projected with: issues.json, the game catalog and the
    confirmed transcript corrections."""
    from game_catalog import catalog_path
    from issue_registry import FILE
    import transcript_corrections
    vault = Path(folder).parent.parent
    try:
        catalog = _file_stat(catalog_path(vault, meta.get('game')))
    except ValueError:
        catalog = None
    return [_file_stat(vault / FILE), catalog, _file_stat(vault / transcript_corrections.FILE)]


def configure_result_store(path, version):
    """Path 4: validated results also live in the app state directory (never in the vault), so the first insight
    or review read after a restart does not re-check every reference again; another app version keeps none."""
    global _RESULT_STORE
    _RESULT_STORE = (Path(path), str(version))


def _store_file(key):
    return _RESULT_STORE[0] / (hashlib.sha256(key.encode('utf-8')).hexdigest()[:32] + '.json')


def _stored_result(key, signature):
    if _RESULT_STORE is None:
        return None
    try:
        data = json.loads(_store_file(key).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None  # A missing or partial entry only means one fresh check.
    if (isinstance(data, dict) and data.get('version') == _RESULT_STORE[1] and data.get('key') == key
            and data.get('signature') == signature and isinstance(data.get('value'), dict)):
        return data['value']
    return None


def _store_result(key, signature, value):
    # Only finished checks are kept: leases expire by the clock, and the other states are cheap to recompute.
    if _RESULT_STORE is None or value.get('state') != 'complete' or 'expires_at' in value.get('reanalysis', {}):
        return
    path = _store_file(key)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        path.parent.mkdir(exist_ok=True)  # Inside the app's state directory, never recreating a removed app root.
        tmp.write_text(json.dumps(dict(version=_RESULT_STORE[1], key=key, signature=signature, value=value),
                                  ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        pass  # An unwritable state directory only costs the next start a fresh check.
    finally:
        tmp.unlink(missing_ok=True)


def agent_status(folder):
    """The status an organising agent reads: a redo is judged independently, so the previous pass's types, quote and titles stay out,
    and its counts too while the redo is running."""
    value = {key: item for key, item in preprocessing_status(folder).items() if key not in ('kinds', 'quote', 'event_titles')}
    redo = value.get('reanalysis')
    if redo:
        value = {key: item for key, item in value.items() if key not in ('events', 'questions', 'ideas', 'instances')}
        value['label'] = '重新分析中' if redo.get('state') == 'processing' else '重新分析未完成'
    return value


def preprocessing_status(folder, meta=None, include_result=False, annotate=True, *, read_inputs=None):
    """Bounded cache: polling never re-reads an unchanged large sidecar.

    annotate adds what review and the desk draw beside the result (activity names, bugs); library queries skip it."""
    try:
        meta, material, revision, complete = _identity(folder, meta)
        stats = _stats(folder, (READY, STATE, RESULT, 'experience-event-edits.json', ANALYSIS_CONTEXT, OLD_REVOCATION))
        key = str(Path(folder).resolve())
        # Path 2: editing issues.json or the catalog through the CLI changes which tags and screens are valid.
        signature = json.dumps([revision, complete, _current_analysis_context(meta), stats,
                                _library_stats(key, meta)], sort_keys=True)
    except Exception:
        # Malformed optional output cannot suppress any recording from the UI.
        return _unavailable(folder)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == signature and cached[1] > time.time():
            value = cached[2]
        else:
            value = None
    if value is None:
        value = _stored_result(key, signature)
        if value is None:
            try:
                value = _status(folder, meta, read_inputs=read_inputs)
            except Exception:
                # Path 1: an invalid result stays invalid until one of its files changes; polling does not revalidate it.
                value = _unavailable(folder)
            _store_result(key, signature, value)
        with _CACHE_LOCK:
            _CACHE[key] = (signature, _expiry(value), value)
            _CACHE.move_to_end(key)
            while len(_CACHE) > 64:
                _CACHE.popitem(last=False)
    if not include_result:
        return deepcopy({k: v for k, v in value.items() if k != 'result'})
    value = deepcopy(value)
    if annotate and value.get('state') == 'complete':
        # Path 1: review and the desk tag a result's events with the session's activity names. The names live in
        # session.json, outside this cache, and count only while they were made for the result shown.
        digest = (value.get('editing') or {}).get('result_sha256')
        value['activities'] = current_activities(folder, meta, digest)
        # Path 1: review and the desk show bugs beside the problem kinds; the library's BUG links live outside this cache.
        value['bugs'] = current_bugs(folder, value['result'], digest)
    return value


def current_bugs(folder, result, result_sha256=None):
    """Instance id -> 'explicit' | 'suspected': the result's own bug marks, plus support links under BUG in the
    library that still point at this result. A link under a sub-issue titled 疑似… is suspected; explicit wins."""
    bugs = {row['id']: row['bug'] for row in result.get('instances') or [] if row.get('bug')}
    try:
        from issue_registry import read_links, read_registry
        vault = Path(folder).resolve().parent.parent
        issues = {row['id']: row for row in read_registry(vault)['issues']}
        links = read_links(vault)['links']
        digest = result_sha256 or _file_hash(_path(folder, RESULT))
    except (OSError, ValueError, KeyError, TypeError):
        return bugs  # An unreadable issue table leaves the session's own marks.
    ids = {row['id'] for row in result.get('instances') or []}
    for link in links:
        if (not isinstance(link, dict) or link.get('session_id') != result.get('session_id') or link.get('result_sha256') != digest
                or link.get('instance_id') not in ids or link.get('role', 'support') != 'support'):
            continue
        chain, ident = [], link.get('issue')
        while ident in issues and ident not in chain:
            chain.append(ident)
            ident = issues[ident].get('parent')
        if 'BUG' not in chain:
            continue
        level = 'suspected' if any(str(issues[i].get('title', '')).startswith('疑似') for i in chain if i != 'BUG') else 'explicit'
        if bugs.get(link['instance_id']) != 'explicit':
            bugs[link['instance_id']] = level
    return bugs


def current_activities(folder, meta, result_sha256=None):
    """Activity names with their event ids, or [] when the naming belongs to another result."""
    naming = meta.get('activity_naming') if isinstance(meta, dict) else None
    if not isinstance(naming, dict) or not isinstance(naming.get('activities'), list):
        return []
    try:
        digest = result_sha256 or _file_hash(_path(folder, RESULT))
    except (OSError, ValueError):
        return []
    if naming.get('result_sha256') != digest:
        return []
    rows = []
    for row in naming['activities']:
        if (isinstance(row, dict) and isinstance(row.get('name'), str) and row['name'].strip()
                and isinstance(row.get('event_ids'), list) and all(isinstance(ref, str) for ref in row['event_ids'])):
            rows.append(dict(name=row['name'].strip(), event_ids=list(row['event_ids'])))
    return rows


def _list_signature(folder, meta):
    """Stats only: any change to session.json, a source, a sidecar or the vault references misses."""
    folder = Path(folder)
    names = ('session.json', *FILES, OLD_REVOCATION, 'input-events.corrections.json', READY, STATE, RESULT,
             'experience-event-edits.json', ANALYSIS_CONTEXT)
    return json.dumps([STATUS_CACHE_VERSION, {name: _file_stat(folder / name) for name in names},
                       _library_stats(folder, meta)], sort_keys=True)


class StatusStore:
    """Slim list statuses kept in the app state directory, never in the vault."""

    def __init__(self, path, version):
        self.path = Path(path)
        self.version = str(version)
        self._lock = threading.Lock()
        self._entries = {}
        self._dirty = False
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict) and data.get('version') == self.version and isinstance(data.get('entries'), dict):
                # Path 5: a damaged entry is dropped instead of breaking every later save.
                self._entries = {key: entry for key, entry in data['entries'].items()
                                 if isinstance(entry, list) and len(entry) == 3 and isinstance(entry[2], dict)}
        except (OSError, ValueError):
            # Path 4/5: a missing, partial or older-version cache only means a fresh check.
            pass

    def get(self, key, signature):
        with self._lock:
            entry = self._entries.get(key)
        if (isinstance(entry, list) and len(entry) == 3 and entry[0] == signature
                and (entry[1] is None or _number(entry[1]) and entry[1] > time.time())
                and isinstance(entry[2], dict)):
            return deepcopy(entry[2])
        return None

    def put(self, key, signature, value):
        value = {k: v for k, v in value.items() if k != 'result'}
        with self._lock:
            entry = self._entries.get(key)
            if value.get('state') == 'checking' and entry and entry[0] == signature:
                # A poll racing the background check keeps the check's answer.
                return
            self._entries.pop(key, None)
            # Only leases expire; every other status changes only with a file in the signature.
            expiry = value.get('expires_at', value.get('reanalysis', {}).get('expires_at'))
            self._entries[key] = [signature, expiry, value]
            while len(self._entries) > 2000:
                self._entries.pop(next(iter(self._entries)))
            self._dirty = True

    def save(self):
        with self._lock:
            if not self._dirty:
                return
            entries = {key: entry for key, entry in self._entries.items() if entry[2].get('state') != 'checking'}
            content = json.dumps(dict(version=self.version, entries=entries), ensure_ascii=False)
            self._dirty = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            tmp.write_text(content, encoding='utf-8')
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)


def list_status(folder, meta, store):
    """Session-list status without validating a result: (value, needs_check)."""
    key = str(folder)
    try:
        signature = _list_signature(folder, meta)
    except Exception:
        # Path 5: a file the signature cannot stat gets the same answer as the full status.
        return preprocessing_status(folder, meta), False
    value = store.get(key, signature)
    if value is None:
        try:
            # Path 1: a worker may rewrite session.json during the scan; read it after the
            # signature so any later write misses instead of caching an older answer.
            value = _status(folder, _load(folder, 'session.json', 1024 * 1024), validate=False)
        except Exception:
            value = _unavailable(folder)
        # Polls during the check reuse the same answer instead of re-reading the result.
        store.put(key, signature, value)
    return value, value.get('state') == 'checking'


def warm_status(folder, store):
    """Full validation for one listed session, recorded under the signature read before it."""
    signature = _list_signature(folder, _load(folder, 'session.json', 1024 * 1024))
    meta = _load(folder, 'session.json', 1024 * 1024)
    store.put(str(folder), signature, preprocessing_status(folder, meta))
