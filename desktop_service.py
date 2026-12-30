"""Thread-safe desktop bridge. Only native capture/worker acknowledgements are success.

The service never accepts arbitrary session paths, returns credentials, or starts
capture with a synthetic source. UI polling is read-only; a single admitted job
owns OBS mutations, including periodic health checks. A separate serial queue
owns per-session processing and never writes foreground recording activity.
"""
from copy import deepcopy
from pathlib import Path
from app_paths import installation_root, open_externally, vocabulary_dir
import importlib.util
import json
import os
import re
import shutil
import threading
import time
import webbrowser
import tempfile
import uuid
from obsws_python.error import OBSSDKError
from websocket import WebSocketException

import recorder
from hotword_files import (merge_files, split_words, validate_words, compile_hotword_snapshots,
                           read_dictionary_snapshots, bundled_dictionary_snapshots,
                           SOGOU_DICTIONARIES)
from model_manager import ModelManager
from ocr_component import OcrComponent
from portable_config import load_settings, stored_settings, default_vault_path
from processing import process_isolated
import secret_store
import vocabulary_agent


PUBLIC_KEYS = ('game', 'vault', 'preset', 'encoder', 'source', 'window', 'monitor', 'mic',
               'language', 'hotwords', 'hotword_files', 'hotword_manual',
               'transcription_provider', 'record_inputs', 'mic_alert', 'video_insertion', 'playtest_of', 'playtest_target', 'configured')
EDITABLE_KEYS = set(PUBLIC_KEYS) - {'configured'}
PRESET_KEYS = ('preset', 'source', 'window', 'monitor', 'mic', 'language', 'hotwords',
               'hotword_files', 'hotword_manual', 'record_inputs')
# Settings shared by every game. Each game keeps only its name, window, folder and its own vocabulary;
# saving general settings writes these keys into every game so recording keeps reading one preset.
GENERAL_KEYS = ('source', 'monitor', 'mic', 'preset', 'encoder', 'language', 'transcription_provider', 'record_inputs',
                'mic_alert', 'video_insertion')
SUSPECT_STATES = {'录制中', '启动中', '保存中'}
READINESS_MAX_AGE = 15
# The two analysis skills' install steps; the in-app usage guide links here.
SKILL_GUIDE = 'https://github.com/Elkhiffa/think-aloud-recorder/blob/main/docs/agent-integration.md#skill-安装与更新'
# How a game's interface path recognition rules are written; linked from first-run setup and Settings > 游戏.
LAYOUT_GUIDE = 'https://github.com/Elkhiffa/think-aloud-recorder/blob/main/docs/layouts/README.md'


_CHIMES = {}


def _start_chime(*, loss=False):
    """Short, quiet in-memory WAVs. A falling double beep distinguishes a mic warning."""
    if loss not in _CHIMES:
        import io
        import math
        import struct
        import wave
        rate, samples = 44100, []
        pulses = ((0., 940., .11), (.14, 530., .15)) if loss else ((0., 659.25, .12), (.07, 880., .14))
        for start, frequency, length in pulses:
            offset = int(start * rate)
            for index in range(int(length * rate)):
                t = index / rate
                envelope = min(1.0, t / .012) * math.exp(-t / (length / 3.2))
                value = .12 * envelope * math.sin(2 * math.pi * frequency * t)
                while len(samples) <= offset + index:
                    samples.append(0.0)
                samples[offset + index] += value
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(b''.join(struct.pack('<h', int(max(-1.0, min(1.0, value)) * 32767))
                                        for value in samples))
        _CHIMES[loss] = buffer.getvalue()
    return _CHIMES[loss]


def ok(data=None):
    return {'ok': True, 'data': data}


class VaultReuseRequired(ValueError):
    pass


class _ReadinessPaused(Exception):
    """Stop automatic OBS work at an I/O boundary; cleanup remains allowed."""


class DesktopService:
    def __init__(self, root=None):
        self.root = Path(root or recorder.ROOT).resolve()
        self._default_hotword_files = bundled_dictionary_snapshots(self.root)
        self._lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._inventory_lock = threading.Lock()
        self._inventory_thread = None
        self._inventory_automatic = False
        self._shutdown_lock = threading.Lock()
        self._obs_shutdown_result = None
        self._readiness_thread = None
        self._readiness_pending = False
        self._dialog_open = False
        self._startup_launch_attempted = False
        self._window = None
        self._main_foreground_probe = lambda: False
        self._main_activation_generation = 0
        self._automatic_readiness = threading.local()
        self._timing = threading.local()
        self._job = None
        self._background_jobs = {}
        self._background_history = {}
        self._background_thread = None
        self._active = None
        self._exit_pending = False
        self._update_installing = False
        self._update_commit = False
        self._update_install_error = None
        self._update_pending_cancel = None
        self._update_thread = None
        self._update_review_count = lambda: 0
        self._update_close_windows = None
        self._review_opener = None
        self._insight_opener = None
        self._review_opening = 0
        self._uncertain_ids = set()
        self._obs_uncertain = False
        self._closed = threading.Event()
        self._devices = {'mic': [], 'window': [], 'monitor': []}
        self._device_defaults = {'monitor': '', 'mic': ''}
        self._device_refresh = None
        self._device_inventory = dict(id=None, state='idle', error='', checked_at=None, window_selection=None)
        self._device_labels = {'mic': {}, 'window': {}, 'monitor': {}}
        self._readiness = dict(ready=False, checking=True, errors=[], checked_at=None)
        self._warm_lock = threading.Lock()
        self._warm_thread = None
        self._warm_pending = []
        self._warm_queued = set()
        self._cfg = load_settings(self.root)
        self._cfg.setdefault('transcription_provider', 'later')
        self._cfg.setdefault('record_inputs', False)
        self._cfg.pop('obsidian_exe', None)
        self._initialize_presets()
        self._config_file_revision = (vocabulary_agent.file_digest(self.root / 'config.json')
                                      if (self.root / 'config.json').exists() else None)
        self._model = ModelManager(self.root)
        self._ocr = OcrComponent(self.root)
        # The development runtime has rapidocr itself; the settings row then says so instead of offering a download.
        self._ocr_builtin = importlib.util.find_spec('rapidocr_onnxruntime') is not None
        self._component_sync = None
        from updater import UpdateManager
        self._updates = UpdateManager(self.root)
        import agent_protocol
        # Path 4: an upgraded app does not trust statuses checked by older validation rules.
        checked_by = f"{agent_protocol.STATUS_CACHE_VERSION}:{self._updates.snapshot().get('current_version')}"
        self._status_store = agent_protocol.StatusStore(self.root / 'state/preprocessing-status.json', checked_by)
        agent_protocol.configure_result_store(self.root / 'state/results', checked_by)
        self._activity = dict(busy=False, kind='idle', status='待开始', detail='',
                              active_id=None, elapsed_seconds=0)
        self._launch('recovery', self._startup, status='检查上次场次')
        self._monitor = threading.Thread(target=self._monitor_loop, daemon=True,
                                         name='recording-health')
        self._monitor.start()

    def set_window(self, window):
        self._window = window
        return ok()

    def set_main_foreground_probe(self, probe):
        self._main_foreground_probe = probe

    def _main_is_foreground(self):
        try:
            return not self._closed.is_set() and self._main_foreground_probe() is True
        except Exception:
            return False

    def main_activation_changed(self):
        with self._lock:
            self._main_activation_generation += 1
        if self._main_is_foreground():
            # Coming back from the game re-checks quietly: the record block keeps the last completed check until
            # this one ends, so returning to the window never flashes "cannot record".
            self._request_readiness(invalidate=True, quiet=True)
        else:
            self._defer_readiness()

    def _automatic_probe_allowed(self):
        if not getattr(self._automatic_readiness, 'foreground_only', False):
            return True
        generation = getattr(self._automatic_readiness, 'generation', None)
        if not self._main_is_foreground():
            return False
        with self._lock:
            return generation == self._main_activation_generation

    def _defer_readiness(self):
        with self._lock:
            if self._inventory_automatic:
                self._invalidate_device_inventory()
            # Path 1: idle OBS checks pause while the main window is not in front (lock-time OBS crash, da48e73).
            # When that is why, the home page keeps the last completed check (a check cut short by the focus
            # change does not replace it), unless the settings it checked have changed since. Any other
            # cancellation (a device refresh, a newer check) still leaves no result. Returning to the window
            # checks again and Start always runs its own full check, so a deferred "ready" never starts a recording.
            settings, last = getattr(self, '_last_readiness', (None, None))
            if last is not None and settings == self._settings_key() and not self._main_is_foreground():
                self._readiness = dict(deepcopy(last), checking=False, deferred=True)
            else:
                self._readiness = dict(ready=False, checking=False, errors=[], checked_at=None, deferred=True)
            return deepcopy(self._readiness)

    def _settings_key(self):
        return json.dumps(self._cfg, sort_keys=True, ensure_ascii=False, default=str)

    def _run_automatic_readiness(self, *, invalidate=True, generation=None):
        if generation is None:
            with self._lock:
                generation = self._main_activation_generation
        self._automatic_readiness.generation = generation
        self._automatic_readiness.foreground_only = True
        try:
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            # Device identities do not depend on an OBS socket or launch. Keep
            # this read-only evidence available even when engine setup fails.
            with self._lock:
                inventory_id = None
                if (not self._closed.is_set() and not self._exit_pending and self._active is None
                        and not self._obs_uncertain and not self._uncertain_ids
                        and self._device_inventory['state'] != 'running'):
                    inventory_id = self._begin_device_inventory(automatic=True)
            if inventory_id:
                self._read_device_inventory(inventory_id, automatic=True)
                self._mark('inventory')
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            self._initialize_obs_once()
            self._mark('obs_initialize')
            return self._update_readiness(invalidate=invalidate)
        finally:
            self._automatic_readiness.foreground_only = False
            self._automatic_readiness.generation = None

    def _mark(self, name):
        timer = getattr(self._timing, 'timer', None)
        if timer is not None:
            timer.mark(name)

    def _record_timing(self, kind, timer, **extra):
        """Append one line of stage durations to state/timings.jsonl for latency diagnosis."""
        import json
        from datetime import datetime
        line = json.dumps(dict(at=datetime.now().astimezone().isoformat(timespec='seconds'), kind=kind, **extra, **timer.summary()),
                          ensure_ascii=False)
        path = self.root / 'state/timings.jsonl'
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Path 5: a long-running install keeps a bounded diagnostic file.
            if path.is_file() and path.stat().st_size > 512 * 1024:
                path.write_text(line + '\n', encoding='utf-8')
            else:
                with path.open('a', encoding='utf-8') as handle:
                    handle.write(line + '\n')
        except OSError:
            # Path 5: an unwritable state folder never affects readiness or recording.
            pass

    def _safe_text(self, value):
        text = str(value or '')
        password = self._cfg.get('password')
        if password:
            text = text.replace(str(password), '[已隐藏]')
        port = self._cfg.get('port')
        if port:
            text = re.sub(r'(?<!\d)' + re.escape(str(port)) + r'(?!\d)', '[端口已隐藏]', text)
        # Cloud exceptions can contain headers or signed upload URLs. Neither is
        # useful in a desktop snapshot. Credentials themselves are never cached.
        text = re.sub(r'(?i)\b(?:sk|dsk)-[\w-]+', '[已隐藏]', text)
        text = re.sub(r'(?i)(authorization|api[_ -]?key|password|token)\s*[:=]\s*\S+', r'\1=[已隐藏]', text)
        text = re.sub(r'https?://\S+\?\S+', '[临时链接已隐藏]', text)
        return text[:3000]

    def _error(self, error):
        result = {'ok': False, 'error': self._safe_text(error)}
        if isinstance(error, VaultReuseRequired):
            result['code'] = 'VAULT_REUSE_REQUIRED'
        return result

    def _progress(self, text, *, status=None):
        with self._lock:
            self._activity['detail'] = self._safe_text(text)
            if status:
                self._activity['status'] = status

    def _guard(self, allow_active=False, allow_uncertain=False, allow_closing=False):
        if self._closed.is_set() or (self._exit_pending and not allow_closing):
            raise RuntimeError('应用正在关闭。')
        if self._activity['busy']:
            raise RuntimeError('当前操作尚未结束，请稍候。')
        if self._dialog_open:
            raise RuntimeError('请先完成当前文件选择。')
        if self._active is not None and not allow_active:
            raise RuntimeError('当前场次仍在录制或等待确认停止，请先结束录制。')
        if (self._uncertain_ids or self._obs_uncertain) and not allow_uncertain and not allow_active:
            raise RuntimeError('上次录制状态尚未确认。请打开录制预设，重新检查录制状态，避免覆盖仍在进行的录制。')

    def _launch(self, kind, operation, *, status=None, allow_active=False, allow_uncertain=False):
        with self._lock:
            try:
                self._guard(allow_active, allow_uncertain, allow_closing=kind == 'saving')
            except Exception as error:
                return self._error(error)
            self._invalidate_device_inventory(running_only=True)
            self._activity.update(busy=True, kind=kind, status=status or '处理中', detail='')
            self._readiness.update(ready=False)

            def work():
                try:
                    with self._operation_lock:
                        operation()
                except Exception as error:
                    self._progress(error, status='操作未完成')
                finally:
                    with self._lock:
                        self._activity['busy'] = False
                        self._activity['kind'] = 'recording' if self._active else 'idle'
                        self._activity['active_id'] = self._active.meta['id'] if self._active else None
                        if self._active is not None:
                            self._readiness.update(ready=False, checking=False)
                        elif kind in ('saving', 'recovery'):
                            # Resume the next-recording CTA immediately after
                            # native stop, rather than waiting for the 5s poll.
                            self._request_readiness(invalidate=True)

            self._job = threading.Thread(target=work, daemon=True, name='desktop-' + kind)
            self._job.start()
            return ok({'started': True})

    def _public_config(self):
        result = {key: deepcopy(self._cfg.get(key, '')) for key in PUBLIC_KEYS}
        result['record_inputs'] = self._cfg.get('record_inputs') is True
        result['vault'] = str(Path(self._cfg['vault']).resolve())
        result['configured'] = bool(self._cfg.get('configured'))
        result['vocabulary_revision'] = vocabulary_agent.revision(self._cfg)
        result['general_hotword_files'] = self._general_files()
        result['game_hotword_files'] = self._game_files(self._cfg)
        result['library_root'] = self._cfg.get('library_root', '')
        result['games'] = {
            name: {key: deepcopy(values[key]) for key in PRESET_KEYS if key in values}
            for name, values in self._cfg.get('games', {}).items()
            if isinstance(name, str) and isinstance(values, dict)
        }
        return result

    def _initialize_presets(self):
        self._cfg.setdefault('encoder', 'nvenc')
        self._cfg.setdefault('mic_alert', 'sound')
        self._cfg.setdefault('video_insertion', 'auto')
        self._normalize_input_choice(self._cfg)
        self._normalize_hotword_config(self._cfg)
        migrated = 'presets' not in self._cfg
        if migrated:
            self._cfg['presets'] = {}
            self._cfg['active_preset_id'] = None
            if self._cfg.get('configured'):
                self._cfg['presets']['legacy'] = self._preset_snapshot(self._cfg)
                self._cfg['active_preset_id'] = 'legacy'
        for value in self._cfg['presets'].values():
            # Games saved before 跑测验收 existed lack these keys; without them, switching back from a
            # playtest game would keep its values.
            value.setdefault('playtest_of', '')
            value.setdefault('encoder', 'nvenc')
            value.setdefault('mic_alert', self._cfg['mic_alert'])
            value.setdefault('video_insertion', self._cfg['video_insertion'])
            value.setdefault('playtest_target', '')
            self._normalize_input_choice(value)
            self._normalize_hotword_config(value)
            if value.get('vault') and not Path(value['vault']).is_absolute():
                value['vault'] = str((installation_root(self.root) / value['vault']).resolve())
        ident = self._cfg.get('active_preset_id')
        selected = self._cfg['presets'].get(ident)
        if selected:
            self._cfg['record_inputs'] = False
            self._cfg.update({key: deepcopy(selected[key]) for key in PUBLIC_KEYS if key in selected})
        else:
            self._cfg['active_preset_id'] = None
            self._cfg['configured'] = False
            self._cfg['record_inputs'] = False
        if migrated and (self.root / 'config.json').exists():
            self._persist(self._cfg)

    @staticmethod
    def _normalize_input_choice(cfg):
        # Capture is opt-in for this exact preset, never inherited from another
        # active preset or from a value saved before this setting existed.
        cfg['record_inputs'] = cfg.get('record_inputs') is True

    @staticmethod
    def _normalize_hotword_config(cfg):
        if 'hotword_files' not in cfg and 'hotword_manual' not in cfg:
            files, manual = [], cfg.get('hotwords', '')
        else:
            files, manual = cfg.get('hotword_files', []), cfg.get('hotword_manual', '')
        # Loading old presets does not newly reject them under provider-specific
        # limits; selecting/saving a provider performs that validation below.
        cfg.update(compile_hotword_snapshots(files, manual, qwen=False))

    @staticmethod
    def _preset_snapshot(cfg):
        name = cfg.get('game') or '自由探索'
        return {**{key: deepcopy(cfg.get(key, '')) for key in PUBLIC_KEYS},
                'record_inputs': cfg.get('record_inputs') is True,
                'name': name + ' 跑测验收' if cfg.get('playtest_of') else name}

    def _persist(self, cfg):
        stored = stored_settings(self.root, deepcopy(cfg))
        recorder.write(self.root / 'config.json', stored)
        self._config_file_revision = vocabulary_agent.file_digest(self.root / 'config.json')

    def _vocabulary_request(self, payload):
        """Private agent bridge; UI/recording jobs remain the settings authority."""
        with self._lock:
            try:
                if not isinstance(payload, dict) or payload.get('action') not in ('status', 'preview', 'apply'):
                    raise vocabulary_agent.VocabularyError('INVALID_REQUEST', '未知的词库操作。')
                if self._closed.is_set() or self._exit_pending:
                    raise vocabulary_agent.VocabularyError('APP_CLOSING', '应用正在关闭，请在下次启动后重试。')
                action = payload['action']
                allowed = {'action', 'plan'} if action == 'apply' else {'action', 'preset_id', 'sources'}
                if set(payload) - allowed:
                    raise vocabulary_agent.VocabularyError('INVALID_REQUEST', '词库请求包含不支持的字段。')
                if vocabulary_agent.file_digest(self.root / 'config.json') != self._config_file_revision:
                    raise vocabulary_agent.VocabularyError('CONFIG_CHANGED', '配置文件被外部修改，请重启应用读取后再预览。')
                ident, sources = payload.get('preset_id'), payload.get('sources', [])
                if action == 'status':
                    result = vocabulary_agent.status(self.root, self._cfg, ident, sources)
                elif action == 'preview':
                    result, _ = vocabulary_agent.preview(self.root, self._cfg, ident, sources)
                else:
                    # Never wait for, cancel, or seize a recorder/OBS operation.
                    if not self._operation_lock.acquire(blocking=False):
                        raise vocabulary_agent.VocabularyError('BUSY', '应用正在处理操作，请稍后重试同一计划。')
                    try:
                        try:
                            self._guard()
                        except RuntimeError as error:
                            raise vocabulary_agent.VocabularyError('BUSY', str(error)) from error
                        plan = payload.get('plan')
                        cfg, changed = vocabulary_agent.apply_plan(self.root, self._cfg, plan)
                        if changed:
                            self._persist_vocabulary(cfg, plan['preset_id'])
                            self._cfg = cfg
                        # Read the actual saved snapshot back, without returning config/secrets.
                        ident = plan['preset_id']
                        saved = recorder.read(self.root / 'config.json')
                        read_back = vocabulary_agent.describe(saved, ident)
                        effective = vocabulary_agent.describe(self._cfg, ident)
                        if read_back != effective:
                            raise vocabulary_agent.VocabularyError('READBACK_FAILED', '保存后回读不一致，请停止重试并检查安装。')
                        result = dict(plan_id=plan['plan_id'], changed=changed, saved=read_back,
                                      effective=effective, applies_to='future_recordings',
                                      historical_sessions_changed=False, transcription_started=False)
                    finally:
                        self._operation_lock.release()
                return ok(result)
            except Exception as error:
                result = self._error(error)
                result['code'] = getattr(error, 'code', 'VOCABULARY_ERROR')
                return result

    def _persist_vocabulary(self, cfg, ident):
        # Preserve the exact stored values for every unrelated setting, including
        # relative paths; a refresh is not a full settings migration/save.
        import hashlib
        import json
        path = self.root / 'config.json'
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self._config_file_revision:
            raise vocabulary_agent.VocabularyError('CONFIG_CHANGED', '配置已被外部修改，请重新启动后预览。')
        saved = json.loads(raw)
        for key in vocabulary_agent.FIELDS:
            saved['presets'][ident][key] = deepcopy(cfg['presets'][ident][key])
            if ident == cfg.get('active_preset_id'):
                saved[key] = deepcopy(cfg[key])
        recorder.write(path, saved)
        self._config_file_revision = vocabulary_agent.file_digest(path)

    def _preset_list(self):
        return [dict(id=ident, name=value.get('name', value.get('game', '')), vault=value.get('vault', ''),
                     window=value.get('window', ''), game_hotword_files=self._game_files(value),
                     game=value.get('game', ''), playtest_of=value.get('playtest_of', ''))
                for ident, value in self._cfg.get('presets', {}).items()]

    def _session_paths(self):
        return {ident: path for ident, (path, _) in self._session_entries().items()}

    def _session_entries(self, vault=None, first_default=None):
        """Session folders with the metadata read while scanning them."""
        vault = Path(self._cfg['vault'] if vault is None else vault).resolve()
        if self._first_default_vault(vault) if first_default is None else first_default:
            # Merely proposing a shared sibling folder is not permission to
            # enumerate, recover or adopt another installation's sessions.
            return {}
        base = (vault / '场次').resolve()
        result = {}
        if base.parent != vault:
            return result
        for file in base.glob('*/session.json'):
            try:
                directory = file.parent.resolve()
                if directory.parent != base or file.resolve().parent != directory:
                    continue
                meta = recorder.read(file)
                if not isinstance(meta, dict):
                    continue
                ident = meta.get('id')
                if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ident):
                    continue
                if ident in result:
                    # Ambiguous IDs must not choose a different session by chance.
                    result[ident] = None
                else:
                    result[ident] = (directory, meta)
            except (OSError, ValueError, TypeError):
                continue
        return {ident: entry for ident, entry in result.items() if entry is not None}

    def _session(self, ident):
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ident):
            raise ValueError('请从当前资料库选择有效场次。')
        path = self._visible_session_paths().get(ident)
        if path is None:
            raise ValueError('场次不存在、编号重复或不属于当前资料库。')
        return recorder.Session(path)

    def _visible_session_paths(self, paths=None, jobs=None):
        """Current vault plus trusted paths already admitted to this app's queue."""
        paths = self._session_paths() if paths is None else dict(paths)
        jobs = [*self._background_jobs.values(), *self._background_history.values()] if jobs is None else jobs
        ambiguous = set()
        for job in jobs:
            ident, path = job['session_id'], job['path']
            if ident in paths and paths[ident] != path:
                ambiguous.add(ident)
            elif ident not in ambiguous and path.resolve() == path and (path / 'session.json').is_file():
                paths[ident] = path
        return {ident: path for ident, path in paths.items() if ident not in ambiguous}

    def _background_for(self, path):
        return next((job for job in self._background_jobs.values() if job['path'] == path.resolve()), None)

    @staticmethod
    def _job_summary(job):
        return {key: job[key] for key in ('id', 'session_id', 'game', 'state', 'detail')}

    @staticmethod
    def _contained_file(session, name):
        file = (session.path / name).resolve()
        if not file.is_relative_to(session.path.resolve()) or not file.is_file():
            raise ValueError('场次文件不存在或不属于此场次。')
        return file

    def _insight_summary(self):
        """Top-level insight count and newest report for the main page; re-read only when files change."""
        try:
            vault = Path(self._cfg['vault']).resolve()
            issues, reports = vault / 'issues.json', vault / '洞察'
            key = (str(vault), issues.stat().st_mtime_ns if issues.is_file() else 0,
                   reports.stat().st_mtime_ns if reports.is_dir() else 0)
            cached = getattr(self, '_insight_cache', None)
            if cached and cached[0] == key:
                return cached[1]
            from insight_report import list_reports
            from issue_registry import read_registry
            top = [row for row in read_registry(vault)['issues'] if not row.get('parent') and row.get('status') != 'dismissed']
            latest = (list_reports(vault) or [None])[0]
            value = dict(insights=len(top), latest=dict(name=latest['name'], modified=latest['modified']) if latest else None)
        except Exception:
            value = dict(insights=0, latest=None)
            key = None
        self._insight_cache = (key, value)
        return value

    def get_state(self):
        try:
            # Path 1: only in-memory state is read under the lock, so a slow
            # library scan never delays stop, the microphone meter or health checks.
            with self._lock:
                vault = self._cfg['vault']
                first_default = self._first_default_vault(vault)
                jobs = {str(job['path']): self._job_summary(job) for job in self._background_jobs.values()}
                job_paths = [dict(session_id=job['session_id'], path=job['path'])
                             for job in [*self._background_jobs.values(), *self._background_history.values()]]
                history = {key: self._job_summary(job) for key, job in self._background_history.items()}
                active_path = self._active.path.resolve() if self._active else None
                activity = dict(self._activity)
                if self._active:
                    activity['active_id'] = self._active.meta['id']
                    activity['encoder'] = self._active.meta.get('encoder')
                    activity['elapsed_seconds'] = max(0, time.time() - self._active.meta.get('started', time.time()))
                else:
                    activity['elapsed_seconds'] = 0
                model = self._model.status()
                model = {key: model.get(key) for key in ('state', 'model', 'path', 'downloaded_bytes',
                         'total_bytes', 'error', 'source', 'revision')}
                model['error'] = self._safe_text(model.get('error'))
                ocr = self._ocr.status()
                ocr = {key: ocr.get(key) for key in ('state', 'downloaded_bytes', 'total_bytes', 'error', 'revision')}
                ocr['error'] = self._safe_text(ocr.get('error'))
                ocr['builtin'] = self._ocr_builtin
                state = dict(config=self._public_config(), closing=self._exit_pending, app_dir=str(self.root),
                             insight=self._insight_summary(),
                             updates=self._update_snapshot(model),
                             default_vault=self._default_vault(),
                             default_hotword_files=deepcopy(self._default_hotword_files),
                             readiness=self._visible_readiness(),
                             presets=self._preset_list(), active_preset_id=self._cfg.get('active_preset_id'),
                             background_jobs=list(jobs.values()),
                             activity=activity, devices=deepcopy(self._devices), model=model, ocr=ocr,
                             device_defaults=deepcopy(self._device_defaults),
                             device_refresh=deepcopy(self._device_refresh),
                             device_inventory=deepcopy(self._device_inventory),
                             component_sync=deepcopy(self._component_sync))
            from agent_protocol import list_status
            from session_metadata import acceptance, session_presentation, voice_notice
            entries = self._session_entries(vault, first_default)
            visible = self._visible_session_paths({ident: path for ident, (path, _) in entries.items()}, job_paths)
            current_vault = Path(vault).resolve()
            sessions, unchecked = [], set()
            for ident, path in visible.items():
                try:
                    entry = entries.get(ident)
                    meta = entry[1] if entry and entry[0] == path else recorder.read(path / 'session.json')
                    media = meta.get('media', {})
                    if not isinstance(media, dict):
                        media = {}
                    preprocessing, needs_check = list_status(path, meta, self._status_store)
                    if needs_check:
                        unchecked.add(str(path))
                    video = path / '录像.mp4'
                    sessions.append(dict(id=ident, game=meta.get('game', ''),
                                         **session_presentation(meta), voice_notice=voice_notice(meta),
                                         preprocessing=preprocessing,
                                         can_review=video.is_file() and video.resolve().parent == path
                                             and active_path != path,
                                         created=meta.get('created', ''), state=meta.get('state', ''),
                                         duration=media.get('duration', 0),
                                         segments=meta.get('segments', 0),
                                         warning=self._safe_text(meta.get('warning')),
                                         error=self._safe_text(meta.get('error')),
                                         path=str(path), test=bool(meta.get('test')), **acceptance(meta),
                                         in_current_vault=path.parent.parent == current_vault,
                                         background_job=jobs.get(str(path)),
                                         background_result=history.get(str(path))))
                except (OSError, ValueError, TypeError):
                    continue
            sessions.sort(key=lambda item: item['created'], reverse=True)
            if unchecked:
                self._warm_statuses([Path(item['path']) for item in sessions if item['path'] in unchecked])
            state.update(sessions=sessions,
                         capabilities=dict(cloud_key=self._has_key(),
                             obs=(self.root / 'tools/obs/bin/64bit/obs64.exe').is_file(),
                             local_model=model['state'] == 'ready'))
            return ok(state)
        except Exception as error:
            return self._error(error)

    def _warm_statuses(self, paths):
        """Validate listed results on one background thread, newest first."""
        with self._warm_lock:
            for path in paths:
                if path not in self._warm_queued:
                    self._warm_queued.add(path)
                    self._warm_pending.append(path)
            if self._warm_thread is None and self._warm_pending and not self._closed.is_set():
                self._warm_thread = threading.Thread(target=self._warm_loop, daemon=True, name='status-warmer')
                self._warm_thread.start()

    def _warm_paused(self):
        # Path 1: startup recovery, readiness, recording start and saving keep
        # the interpreter for OBS and input listeners; checking resumes after them.
        with self._lock:
            return self._active is not None or bool(self._activity.get('busy'))

    def _warm_loop(self):
        from agent_protocol import warm_status
        checked = 0
        try:
            while not self._closed.is_set():
                if self._warm_paused():
                    self._closed.wait(.5)
                    continue
                with self._warm_lock:
                    if not self._warm_pending:
                        break
                    path = self._warm_pending.pop(0)
                try:
                    warm_status(path, self._status_store)
                except (OSError, ValueError, TypeError):
                    # Path 5: a session moved or locked mid-check stays "checking"; the next poll queues it again.
                    pass
                finally:
                    with self._warm_lock:
                        self._warm_queued.discard(path)
                checked += 1
                if checked % 10 == 0:
                    self._save_status_store()
        finally:
            with self._warm_lock:
                self._warm_thread = None
                self._warm_queued.difference_update(self._warm_pending)
                self._warm_pending.clear()
            self._save_status_store()

    def _save_status_store(self):
        try:
            self._status_store.save()
        except OSError:
            # Path 5: an unwritable state folder only means the next launch checks again.
            pass

    def _has_key(self):
        return secret_store.has_key(directory=self.root / 'state/secrets')

    def get_microphone_state(self):
        """Fast cached read; no device access, session scanning or OBS requests."""
        with self._lock:
            session = self._active
            if session is None:
                return ok(dict(state='idle', level=0, session_id=None))
            if session.meta.get('narration') is False:
                return ok(dict(state='none', level=0, session_id=session.meta['id']))
            mic = session.meta.get('settings', {}).get('mic', '')
            label = self._device_labels['mic'].get(mic) or next(
                (item.get('itemName') for item in self._devices['mic'] if item.get('itemValue') == mic), None)
            return ok(dict(session.microphone_state(), session_id=session.meta['id'],
                           name=label or '当前预设的麦克风'))

    def _startup(self):
        self._recover()
        with self._lock:
            self._activity['kind'] = 'devices'
        self._run_automatic_readiness()

    def _initialize_obs_once(self):
        if not self._automatic_probe_allowed():
            return
        with self._lock:
            initialize = (not self._closed.is_set() and not self._startup_launch_attempted and self._cfg.get('configured')
                          and self._cfg.get('active_preset_id') and self._active is None
                          and not self._obs_uncertain and not self._uncertain_ids)
        if not initialize or not (self.root / 'tools/obs/bin/64bit/obs64.exe').is_file():
            return
        with self._lock:
            # The filesystem check can outlast a foreground interval. Reserve
            # the one-shot attempt only when this generation can still connect.
            if (not self._automatic_probe_allowed() or self._closed.is_set()
                    or self._startup_launch_attempted or self._active is not None
                    or self._obs_uncertain or self._uncertain_ids):
                return
            self._startup_launch_attempted = True
        if not self._closed.is_set():
            try:
                # The existing client connects before considering a launch and
                # never launches another instance after a readiness failure.
                with recorder.obs_connection(launch=True, progress=self._progress,
                                             continue_if=self._automatic_probe_allowed):
                    pass
            except recorder.ObsOperationCancelled:
                # An interrupted handshake has not used the startup attempt.
                # If OBS was already spawned, its ownership receipt makes the
                # next activation reconnect to that same child.
                with self._lock:
                    self._startup_launch_attempted = False
            except Exception:
                # The following actual probe supplies the actionable readiness
                # error. Routine checks never repeat this automatic launch.
                pass
        with self._lock:
            if initialize and self._activity['status'] == '待开始':
                self._activity['detail'] = ''

    def _readiness_is_fresh(self):
        checked = self._readiness.get('checked_at')
        return (self._readiness.get('ready') is True and isinstance(checked, (int, float))
                and 0 <= time.time() - checked <= READINESS_MAX_AGE)

    def _visible_readiness(self):
        result = deepcopy(self._readiness)
        quiet = result.pop('quiet', False)
        if result.pop('deferred', False) and not result['checking']:
            # The game is in front: show the last check as it was, not as expired.
            result['deferred'] = True
            return result
        settings, last = getattr(self, '_last_readiness', (None, None))
        if quiet and result['checking'] and last is not None and settings == self._settings_key():
            # Back from the game, the re-check runs quietly; the block keeps the last completed check meanwhile.
            return dict(deepcopy(last), checking=False)
        if result['ready'] and not self._readiness_is_fresh():
            result['ready'] = False
            result['checking'] = bool(self._readiness_thread and self._readiness_thread.is_alive())
            result['errors'] = [*result['errors'], dict(code='READINESS_STALE', step=1,
                message='录制条件检查结果已过期，请等待自动确认，或打开录制预设并重新检查录制条件。')]
        return result

    def _mark_readiness_checking(self, invalidate, quiet=False):
        self._readiness.pop('deferred', None)
        self._readiness['quiet'] = quiet
        if invalidate or not self._readiness_is_fresh():
            self._readiness.update(ready=False, checking=True)
        # A routine refresh keeps a fresh verified success usable. Its worker is
        # still tracked independently; Start always performs another full check.

    def _invalidate_device_inventory(self, *, running_only=False):
        """Invalidate a token before changing the saved selection or ownership."""
        if not running_only or self._device_inventory['state'] == 'running':
            self._device_inventory = dict(id=None, state='idle', error='', checked_at=None, window_selection=None)
            self._inventory_automatic = False

    def _begin_device_inventory(self, *, automatic=False):
        ident = uuid.uuid4().hex
        self._device_inventory = dict(id=ident, state='running', error='', checked_at=None, window_selection=None)
        self._inventory_automatic = automatic
        return ident

    def _check_device_inventory(self, ident, *, automatic):
        with self._lock:
            if (self._device_inventory['id'] != ident or self._device_inventory['state'] != 'running'
                    or self._closed.is_set() or self._exit_pending or self._active is not None
                    or self._obs_uncertain or self._uncertain_ids):
                raise _ReadinessPaused('INVENTORY_CANCELLED')
            if automatic:
                if not self._automatic_probe_allowed():
                    raise _ReadinessPaused('READINESS_PAUSED')

    def _read_device_inventory(self, ident, *, automatic=False):
        import device_inventory
        def check():
            self._check_device_inventory(ident, automatic=automatic)
        try:
            # Never wait for an OBS operation, and never hold the snapshot lock
            # while Windows enumerates devices. Queries serialize independently.
            with self._inventory_lock:
                check()
                devices = device_inventory.devices(check=check)
                check()
                self._cache_devices(devices, inventory_id=ident, check=check)
        except _ReadinessPaused:
            pass
        except Exception as error:
            with self._lock:
                try:
                    check()
                except Exception:
                    return
                self._device_inventory.update(state='failed', error=self._safe_text(error),
                                              checked_at=time.time(), window_selection=None)
                self._inventory_automatic = False

    def capture_pictures(self, kind):
        """Pictures of the open windows or the displays, to show which one is chosen; nothing is kept."""
        try:
            if kind not in ('window', 'monitor'):
                raise ValueError('只能选择游戏窗口或显示器。')
            import device_inventory
            return ok(dict(pictures=getattr(device_inventory, kind + '_pictures')((240, 150))))
        except Exception as error:
            return self._error(error)

    def open_capture_picker(self, kind, current=''):
        try:
            if kind not in ('window', 'monitor'):
                raise ValueError('只能选择游戏窗口或显示器。')
            opener = getattr(self, '_picker_opener', None)
            if opener is None:
                raise RuntimeError('选择窗口尚未就绪。')
            return ok(opener(kind, current if isinstance(current, str) else ''))
        except Exception as error:
            return self._error(error)

    def set_picker_opener(self, opener):
        self._picker_opener = opener

    def refresh_device_inventory(self):
        """Read native identities only; never connect, recover or configure OBS."""
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
            if self._device_inventory['state'] == 'running' and not self._inventory_automatic:
                return ok(dict(inventory_id=self._device_inventory['id'], started=False))
            ident = self._begin_device_inventory()
            self._inventory_thread = threading.Thread(target=self._read_device_inventory, args=(ident,),
                                                     daemon=True, name='device-inventory')
            self._inventory_thread.start()
            return ok(dict(inventory_id=ident, started=True))

    def _cache_devices(self, devices, *, inventory_id=None, check=None, expected_inventory=None):
        try:
            primary_ids = recorder.primary_monitor_ids()
        except Exception:
            primary_ids = ()
        with self._lock:
            if check:
                check()
            if (self._closed.is_set() or self._exit_pending or self._active is not None
                    or self._obs_uncertain or self._uncertain_ids or not self._automatic_probe_allowed()):
                return False
            if expected_inventory is not None and self._device_inventory is not expected_inventory:
                return False
            if inventory_id is None:
                # An explicit request owns its completion token. An older OBS
                # probe cannot replace it while the native query is pending.
                if self._device_inventory['state'] == 'running':
                    return False
                inventory_id = uuid.uuid4().hex
            self._devices = {key: [{field: item.get(field) for field in ('itemName', 'itemValue', 'itemEnabled')}
                                  for item in devices.get(key, [])] for key in self._devices}
            monitors = {str(item.get('itemValue')).casefold(): item['itemValue']
                        for item in self._devices['monitor']
                        if item.get('itemEnabled') and item.get('itemValue')}
            self._device_defaults = {
                'monitor': next((monitors[value.casefold()] for value in primary_ids
                                 if value.casefold() in monitors), ''),
                'mic': 'default' if any(item.get('itemEnabled') and item.get('itemValue') == 'default'
                                        for item in self._devices['mic']) else '',
            }
            for key, items in self._devices.items():
                for item in items:
                    self._device_labels[key][str(item.get('itemValue'))] = str(item.get('itemName', ''))
            selection = (recorder.resolve_window_selection(self._cfg.get('window'), self._devices['window'])
                         if self._cfg.get('source') == '游戏窗口' else None)
            self._device_inventory = dict(id=inventory_id, state='succeeded', error='',
                                         checked_at=time.time(), window_selection=selection)
            self._inventory_automatic = False
            return True

    def _device_label(self, kind, value):
        name = self._device_labels[kind].get(str(value))
        if name:
            return name
        if kind == 'window':
            parts = str(value).split(':')
            title = parts[0].replace('#3A', ':').replace('#22', '"')
            executable = parts[-1] if len(parts) > 1 else ''
            return title + (f'（{executable}）' if executable else '')
        return str(value or '尚未选择')

    def _probe_obs_devices(self):
        """Read OBS status and native identities without adding/removing sources.

        Temporary sources race OBS's asynchronous source-tree label destruction.
        Inventory never opens capture streams; Start still validates OBS targets.
        """
        def check():
            if self._closed.is_set():
                raise _ReadinessPaused('CLOSING', '正在关闭。')
            if not self._automatic_probe_allowed():
                raise _ReadinessPaused('READINESS_PAUSED', '回到记录器窗口后自动检查录制条件。')

        def request(operation, *args, **kwargs):
            # Every preceding RPC may have blocked while focus left and came
            # back. A generation check rejects the old task even after return.
            check()
            return operation(*args, **kwargs)

        client = None
        try:
            client = request(recorder.client, False, continue_if=self._automatic_probe_allowed)
            self._mark('obs_connect')
            if request(client.get_record_status).output_active or request(client.get_stream_status).output_active:
                return None, ('OBS_BUSY', 'OBS 正在录制或推流，请先结束已有输出。')
            if (request(client.get_profile_list).current_profile_name != 'Experience'
                    or request(client.get_scene_collection_list).current_scene_collection_name != 'Experience'):
                return None, ('OBS_CONFIGURATION', 'OBS 当前不是记录器专用配置，请打开录制预设并重新连接录制引擎。')
            self._mark('obs_status')
            import device_inventory
            with self._inventory_lock:
                check()
                result = device_inventory.devices(check=check)
            self._mark('devices')
            if request(client.get_record_status).output_active or request(client.get_stream_status).output_active:
                return None, ('OBS_BUSY', 'OBS 正在录制或推流，请先结束已有输出。')
            check()
            self._mark('obs_status_again')
            return result, None
        except _ReadinessPaused as paused:
            return None, paused.args
        except recorder.ObsOperationCancelled:
            return None, ('READINESS_PAUSED', '回到记录器窗口后自动检查录制条件。')
        finally:
            try:
                if client is not None:
                    client.disconnect()
                    self._mark('obs_disconnect')
            except Exception:
                pass

    def _probe_location(self, vault):
        path = Path(self._validate_vault(vault))
        if not path.is_dir():
            raise OSError('保存目录不存在。')
        # An actual create/write/flush proves ACL access; os.access on Windows
        # alone does not. Only this disposable probe is removed on close.
        with tempfile.TemporaryFile(dir=path, prefix='.recorder-readiness-') as probe:
            probe.write(b'1')
            probe.flush()
            os.fsync(probe.fileno())
        return shutil.disk_usage(path).free

    def _update_readiness(self, *, devices=None, invalidate=True):
        """Called only while holding the operation lock; never under snapshot I/O lock."""
        if not self._automatic_probe_allowed():
            return self._defer_readiness()
        with self._lock:
            cfg = deepcopy(self._cfg)
            has_setup = bool(cfg.get('configured') and cfg.get('active_preset_id'))
            blocked = self._active is not None or self._obs_uncertain or bool(self._uncertain_ids)
            self._mark_readiness_checking(invalidate or blocked)
        errors = []
        notices = []  # Shown under 已就绪; never block recording.
        window_selection = None
        def error(code, message, step):
            errors.append(dict(code=code, message=self._safe_text(message), step=step))
        try:
            if blocked:
                error('RECORDING_UNCONFIRMED', '当前录制尚未结束或归属未确认。若正在录制，请先结束；若状态不明，请打开预设并重新检查录制状态。', 1)
            if not has_setup:
                error('SETUP_REQUIRED', '请先完成并保存录制设置。', 1)
            obs_file = self.root / 'tools/obs/bin/64bit/obs64.exe'
            if not obs_file.is_file():
                error('OBS_MISSING', '录制引擎文件缺失，请恢复完整应用文件夹。', 1)
            elif not blocked:
                try:
                    with self._lock:
                        inventory_before_probe = self._device_inventory
                    if devices is None:
                        devices, problem = self._probe_obs_devices()
                        if problem:
                            error(problem[0], problem[1], 1)
                    if not self._automatic_probe_allowed():
                        return self._defer_readiness()
                    if devices is not None:
                        if self._cache_devices(devices, expected_inventory=inventory_before_probe) is False:
                            return self._defer_readiness()
                        self._mark('cache_devices')
                        source = 'window' if cfg.get('source') == '游戏窗口' else 'monitor'
                        for key in (source, 'mic'):
                            value = cfg.get(key)
                            available = any(str(item.get('itemValue')) == str(value) and item.get('itemEnabled', False)
                                            for item in devices.get(key, []))
                            if key == 'window':
                                window_selection = recorder.resolve_window_selection(value, devices.get('window', []))
                                available = window_selection['status'] == 'matched'
                                if available:
                                    cfg['window'] = window_selection['resolved']
                                elif window_selection['status'] == 'ambiguous':
                                    error('WINDOW_AMBIGUOUS', '同一游戏进程有多个可用窗口，请打开预设并选择要录制的窗口。', 1)
                                    continue
                            if not value or not available:
                                label = self._device_label(key, value)
                                if key == 'mic':
                                    # 路径 1：用户 2026-10-24 定：没有麦克风也能录画面和操作（远程测试、只录操作），开录前确认一次。
                                    notices.append(dict(code='MIC_UNAVAILABLE', message='没有麦克风 · 可只录画面和操作',
                                                        detail=f'麦克风“{label}”未连接或不可用。'))
                                elif key == 'window':
                                    error('WINDOW_UNAVAILABLE', f'游戏窗口“{label}”未打开或已关闭，请先打开该窗口。', 1)
                                else:
                                    error('MONITOR_UNAVAILABLE', f'显示器“{label}”未连接或不可用。', 1)
                except Exception:
                    error('OBS_UNAVAILABLE', '无法连接录制引擎。请打开录制预设并重新连接录制引擎。', 1)
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            provider = cfg.get('transcription_provider', 'later')
            if cfg.get('record_inputs') and not any(item['code'] in ('WINDOW_UNAVAILABLE', 'WINDOW_AMBIGUOUS') for item in errors):
                from input_capture import capture_readiness
                capture = capture_readiness(cfg, self.root)
                if not capture['ready']:
                    error('INPUT_CAPTURE_UNAVAILABLE', capture['error'], 1)
                elif cfg.get('source') != '游戏窗口':
                    # Path 1: recording the whole screen never waits for the game, but a test client that
                    # was closed or not chosen leaves nothing to tell game input from the rest; say so before the run.
                    try:
                        from input_capture_windows import resolve_target
                        if not cfg.get('window'):
                            raise LookupError
                        resolve_target(cfg['window'])
                    except Exception:
                        notices.append(dict(code='GAME_WINDOW_MISSING', message='游戏窗口未打开 · 录前先打开游戏'
                                            if cfg.get('window') else '未选游戏窗口 · 到设置里选一下'))
                self._mark('input_capture')
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            # 路径 1：用户 2026-10-24 定：没配好转写也能录制（至少留下带操作记录的回看），录完再补转写。
            # 模型或密钥缺失只是提示，不拦录制；录完的场次停在“待整理”。
            if provider == 'local' and not self._model.resolve_model():
                notices.append(dict(code='LOCAL_MODEL_MISSING', message='本地模型未就绪 · 录完可补转写'))
            elif provider == 'qwen' and not self._has_key():
                exists = (self.root / 'state/secrets/dashscope-beijing.dpapi').exists()
                notices.append(dict(code='CLOUD_KEY_UNREADABLE' if exists else 'CLOUD_KEY_MISSING',
                                    message='API Key 无法读取 · 录完可补转写' if exists
                                    else 'API Key 未保存 · 录完可补转写'))
            elif provider not in ('later', 'local', 'qwen'):
                error('TRANSCRIPTION_INVALID', '请选择有效转写方式并保存设置。', 2)
            self._mark('transcription')
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            if has_setup:
                try:
                    free = self._probe_location(cfg.get('vault', ''))
                    self._mark('location')
                    if free < 5 * 1024 ** 3:
                        error('OUTPUT_SPACE_LOW', f'保存位置剩余 {free / 1024 ** 3:.1f} GB，不足录制所需的 5 GB。', 3)
                except Exception:
                    error('OUTPUT_UNAVAILABLE', '保存位置无法访问或写入，请连接保存磁盘，或重新选择可写文件夹。', 3)
        except Exception:
            error('READINESS_FAILED', '录制条件检查未完成，请等待自动确认，或打开录制预设并重新检查录制条件。', 1)
        if not has_setup:
            # Onboarding has one actionable next step. Device probing above still
            # populates the wizard, but absent selections are not user errors yet.
            errors = [dict(code='SETUP_REQUIRED', message='请先完成并保存录制设置。', step=1)]
        with self._lock:
            if not self._automatic_probe_allowed():
                return self._defer_readiness()
            self._readiness = dict(ready=not errors, checking=False, errors=errors, checked_at=time.time(),
                                   window_selection=window_selection, notices=notices)
            # The last completed check, for the settings it checked; shown while the game is in front.
            self._last_readiness = (self._settings_key(), deepcopy(self._readiness))
            return deepcopy(self._readiness)

    def _request_readiness(self, *, invalidate=False, quiet=False):
        if not self._main_is_foreground():
            return False
        with self._lock:
            if self._closed.is_set() or self._exit_pending or self._active is not None or self._activity['busy']:
                return False
            if self._readiness_thread and self._readiness_thread.is_alive():
                self._readiness_pending |= invalidate
                if invalidate:
                    self._mark_readiness_checking(True, quiet)
                return False
            self._mark_readiness_checking(invalidate, quiet)
            generation = self._main_activation_generation
            timer = recorder.StageTimer()
            def work():
                self._timing.timer = timer
                try:
                    with self._operation_lock:
                        timer.mark('queued')
                        with self._lock:
                            if (self._closed.is_set() or self._exit_pending or self._active is not None
                                    or self._activity['busy'] or not self._main_is_foreground()
                                    or generation != self._main_activation_generation):
                                self._readiness.update(ready=False, checking=False)
                                return
                        result = self._run_automatic_readiness(invalidate=invalidate, generation=generation)
                        # Routine 5 s refreshes would push start/stop history out of the bounded file;
                        # only checks the user waits for (return, save, after stop) are recorded.
                        if invalidate:
                            self._record_timing('readiness', timer, ready=bool(result and result.get('ready')),
                                                errors=[item['code'] for item in (result or {}).get('errors', [])])
                finally:
                    self._timing.timer = None
                    with self._lock:
                        pending = self._readiness_pending
                        self._readiness_pending = False
                        self._readiness_thread = None
                    if pending:
                        self._request_readiness(invalidate=True)
            self._readiness_thread = threading.Thread(target=work, daemon=True, name='idle-readiness')
            self._readiness_thread.start()
            return True


    def _validate_vault(self, value):
        if not isinstance(value, str) or not value.strip() or '\x00' in value:
            raise ValueError('请选择资料库的绝对路径。')
        path = Path(value)
        if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
            raise ValueError('请选择本机磁盘上的资料库绝对路径。')
        if any(part.lower() == '.obsidian' or re.search(r'[<>:"|?*]', part)
               or part.endswith((' ', '.')) for part in path.parts[1:]):
            raise ValueError('资料库路径包含内部配置目录或无效名称。')
        path = path.resolve()
        if path == Path(path.anchor) or any(part.lower() == '.obsidian' for part in path.parts):
            raise ValueError('请选择专用资料库目录，不要选择磁盘根目录或 .obsidian 配置目录。')
        protected = [self.root / name for name in ('runtime', 'tools', 'models', 'state', 'ui', 'vault-template')]
        if installation_root(self.root) != self.root:
            protected.extend((self.root, vocabulary_dir(self.root)))
        protected.extend(Path(os.environ[name]) for name in ('WINDIR', 'PROGRAMFILES', 'PROGRAMFILES(X86)') if os.environ.get(name))
        if path in (self.root, installation_root(self.root)) or any(path.is_relative_to(item.resolve()) for item in protected):
            raise ValueError('保存位置不能是应用文件或系统程序目录，请选择专用资料库。')
        if path.exists() and not path.is_dir():
            raise ValueError('保存位置必须是文件夹。')
        return str(path)

    def _validated_settings(self, payload, base=None):
        if not isinstance(payload, dict) or set(payload) - EDITABLE_KEYS:
            raise ValueError('设置包含不支持的字段。')
        if any(not isinstance(value, str) for key, value in payload.items() if key not in ('hotword_files', 'record_inputs')):
            raise ValueError('设置格式不正确。')
        updated = deepcopy(self._cfg if base is None else base)
        updated.update(deepcopy(payload))
        if type(updated.get('record_inputs', False)) is not bool:
            raise ValueError('操作记录选项必须为开启或关闭。')
        updated['vault'] = self._validate_vault(updated.get('vault'))
        for key, allowed in [('preset', recorder.PRESETS), ('source', ['游戏窗口', '整个显示器']),
                             ('encoder', ['x264', 'nvenc']),
                             ('mic_alert', ['sound', 'window']),
                             ('video_insertion', ['auto', 'manual']),
                             ('language', ['zh', 'en', 'ja', '']),
                             ('transcription_provider', ['later', 'local', 'qwen'])]:
            if updated.get(key) not in allowed:
                raise ValueError('设置选项无效：' + key)
        for key in EDITABLE_KEYS - {'hotwords', 'hotword_files', 'hotword_manual', 'record_inputs'}:
            value = updated.get(key, '')
            if not isinstance(value, str) or len(value) > 4096 or any(ord(char) < 32 for char in value):
                raise ValueError('设置文本包含无效内容：' + key)
        updated['game'] = updated.get('game', '').strip()[:120] or '自由探索'
        # 跑测验收: sessions carry the base game's name, so its interface rules apply; the folder stays separate.
        updated['playtest_of'] = updated.get('playtest_of', '').strip()[:120]
        updated['playtest_target'] = updated.get('playtest_target', '').strip()[:120] if updated['playtest_of'] else ''
        if updated['playtest_of']:
            updated['game'] = updated['playtest_of']
        if 'hotwords' in payload and not {'hotword_files', 'hotword_manual'}.intersection(payload):
            # Compatibility with a legacy text-only editor explicitly replacing
            # its vocabulary. New structured fields always win over flattened text.
            files, manual = [], payload['hotwords']
        elif 'hotword_files' not in updated and 'hotword_manual' not in updated:
            files, manual = [], updated.get('hotwords', '')
        else:
            files, manual = updated.get('hotword_files', []), updated.get('hotword_manual', '')
        updated.update(compile_hotword_snapshots(files, manual,
                       qwen=updated['transcription_provider'] == 'qwen'))
        updated.pop('obsidian_exe', None)
        # Saved selections remain editable even while devices are disconnected.
        # Availability is a readiness gate, not a reason to discard a preset.
        updated['configured'] = bool(updated.get('mic') and updated.get('window' if updated['source'] == '游戏窗口' else 'monitor'))
        # Full presets are keyed by stable ID. Keep any legacy games map intact
        # for compatibility, but never publish new settings into a name-keyed map.
        return updated

    def _install_vault(self, vault):
        vault = Path(vault)
        vault.mkdir(parents=True, exist_ok=True)
        for name in ('场次', '打包'):
            if (vault / name).resolve().parent != vault.resolve():
                raise ValueError('资料目录指向外部位置，已停止写入。')
        instructions = vault / '办公室打开说明.md'
        if not instructions.exists():
            instructions.write_text(recorder.OFFICE, encoding='utf-8')

    def _save(self, payload, preset_id=None, base=None):
        if not isinstance(payload, dict):
            raise ValueError('设置格式不正确。')
        payload = dict(payload)
        expected = payload.pop('expected_vocabulary_revision', None)
        current = (base or self._cfg)
        if expected is not None and expected != vocabulary_agent.revision(current):
            raise ValueError('词库已被其他操作更新。请先保留手动输入，再关闭并重新打开设置后保存，避免覆盖新词条。')
        confirmed = payload.pop('confirmed_vault', None)
        if confirmed is not None and (not isinstance(confirmed, str) or not Path(confirmed).is_absolute()):
            raise ValueError('资料库复用确认必须对应所选文件夹的绝对路径。')
        cfg = self._validated_settings(payload, base)
        self._prepare_first_vault(cfg['vault'], confirmed)
        self._install_vault(cfg['vault'])
        ident = preset_id or cfg.get('active_preset_id') or uuid.uuid4().hex
        cfg.setdefault('presets', {})[ident] = self._preset_snapshot(cfg)
        cfg['active_preset_id'] = ident
        self._persist(cfg)
        self._cfg = cfg
        self._invalidate_device_inventory()
        self._readiness.update(ready=False, checking=True, checked_at=None)
        return self._public_config()

    def _first_default_vault(self, vault):
        return not self._cfg.get('presets') and Path(vault).resolve() == default_vault_path(self.root).resolve()

    def _default_vault(self):
        path = default_vault_path(self.root)
        exists = path.exists()
        return dict(path=str(path), exists=exists, is_directory=path.is_dir(),
                    requires_confirmation=not bool(self._cfg.get('presets')) and exists)

    def _prepare_first_vault(self, vault, confirmed):
        if not self._first_default_vault(vault):
            return
        path = Path(vault)
        if confirmed is not None and Path(confirmed).resolve() == path.resolve():
            return
        # Atomic creation also covers a folder appearing after the UI snapshot
        # or between validation and save. No templates/config are written first.
        try:
            path.mkdir(exist_ok=False)
        except FileExistsError:
            raise VaultReuseRequired('默认资料库已存在。请确认复用此文件夹，或选择其他保存位置。') from None

    def save_settings(self, payload):
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
        with self._operation_lock, self._lock:
            try:
                self._guard()
                data = self._save(payload)
                self._progress('设置与当前游戏预设已保存。', status='已保存')
                self._request_readiness()
                return ok(data)
            except Exception as error:
                return self._error(error)

    def _general_files(self, cfg=None):
        """Vocabulary shared by all games; before the split it is the bundled UI/UX list in use."""
        cfg = self._cfg if cfg is None else cfg
        if isinstance(cfg.get('general_hotword_files'), list):
            return deepcopy(cfg['general_hotword_files'])
        bundled = {item.get('id') for item in getattr(self, '_default_hotword_files', [])}
        return [deepcopy(item) for item in cfg.get('hotword_files', []) if item.get('id') in bundled]

    @staticmethod
    def _merge_files(general, game):
        seen, merged = set(), []
        for item in [*general, *game]:
            if isinstance(item, dict) and item.get('id') not in seen:
                seen.add(item.get('id'))
                merged.append(item)
        return merged

    def _game_files(self, preset, cfg=None):
        general = {item.get('id') for item in self._general_files(cfg)}
        return [deepcopy(item) for item in preset.get('hotword_files', []) if item.get('id') not in general]

    def save_general(self, payload):
        """Save settings shared by every game: devices, recording, transcription, UI/UX vocabulary, library root."""
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
        with self._operation_lock, self._lock:
            try:
                self._guard()
                if not isinstance(payload, dict):
                    raise ValueError('设置格式不正确。')
                payload = dict(payload)
                expected = payload.pop('expected_vocabulary_revision', None)
                if expected is not None and expected != vocabulary_agent.revision(self._cfg):
                    raise ValueError('词库已被其他操作更新。请关闭并重新打开设置后保存，避免覆盖新词条。')
                general_files = payload.pop('general_hotword_files', None)
                library_root = payload.pop('library_root', None)
                if set(payload) - set(GENERAL_KEYS):
                    raise ValueError('通用设置包含不支持的字段。')
                cfg = deepcopy(self._cfg)
                old_general = self._general_files(cfg)
                new_general = old_general if general_files is None else general_files
                if not isinstance(new_general, list):
                    raise ValueError('通用词库格式不正确。')
                if library_root is not None:
                    if not isinstance(library_root, str):
                        raise ValueError('资料总库位置必须是文件夹路径。')
                    cfg['library_root'] = str(self._validate_vault(library_root)) if library_root.strip() else ''
                for ident, preset in cfg.get('presets', {}).items():
                    base = deepcopy(cfg)
                    base.update({key: deepcopy(preset[key]) for key in PUBLIC_KEYS if key in preset})
                    update = deepcopy(payload)
                    update['hotword_files'] = self._merge_files(new_general, self._game_files(preset, cfg))
                    update['hotword_manual'] = preset.get('hotword_manual', '')
                    merged = self._validated_settings(update, base)
                    cfg['presets'][ident] = {**self._preset_snapshot(merged), 'name': preset.get('name') or merged['game']}
                cfg['general_hotword_files'] = deepcopy(new_general)
                selected = cfg.get('presets', {}).get(cfg.get('active_preset_id'))
                if selected:
                    cfg.update({key: deepcopy(selected[key]) for key in PUBLIC_KEYS if key in selected})
                else:
                    cfg.update(self._validated_settings(deepcopy(payload), cfg) if payload else {})
                self._persist(cfg)
                self._cfg = cfg
                self._invalidate_device_inventory()
                self._readiness.update(ready=False, checking=True, checked_at=None)
                self._request_readiness()
                self._progress('通用设置已保存，所有游戏都会使用。', status='已保存')
                return ok(self._public_config())
            except Exception as error:
                return self._error(error)

    def save_preset(self, payload, preset_id=None):
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
        with self._operation_lock, self._lock:
            try:
                self._guard()
                if not isinstance(payload, dict):
                    raise ValueError('预设格式不正确。')
                payload = dict(payload)
                name = payload.pop('name', payload.get('game', ''))
                if not isinstance(name, str):
                    raise ValueError('游戏或项目名称必须是文本。')
                name = name.strip()
                if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
                    raise ValueError('请填写 1 至 120 字的游戏或项目名称。')
                payload['game'] = name
                if preset_id is not None and preset_id not in self._cfg.get('presets', {}):
                    raise ValueError('要编辑的预设不存在。')
                ident = preset_id or uuid.uuid4().hex
                base = deepcopy(self._cfg)
                base['record_inputs'] = False
                if preset_id:
                    selected = base['presets'][preset_id]
                    self._normalize_input_choice(selected)
                    base.update({key: deepcopy(selected[key]) for key in PUBLIC_KEYS if key in selected})
                elif not {'hotword_files', 'hotword_manual', 'hotwords', 'game_hotword_files'}.intersection(payload):
                    # Only an omitted new-preset choice receives defaults: the shared
                    # vocabulary (bundled UI/UX before any general choice was saved).
                    base['hotword_files'] = self._general_files() or deepcopy(self._default_hotword_files)
                    base['hotword_manual'] = ''
                if not preset_id:
                    base.update(playtest_of='', playtest_target='')
                    source = next((value for value in self._cfg.get('presets', {}).values()
                                   if payload.get('playtest_of') and not value.get('playtest_of')
                                   and value.get('game') == payload['playtest_of']), None)
                    if source and not payload.get('game_hotword_files') and not payload.get('hotword_manual'):
                        # A new playtest game starts with the base game's own vocabulary.
                        payload['game_hotword_files'] = self._game_files(source)
                        payload['hotword_manual'] = source.get('hotword_manual', '')
                if 'general_hotword_files' in payload:
                    # Only the first-use setup saves the shared list together with its first game.
                    general_files = payload.pop('general_hotword_files')
                    if self._cfg.get('presets'):
                        raise ValueError('通用词库请在设置 → 通用里保存。')
                    if not isinstance(general_files, list) or not all(isinstance(item, dict) for item in general_files):
                        raise ValueError('通用词库格式不正确。')
                    base['general_hotword_files'] = deepcopy(general_files)
                if 'game_hotword_files' in payload:
                    game_files = payload.pop('game_hotword_files')
                    if not isinstance(game_files, list):
                        raise ValueError('游戏词库格式不正确。')
                    payload['hotword_files'] = self._merge_files(self._general_files(), game_files)
                data = self._save(payload, ident, base)
                self._devices = {'mic': [], 'window': [], 'monitor': []}
                self._device_defaults = {'monitor': '', 'mic': ''}
                self._request_readiness()
                self._progress('录制预设已保存。', status='已保存')
                return ok(dict(id=ident, active_preset_id=ident, config=data))
            except Exception as error:
                return self._error(error)

    def select_preset(self, id):
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
        with self._operation_lock, self._lock:
            try:
                self._guard()
                if not isinstance(id, str) or id not in self._cfg.get('presets', {}):
                    raise ValueError('请选择有效的录制预设。')
                cfg = deepcopy(self._cfg)
                selected = cfg['presets'][id]
                self._normalize_input_choice(selected)
                cfg['record_inputs'] = False
                cfg.update({key: deepcopy(selected[key]) for key in PUBLIC_KEYS if key in selected})
                cfg['active_preset_id'] = id
                self._persist(cfg)
                self._cfg = cfg
                self._invalidate_device_inventory()
                self._devices = {'mic': [], 'window': [], 'monitor': []}
                self._device_defaults = {'monitor': '', 'mic': ''}
                self._readiness.update(ready=False, checking=True, checked_at=None, errors=[])
                self._request_readiness()
                self._progress('已切换游戏，正在检查保存的配置。', status='已切换游戏')
                follow = getattr(self, '_desk_follow', None)
                if follow is not None:
                    try:
                        follow(Path(cfg['vault']).resolve())
                    except Exception:
                        pass  # An open desk failing to follow must not undo the switch.
                return ok(dict(active_preset_id=id, config=self._public_config()))
            except Exception as error:
                return self._error(error)

    def set_playtest_target(self, target):
        """What this run is to check, typed on the main screen: one game entry serves many runs."""
        with self._operation_lock, self._lock:
            try:
                # Not _guard: the five-second background checks count as busy, and a line of text
                # typed between two of them must not be refused.
                if self._closed.is_set():
                    raise RuntimeError('应用正在关闭。')
                if not isinstance(target, str):
                    raise ValueError('跑测目标必须是文字。')
                cfg = deepcopy(self._cfg)
                active = cfg.get('presets', {}).get(cfg.get('active_preset_id'))
                if not active or not active.get('playtest_of'):
                    raise ValueError('当前游戏不是跑测验收。')
                active['playtest_target'] = cfg['playtest_target'] = target.strip()[:120]
                self._persist(cfg)
                self._cfg = cfg
                # Path 1: last run's target is still in the field when recording starts; noticed a
                # minute in, it is corrected here for the run being recorded as well.
                if self._active is not None and self._active.meta.get('acceptance'):
                    self._active.update(acceptance_target=cfg['playtest_target'])
                return ok(dict(config=self._public_config()))
            except Exception as error:
                return self._error(error)

    def delete_preset(self, id, options=None):
        """Remove a game from the settings: its preset and its place in the tabs and the desk. Its data folder
        stays unless options.delete_data is set and options.confirm_name repeats the game's name; the folder then
        goes to the Recycle Bin, never a permanent delete."""
        with self._lock:
            try:
                self._guard()
            except Exception as error:
                return self._error(error)
        with self._operation_lock:
            try:
                with self._lock:
                    self._guard()
                    presets = self._cfg.get('presets', {})
                    if not isinstance(id, str) or id not in presets:
                        raise ValueError('这个游戏已不在设置中，请刷新后再试。')
                    options = options if isinstance(options, dict) else {}
                    delete_data = options.get('delete_data') is True
                    preset = presets[id]
                    name = preset.get('name') or preset.get('game') or ''
                    vault = Path(preset['vault']).resolve() if preset.get('vault') else None
                    if vault and any(Path(job['path']).resolve().is_relative_to(vault) for job in self._background_jobs.values()):
                        raise ValueError('这个游戏还有场次在后台转写，完成后再删除。')
                    if delete_data:
                        if options.get('confirm_name') != name:
                            raise ValueError('请输入游戏名称，确认同时删除资料文件夹。')
                        self._check_recyclable_vault(id, vault)
                    cfg = deepcopy(self._cfg)
                    cfg['presets'].pop(id)
                    if cfg.get('active_preset_id') == id:
                        cfg['record_inputs'] = False
                        following = next(iter(cfg['presets']), None)
                        if following:
                            selected = cfg['presets'][following]
                            self._normalize_input_choice(selected)
                            cfg.update({key: deepcopy(selected[key]) for key in PUBLIC_KEYS if key in selected})
                            cfg['active_preset_id'] = following
                        else:
                            # Back to the not-yet-set-up state: no game, the proposed default folder, no sessions listed.
                            cfg.update(active_preset_id=None, configured=False, vault=str(default_vault_path(self.root)))
                    self._persist(cfg)
                    self._cfg = cfg
                    self._invalidate_device_inventory()
                    self._readiness.update(ready=False, checking=True, checked_at=None, errors=[])
                    self._request_readiness()
                    self._progress('已删除游戏“' + name + '”。', status='已删除游戏')
                    active_vault = Path(cfg['vault']).resolve() if cfg.get('active_preset_id') else None
                follow = getattr(self, '_desk_follow', None)
                if follow is not None:
                    try:
                        follow(active_vault)
                    except Exception:
                        pass  # An open desk failing to follow must not undo the deletion.
                result = dict(name=name, vault=str(vault or ''), recycled=False, data_error='',
                              active_preset_id=self._cfg.get('active_preset_id'))
                if delete_data and vault and vault.exists():
                    # Outside the snapshot lock: a large folder takes a while and polling continues.
                    try:
                        self._recycle(vault)
                        result['recycled'] = True
                    except Exception as error:
                        result['data_error'] = self._safe_text(str(error) or '未能移到回收站。')
                return ok(result)
            except Exception as error:
                return self._error(error)

    def _check_recyclable_vault(self, ident, vault):
        """Only a folder that belongs to this game alone may go to the Recycle Bin."""
        if vault is None or not vault.is_dir():
            raise ValueError('资料文件夹不存在，只能删除设置。')
        if vault == Path(vault.anchor):
            raise ValueError('资料文件夹是磁盘根目录，不能整体删除，只能删除设置。')
        protected = [installation_root(self.root).resolve(), self.root.resolve()]
        if self._cfg.get('library_root'):
            protected.append(Path(self._cfg['library_root']).resolve())
        if any(path == vault or path.is_relative_to(vault) for path in protected):
            raise ValueError('这个文件夹包含软件本身或资料总库，不能整体删除，只能删除设置。')
        for other, preset in self._cfg.get('presets', {}).items():
            if other == ident or not preset.get('vault'):
                continue
            shared = Path(preset['vault']).resolve()
            if shared == vault or shared.is_relative_to(vault) or vault.is_relative_to(shared):
                raise ValueError('另一个游戏“' + (preset.get('name') or '') + '”也在使用这个资料文件夹，只能删除设置。')

    @staticmethod
    def _recycle(path):
        """Move a folder to the Recycle Bin. Windows asks first if anything would be deleted permanently."""
        import ctypes
        from ctypes import wintypes

        class FileOperation(ctypes.Structure):
            _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR),
                        ('pTo', wintypes.LPCWSTR), ('fFlags', ctypes.c_ushort), ('fAnyOperationsAborted', wintypes.BOOL),
                        ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]
        FO_DELETE, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_WANTNUKEWARNING = 3, 0x10, 0x40, 0x4000
        # pFrom is a double-null-terminated list; ctypes adds the second terminator.
        operation = FileOperation(None, FO_DELETE, str(path) + '\0', None,
                                  FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING, False, None, None)
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        if code or operation.fAnyOperationsAborted or Path(path).exists():
            raise OSError('资料文件夹没有移到回收站（代码 %s），仍在原处。' % code)

    def refresh_devices(self):
        refresh_id = uuid.uuid4().hex
        def work():
            try:
                with self._lock:
                    # A check the user asked for shows as checking, never quietly.
                    self._readiness.update(ready=False, checking=True, quiet=False)
                self._recover()
                if self._active is not None:
                    self._update_readiness()
                    raise RuntimeError('当前场次仍在录制，无法重新设置录制引擎；请先结束录制。')
                try:
                    result = recorder.devices(progress=self._progress)
                except Exception:
                    # A read-only probe can recover ordinary readiness, but it
                    # cannot turn this explicit refresh's failure into success.
                    self._update_readiness()
                    raise
                self._cache_devices(result)
                self._recover()
                self._update_readiness(devices=result)
                self._progress('设备列表已刷新，录制引擎已连接；未开始采集。', status='设备已就绪')
                with self._lock:
                    self._device_refresh = dict(id=refresh_id, state='succeeded', error='')
            except Exception as error:
                with self._lock:
                    self._device_refresh = dict(id=refresh_id, state='failed', error=self._safe_text(error))
                raise
        with self._lock:
            result = self._launch('devices', work, status='正在检查录制引擎', allow_uncertain=True)
            if result['ok']:
                # The worker needs this same lock before doing any work. Publish
                # its token atomically with admission; rejected jobs change none.
                self._device_refresh = dict(id=refresh_id, state='running', error='')
                result['data']['refresh_id'] = refresh_id
            return result

    def _dialog(self, kind, **kwargs):
        with self._lock:
            self._guard()
            if self._window is None:
                raise RuntimeError('桌面窗口尚未就绪。')
            window = self._window
            self._dialog_open = True
        try:
            import webview
            dialog_type = webview.FOLDER_DIALOG if kind == 'folder' else webview.OPEN_DIALOG
            return window.create_file_dialog(dialog_type, **kwargs) or ()
        finally:
            with self._lock:
                self._dialog_open = False

    def choose_directory(self, kind):
        try:
            if kind not in ('vault', 'model', 'download'):
                raise ValueError('未知目录类型。')
            paths = self._dialog('folder')
            return ok({'path': str(Path(paths[0]).resolve()) if paths else None})
        except Exception as error:
            return self._error(error)


    def import_hotwords(self, current_text=None):
        try:
            with self._lock:
                self._guard()
                if current_text is None:
                    current_text = self._cfg.get('hotwords', '')
                qwen = self._cfg['transcription_provider'] == 'qwen'
            if not isinstance(current_text, str) or len(current_text) > 128000:
                raise ValueError('当前词库内容必须是文本，且不能超过 128000 个字符。')
            validate_words(split_words(current_text), qwen=qwen)
            paths = self._dialog('file', allow_multiple=True, file_types=('Hotword dictionaries (*.txt;*.scel)',))
            if not paths:
                return ok({'text': current_text, 'count': 0})
            words, count = merge_files(current_text, paths, qwen=qwen)
            return ok({'text': '\n'.join(words), 'count': count})
        except Exception as error:
            return self._error(error)

    def choose_hotword_files(self):
        try:
            directory = vocabulary_dir(self.root)
            options = {'directory': str(directory)} if directory.is_dir() else {}
            paths = self._dialog('file', allow_multiple=True,
                                 file_types=('Hotword dictionaries (*.txt;*.scel)',), **options)
            return ok({'files': read_dictionary_snapshots(paths)})
        except Exception as error:
            return self._error(error)

    def open_dictionary_site(self):
        try:
            if not open_externally(SOGOU_DICTIONARIES, webbrowser.open):
                raise RuntimeError('未能请求浏览器打开搜狗词库下载页。')
            return ok({'requested': True})
        except Exception:
            return self._error('未能请求浏览器打开搜狗词库下载页。')

    def open_bailian_console(self):
        """Open only the fixed provider console; never pass credentials or state."""
        try:
            if not open_externally('https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key', webbrowser.open):
                raise RuntimeError('未能请求浏览器打开百炼控制台。')
            return ok({'requested': True})
        except Exception:
            return self._error('未能请求浏览器打开百炼控制台。')

    def open_skill_guide(self):
        """Open only the fixed skill install guide in the repository; never pass state."""
        try:
            if not open_externally(SKILL_GUIDE, webbrowser.open):
                raise RuntimeError('未能请求浏览器打开 skill 安装说明。')
            return ok({'requested': True})
        except Exception:
            return self._error('未能请求浏览器打开 skill 安装说明。')

    def layout_action(self, action):
        """Interface path recognition for the saved active game: status, or enable (write the shipped layout rules)."""
        import game_catalog
        with self._lock:
            try:
                if action not in ('status', 'enable'):
                    raise ValueError('界面路径识别操作无效。')
                vault, game = self._cfg.get('vault'), self._cfg.get('game')
                if not vault or not game:
                    return ok(dict(available=False))
                if action == 'enable':
                    self._guard(allow_active=True)
                    game_catalog.apply_layout(vault, game)
                status = game_catalog.layout_status(vault, game)
                python, cli = self.root / 'runtime' / 'python.exe', self.root / 'agent_cli.py'
                status.update(ocr_ready=self._ocr_builtin or self._ocr.status().get('state') == 'ready',
                              command=f'& "{python}" -B -X utf8 "{cli}" context-rebuild "{vault}" --game "{game}"')
                return ok(status)
            except Exception as error:
                return self._error(error)

    def open_layout_guide(self):
        """Open only the fixed layout rules guide in the repository; never pass state."""
        try:
            if not open_externally(LAYOUT_GUIDE, webbrowser.open):
                raise RuntimeError('未能请求浏览器打开识别规则说明。')
            return ok({'requested': True})
        except Exception:
            return self._error('未能请求浏览器打开识别规则说明。')

    def install_skills(self):
        """Copy the packaged analysis skills into the user's Claude Code / Codex skill folders."""
        import skill_install
        with self._lock:
            try:
                self._guard(allow_active=True)
                return ok(skill_install.install(self.root, Path.home(), time.strftime('%Y%m%d-%H%M%S')))
            except Exception as error:
                return self._error(error)

    def _require_transcription(self, cfg, allow_later=False):
        provider = cfg.get('transcription_provider', 'later')
        if provider == 'later':
            if not allow_later:
                raise RuntimeError('当前为仅录制。请在设置中选择本地模型或 Qwen 云端，再开始整理。')
        elif provider == 'local':
            if not self._model.resolve_model():
                raise RuntimeError('尚未准备本地模型。可下载或导入模型，或选择“仅录制，稍后整理”。')
        elif provider == 'qwen':
            if not self._has_key():
                raise RuntimeError('请先保存 Qwen API Key，或选择“仅录制，稍后整理”。')
        else:
            raise ValueError('转写方式无效。')

    def start_recording(self, payload=None):
        def progress(stage):
            details = {
                '正在启动录像': '正在连接录制引擎并等待录像开始确认。',
                '正在准备操作记录': '录像已开始，正在确认操作记录的时间同步并启动采集。',
            }
            self._progress(details.get(stage, stage), status=stage)

        timer = recorder.StageTimer()

        def work():
            self._timing.timer = timer
            timer.mark('queued')
            try:
                started = start()
            except Exception:
                self._record_timing('start', timer, ok=False)
                raise
            finally:
                self._timing.timer = None
            self._record_timing('start', timer, ok=True)
            return started

        def start():
            self._progress('正在确认保存的预设、设备和保存位置。', status='正在检查录制条件')
            readiness = self._update_readiness()
            timer.mark('readiness')
            if not readiness['ready']:
                raise RuntimeError('\n'.join(item['message'] for item in readiness['errors']))
            no_microphone = any(item['code'] == 'MIC_UNAVAILABLE' for item in readiness.get('notices', []))
            if no_microphone and not without_microphone:
                raise RuntimeError('没有检测到麦克风。确认只录画面和操作后再开始，或连接麦克风后重试。')
            selection = readiness.get('window_selection')
            if cfg.get('source') == '游戏窗口' and selection and selection['status'] == 'matched':
                if selection['requested'] != cfg.get('window'):
                    raise RuntimeError('录制预设已变化，请重新开始录制。')
                cfg['window'] = selection['resolved']
            try:
                session = recorder.Session.start(cfg, progress=progress, mark=timer.mark,
                                                 confirmed=lambda _: self._play_start_chime())
                if no_microphone:
                    # No narration track content: never transcribed; review says so.
                    session.update(narration=False)
                self._arm_microphone_alert(session)
                with self._lock:
                    self._active = session
                self._report_recording_state(session, '录像已开始。')
            except Exception:
                # A lost start acknowledgement can leave OBS recording. Reattach
                # before reporting failure; never silently abandon ownership.
                for ident in set(self._session_paths()) - before:
                    candidate = self._session(ident)
                    if candidate.meta.get('started') and not candidate.meta.get('test'):
                        candidate.update(recording_uncertain=True)
                self._recover()
                raise
        with self._lock:
            try:
                self._guard()
                if payload not in (None, {}, {'without_microphone': True}):
                    raise ValueError('开始录制只使用已保存的预设。请先保存设置，再开始。')
                without_microphone = payload == {'without_microphone': True}
                if not self._cfg.get('configured') or not self._cfg.get('active_preset_id'):
                    raise RuntimeError('请先完成并保存录制预设。')
                cfg = deepcopy(self._cfg)
                # Session history must not copy every other project's presets.
                cfg.pop('presets', None)
                cfg.pop('active_preset_id', None)
                cfg.pop('games', None)
                before = set(self._session_paths())
                return self._launch('starting', work, status='正在检查录制条件')
            except Exception as error:
                return self._error(error)

    def _arm_microphone_alert(self, session):
        if session.meta.get('narration') is not False and self._cfg.get('mic_alert') == 'sound':
            session.set_microphone_alert(lambda: self._play_start_chime(loss=True))

    def _play_start_chime(self, *, loss=False):
        """The recording and optional mic warnings must also work while the game is in front."""
        def play():
            try:
                import winsound
                winsound.PlaySound(_start_chime(loss=loss), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except Exception:
                # Path 5: no audio device or a muted/disabled sound service never affects the recording.
                pass
        threading.Thread(target=play, daemon=True, name='mic-warning' if loss else 'start-chime').start()

    def _report_recording_state(self, session, detail, picture=()):
        meta = session.meta
        found = [*picture]
        names = {'pad_unopened': '有手柄没接进操作记录', 'unwritten': '操作记录暂时存不进硬盘'}
        found += [names[code] for code in getattr(session, 'input_notices', ()) if code in names]
        if meta.get('settings', {}).get('record_inputs') and meta.get('input_state') != 'recording':
            found.append('操作记录已中断' if meta.get('input_clock') else '操作记录未启动')
            detail = meta.get('warning') or meta.get('input_error') or '操作记录不可用，录像仍在继续。'
        self._progress(detail, status=' · '.join(['录制中', *found]))

    def stop_recording(self):
        with self._lock:
            if self._active is None:
                return self._error('当前没有本应用接管的录制。')
            session = self._active
            cfg = deepcopy(session.meta['settings'])
        timer = recorder.StageTimer()

        def work():
            timer.mark('queued')
            try:
                session.stop(mark=timer.mark)
                self._record_timing('stop', timer, ok=True)
            except Exception:
                self._record_timing('stop', timer, ok=False)
                # Keep the active handle unless OBS proves this recording ended.
                session.finish_inputs(interrupted=True,error='停止录制时连接中断，操作采集已停止。')
                try:
                    with recorder.obs_connection(False) as client:
                        if not client.get_record_status().output_active:
                            session.close_microphone_monitor()
                            with self._lock:
                                self._active = None
                            session.update(state='失败', error='录制已停止，但保存校验尚未完成。原文件已保留，请恢复整理。')
                except Exception:
                    pass
                raise
            with self._lock:
                self._active = None
                self._uncertain_ids.discard(session.meta['id'])
            if session.meta.get('narration') is False:
                session.update(state='待整理')
                self._progress('录像已保存。这一场没有口述，不需要转写；画面和操作可以直接回看。', status='待整理')
                return
            if cfg['transcription_provider'] == 'later':
                session.update(state='待整理')
                self._progress('录像已保存。可选择转写方式后再整理。', status='待整理')
                return
            session.update(state='待整理')
            try:
                self._require_transcription(cfg)
            except RuntimeError as error:
                # 转写还没准备好（没模型或没密钥）：录像照常保存，等准备好后在场次里开始转写。
                self._progress('录像已保存。转写还没准备好：' + str(error).split('。')[0] + '；准备好后在场次里开始转写。',
                               status='待整理')
                return
            self._enqueue_processing(session, cfg)
            self._progress('录像已保存，已加入后台整理队列。可以开始下一段录制。', status='待开始')
        with self._lock:
            if self._active is not session:
                return self._error('录制归属已变化，请查看当前场次状态。')
            return self._launch('saving', work, status='正在保存录像', allow_active=True)

    def _ensure_not_recording(self, session):
        try:
            client = recorder.client(False)
        except (OSError, OBSSDKError, WebSocketException):
            if (session.meta['id'] in self._uncertain_ids or session.meta.get('state') in SUSPECT_STATES
                    or session.meta.get('recording_uncertain')):
                raise RuntimeError('尚无法确认上次录制已结束。请打开录制预设，重新检查录制状态，再恢复整理。')
            return
        try:
            if client.get_record_status().output_active:
                directory = Path(client.send('GetRecordDirectory').record_directory).resolve()
                if directory == session.path.resolve():
                    raise RuntimeError('此场次仍在录制，请先结束录制。')
            self._uncertain_ids.discard(session.meta['id'])
        finally:
            try:client.disconnect()
            except Exception:pass

    def _processing_settings(self, session):
        # A display name is not a preset identity. Historical language/vocabulary
        # belong to the session, even if its preset was renamed or another preset
        # now has the same name. Only the chosen transcription engine and its
        # execution options come from the current saved configuration.
        cfg = deepcopy(session.meta['settings'])
        if session.meta.get('narration') is False:
            raise RuntimeError('这一场录制时没有麦克风，没有可转写的口述。')
        for key in ('model', 'device', 'compute_type', 'transcription_provider', 'qwen_region', 'qwen_model'):
            if key in self._cfg:
                cfg[key] = deepcopy(self._cfg[key])
        self._require_transcription(cfg)
        self._check_unknown_submission(session)
        return cfg

    def _check_unknown_submission(self, session):
        for file in (session.path / '转写原始').glob('*/云端任务.json'):
            self._contained_file(session, str(file))
            job = recorder.read(file)
            if job.get('state') == 'SUBMITTING' and not job.get('task_id'):
                raise RuntimeError('此场次存在结果不明的云端提交。请先恢复原任务编号，避免重复上传和计费。')

    def _enqueue_processing(self, session, cfg, restore=None):
        """Admission runs under the operation lock; processing never holds it."""
        with self._lock:
            if self._background_for(session.path):
                raise RuntimeError('此场次已在后台整理或排队，请等待当前任务结束。')
            if self._active and self._active.path.resolve() == session.path.resolve():
                raise RuntimeError('此场次仍在录制，请先结束录制。')
            job = dict(id=uuid.uuid4().hex, session_id=session.meta['id'],
                       game=session.meta.get('game', ''), path=session.path.resolve(),
                       state='queued', detail='等待后台整理',
                       settings=deepcopy(recorder.session_settings(cfg)))

            @recorder.session_lock
            def reserve(owned):
                # The worker may have finished between discovery and locking.
                owned.meta = recorder.read(owned.path / 'session.json')
                if restore:
                    from qwen_transcription import restore_task
                    folder, task_id = self._cloud_recovery_target(owned, restore)
                    restore_task(folder, task_id)
                else:
                    self._check_unknown_submission(owned)
                owned.update(state='待整理', background_processing={
                    **self._job_summary(job), 'settings': deepcopy(job['settings'])})

            reserve(session)
            self._background_history.pop(str(job['path']), None)
            self._background_jobs[job['id']] = job
            if self._background_thread is None:
                self._background_thread = threading.Thread(target=self._process_queue,
                    daemon=True, name='desktop-background-processing')
                self._background_thread.start()
            return ok({'queued': True, 'id': job['id'], 'session_id': job['session_id']})

    def _process_queue(self):
        while True:
            with self._lock:
                job = next(iter(self._background_jobs.values()), None)
                if job is None:
                    self._background_thread = None
                    return
                job.update(state='running', detail='正在准备整理')

            def progress(text, **unused):
                # Never let a UI callback interrupt child-process reaping, nor
                # write foreground activity owned by a newer recording.
                try:
                    with self._lock:
                        job['detail'] = self._safe_text(text)
                except Exception:
                    pass

            failure = None
            try:
                with self._operation_lock:
                    path = job['path']
                    if path.resolve() != path or (path / 'session.json').resolve().parent != path:
                        raise ValueError('后台场次路径已变化，已停止整理。')
                    session = recorder.Session(path)
                    if session.meta['id'] != job['session_id']:
                        raise ValueError('后台场次归属已变化，已停止整理。')
                    self._ensure_not_recording(session)
                    self._require_transcription(job['settings'])
                    self._check_unknown_submission(session)
                process_isolated(session, progress, transcription_settings=deepcopy(job['settings']))
                if recorder.read(path / 'session.json').get('state') != '可回看':
                    raise RuntimeError('整理进程未确认完成，原始资料已保留。')
            except Exception as error:
                failure = self._safe_text(error)
            try:
                session = recorder.Session(job['path'])

                @recorder.session_lock
                def finish(owned):
                    owned.meta = recorder.read(owned.path / 'session.json')
                    if (owned.meta.get('background_processing') or {}).get('id') != job['id']:
                        return
                    changes = {'background_processing': None}
                    if failure and owned.meta.get('state') != '可回看':
                        changes.update(state='失败', error=failure)
                    owned.update(**changes)

                finish(session)
            except Exception as error:
                failure = failure or self._safe_text(error)
            with self._lock:
                job.update(state='failed' if failure else 'completed',
                           detail=failure or '整理完成，原始录像与复盘已保留。')
                self._background_history[str(job['path'])] = job
                self._background_jobs.pop(job['id'], None)

    def process_session(self, id):
        try:
            with self._lock:
                self._guard(allow_active=True)
            with self._operation_lock:
                with self._lock:
                    self._guard(allow_active=True)
                    session = self._session(id)
                    if self._background_for(session.path):
                        raise RuntimeError('此场次已在后台整理或排队，请等待当前任务结束。')
                    cfg = self._processing_settings(session)
                self._ensure_not_recording(session)
                return self._enqueue_processing(session, cfg)
        except Exception as error:
            return self._error(error)

    def open_review(self, id):
        return self._open_review(id)

    def review_at(self, id, at, focus=None, locate=False):
        """Insight evidence and desk rows open a review at their moment; not a main-window bridge method.
        `locate`: 定位 / 跟随剪贴板, whose reviews reuse one window."""
        return self._open_review(id, at, focus, locate)

    def _open_review(self, id, at=None, focus=None, locate=False):
        admitted = False
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                session = self._session(id)
                if self._active and self._active.path == session.path:
                    raise RuntimeError('此场次仍在录制，请先结束并保存。')
                self._contained_file(session, '录像.mp4')
                opener = self._review_opener
                if opener is None:
                    raise RuntimeError('回看窗口尚未就绪。')
                self._review_opening += 1
                admitted = True
            if locate:
                return ok(opener(session, at, focus, locate=True))
            return ok(opener(session) if at is None else opener(session, at) if focus is None else opener(session, at, focus))
        except Exception as error:
            return self._error(error)
        finally:
            if admitted:
                with self._lock:
                    self._review_opening -= 1

    def set_review_opener(self, opener):
        self._review_opener = opener

    def open_insight(self):
        admitted = False
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                vault = Path(self._cfg['vault']).resolve()
                # Path 1: the insight window reads the current vault's analysed sessions.
                if not (vault / '场次').is_dir():
                    raise RuntimeError('当前资料库还没有场次。')
                opener = self._insight_opener
                if opener is None:
                    raise RuntimeError('洞察窗口尚未就绪。')
                self._review_opening += 1
                admitted = True
            return ok(opener(vault))
        except Exception as error:
            return self._error(error)
        finally:
            if admitted:
                with self._lock:
                    self._review_opening -= 1

    def set_insight_opener(self, opener):
        self._insight_opener = opener

    def open_desk(self, tab='sessions'):
        """Open (or bring forward) the current game's 场次库 or 洞察 window."""
        if tab not in ('sessions', 'insight'):
            return self._error(ValueError('只有“场次库”和“洞察”两个窗口。'))
        return self._open_desk(tab)

    def show_in_insight(self, session_id, instance_id, issue):
        """Path 1: a judgment's 洞察 link in the 场次库 window opens 洞察 with that evidence selected."""
        if not all(isinstance(value, str) and 0 < len(value) <= 200 for value in (session_id, instance_id, issue)):
            return self._error(ValueError('洞察链接无效。'))
        return self._open_desk('insight', (session_id, instance_id, issue))

    def _open_desk(self, tab, focus=None):
        admitted = False
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                vault = Path(self._cfg['vault']).resolve()
                if not (vault / '场次').is_dir():
                    raise RuntimeError('当前游戏还没有场次。')
                opener = getattr(self, '_desk_opener', None)
                if opener is None:
                    raise RuntimeError('场次库和洞察窗口尚未就绪。')
                self._review_opening += 1
                admitted = True
            return ok(opener(vault, tab, focus) if focus else opener(vault, tab))
        except Exception as error:
            return self._error(error)
        finally:
            if admitted:
                with self._lock:
                    self._review_opening -= 1

    def set_desk_hooks(self, opener, follow):
        """场次库 and 洞察 follow the current game: `follow(vault)` runs after the game is switched."""
        self._desk_opener = opener
        self._desk_follow = follow

    def rename_session(self, id, name):
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                session = self._session(id)
                if self._active and self._active.path.resolve() == session.path.resolve():
                    raise RuntimeError('请先结束本场次录制，再修改场次名称。')
            from session_metadata import rename_session
            return ok(rename_session(session.path, name))
        except Exception as error:
            return self._error(error)

    def set_acceptance(self, id, on, target=''):
        """Path 1: the 场次库 detail marks a session as version acceptance; cross-session analysis then leaves it out."""
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                session = self._session(id)
                if self._active and self._active.path.resolve() == session.path.resolve():
                    raise RuntimeError('请先结束本场次录制，再标记版本验收。')
            from session_metadata import set_acceptance
            return ok(set_acceptance(session.path, on, target))
        except Exception as error:
            return self._error(error)

    def front_windows(self, id):
        """Path 1: the 场次库 detail lists every window that was in front, to pick the game from after the recording."""
        try:
            session = self._session(id)
            from input_capture import front_candidates
            meta = recorder.read(session.path / 'session.json')
            return ok(dict(windows=front_candidates(session.path, meta, float((meta.get('media') or {}).get('duration') or 0))))
        except Exception as error:
            return self._error(error)

    def set_game_windows(self, id, windows):
        try:
            with self._lock:
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('记录器正在关闭。')
                session = self._session(id)
                if self._active and self._active.path.resolve() == session.path.resolve():
                    raise RuntimeError('请先结束本场次录制，再改游戏窗口。')
            from session_metadata import set_game_windows
            set_game_windows(session.path, windows)
            return self.front_windows(id)
        except Exception as error:
            return self._error(error)

    def package_session(self, id):
        def work():
            session = self._session(id)
            with self._lock:
                if self._background_for(session.path):
                    raise RuntimeError('此场次仍在后台整理或排队，请等待整理结束后打包。')
            self._ensure_not_recording(session)
            result = session.package()
            self._progress('已打包并校验：' + str(result), status='打包完成')
            open_externally(result.parent, os.startfile)
        return self._launch('export', work, status='正在打包并校验')

    def open_folder(self, id=None):
        try:
            with self._lock:
                path = self._session(id).path if id is not None else Path(self._cfg['vault']).resolve()
            if not path.is_dir():
                raise ValueError('资料目录尚未创建，请先保存设置。')
            open_externally(path, os.startfile)
            return ok({'requested': True})
        except Exception as error:
            return self._error(error)

    def open_raw(self, id):
        try:
            with self._lock:
                self._guard()
                session = self._session(id)
                file = self._contained_file(session, session.recording_path().name)
                open_externally(file, os.startfile)
                return ok({'requested': True})
        except Exception as error:
            return self._error(error)

    def save_cloud_key(self, key):
        with self._lock:
            try:
                self._guard()
                if not isinstance(key, str):
                    raise ValueError('请输入完整的 API Key。')
                secret_store.save_key(key, directory=self.root / 'state/secrets')
                self._readiness.update(ready=False, checking=True)
                self._request_readiness()
                return ok({'saved': True})
            except Exception:
                return self._error('密钥保存失败。请检查完整性；密钥只使用当前 Windows 用户的 DPAPI 加密保存。')

    def verify_cloud_key(self):
        def work():
            from qwen_transcription import check_connection, MODEL
            try:
                key = secret_store.load_key(directory=self.root / 'state/secrets')
                result = check_connection(key, {'region': 'beijing', 'model': MODEL})
            except Exception:
                raise RuntimeError('Qwen 密钥或上传权限验证未通过，请检查密钥、网络及北京地域权限。此次未上传录音。') from None
            self._progress(result, status='密钥验证完成')
        return self._launch('processing', work, status='验证 Qwen 权限（不上传录音）')

    def recover_cloud_task(self, id, task_id):
        if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id):
            return self._error('任务编号格式不正确。')
        try:
            with self._lock:
                self._guard(allow_active=True)
            with self._operation_lock:
                with self._lock:
                    self._guard(allow_active=True)
                    session = self._session(id)
                    # Restoring keeps the original cache fingerprint, independent
                    # of the preset selected when this recovery was requested.
                    cfg = deepcopy(session.meta['settings'])
                    self._require_transcription(cfg)
                self._ensure_not_recording(session)
                return self._enqueue_processing(session, cfg, restore=task_id)
        except Exception as error:
            return self._error(error)

    def _cloud_recovery_target(self, session, task_id):
        if session.meta.get('settings', {}).get('transcription_provider') != 'qwen':
            raise ValueError('此场次没有可恢复的 Qwen 转写任务。')
        cache = session.meta.get('transcription_cache')
        if not isinstance(cache, str) or not cache:
            raise ValueError('此场次没有转写缓存，不能绑定云端任务。')
        folder = (session.path / cache).resolve()
        if not folder.is_relative_to((session.path / '转写原始').resolve()):
            raise ValueError('转写缓存路径无效。')
        job = recorder.read(self._contained_file(session, str(folder / '云端任务.json')))
        if job.get('task_id') and job['task_id'] != task_id:
            raise ValueError('已保存的任务编号不同，已拒绝覆盖。')
        return folder, task_id

    def model_action(self, action, path=None):
        with self._lock:
            try:
                self._guard()
                if action == 'pause':
                    result = self._model.pause_download()
                elif action in ('download', 'import'):
                    if path is not None:
                        if not isinstance(path, str) or not Path(path).is_absolute():
                            raise ValueError('请选择模型目录的绝对路径。')
                    if action == 'download':
                        result = self._model.start_download(path)
                    elif path:
                        result = self._model.use_existing(path)
                    else:
                        raise ValueError('请选择已有模型目录。')
                else:
                    raise ValueError('模型操作无效。')
                if isinstance(result, dict) and not result.get('ok', True):
                    return self._error(result.get('error', '模型操作未完成。'))
                return ok(self.get_state()['data']['model'])
            except Exception as error:
                return self._error(error)

    def ocr_action(self, action):
        with self._lock:
            try:
                self._guard()
                if action == 'pause':
                    result = self._ocr.pause_download()
                elif action == 'download':
                    result = self._ocr.start_download()
                else:
                    raise ValueError('识别组件操作无效。')
                if isinstance(result, dict) and not result.get('ok', True):
                    return self._error(result.get('error', '识别组件操作未完成。'))
                return ok(self.get_state()['data']['ocr'])
            except Exception as error:
                return self._error(error)

    def set_update_lifecycle(self, review_count, close_windows):
        """Native callbacks stay outside the JavaScript bridge."""
        with self._lock:
            self._update_review_count = review_count
            self._update_close_windows = close_windows

    def sync_components(self):
        """Called by the native window-loaded event: after an update, the skills and OCR component the user already has
        follow the app to the new version (component_sync). The main window says what was brought along."""
        import component_sync
        with self._lock:
            if self._closed.is_set() or self._exit_pending:
                return
            try:
                self._component_sync = component_sync.run(self.root, Path.home(), time.strftime('%Y%m%d-%H%M%S'),
                                                          self._ocr, self._ocr_builtin)
            except Exception:
                # Opening the recorder comes first; the manual install button stays available.
                return

    def check_startup_update(self):
        """Called by the native window-loaded event, never by state polling."""
        with self._lock:
            if self._closed.is_set() or self._exit_pending:
                return
            # UpdateManager starts a separate worker; recording readiness and
            # activity are independent, including when discovery fails offline.
            try:
                self._updates.check_on_startup()
            except Exception:
                # A UI lifecycle callback must not prevent opening the recorder.
                # Manual checking remains available through update_action.
                return

    def _update_blockers(self, model=None, *, installing=False):
        """Read-only eligibility. Never call close_allowed or pause a worker."""
        reasons=[]
        if self._update_pending_cancel is not None:
            reasons.append('更新助手尚未确认取消，请重试取消后再关闭应用。')
        elif self._closed.is_set() or (self._exit_pending and not installing):
            reasons.append('应用正在关闭，请等待当前操作完成。')
        if self._active is not None:
            reasons.append('请先结束录制并等待录像保存完成。')
        if self._uncertain_ids or self._obs_uncertain:
            reasons.append('尚无法确认录制已结束，请先重新连接录制引擎。')
        if self._activity['busy'] and self._activity['kind'] not in ('devices','idle'):
            reasons.append('当前操作尚未完成，请等待保存、整理或导出结束。')
        if self._background_jobs or (self._background_thread and self._background_thread.is_alive()):
            reasons.append('还有场次正在整理或排队，请等待完成。')
        state=(model if model is not None else self._model.status()).get('state')
        if state in ('downloading','verifying') or self._model.wait(timeout=0) is False:
            reasons.append('本地模型正在下载或校验，请先暂停并等待文件保存。')
        if self._ocr.status().get('state') in ('downloading','verifying') or self._ocr.wait(timeout=0) is False:
            reasons.append('识别组件正在下载或安装，请先暂停并等待文件保存。')
        if self._dialog_open:
            reasons.append('请先完成或取消当前文件选择。')
        if self._review_opening:
            reasons.append('回看窗口正在打开，请稍候。')
        if self._update_close_windows is None:
            reasons.append('更新窗口尚未就绪，请稍候。')
        return reasons

    def _update_snapshot(self, model=None):
        snapshot=dict(self._updates.snapshot())
        blockers=self._update_blockers(model)
        try:count=max(0,int(self._update_review_count()))
        except Exception:
            count=0
            blockers.append('暂时无法确认回看窗口状态。')
        snapshot.update(can_install=snapshot.get('state')=='ready' and not blockers and not self._update_installing,
                        install_blockers=blockers,review_count=count,
                        cancel_pending=self._update_pending_cancel is not None)
        if self._update_install_error:
            snapshot['error']=self._update_install_error
        if snapshot.get('error'):snapshot['error']=self._safe_text(snapshot['error'])
        return snapshot

    def update_action(self, payload):
        try:
            if not isinstance(payload,dict):raise ValueError('更新操作无效。')
            action=payload.get('action')
            if action not in ('check','download','cancel','install','open_release'):
                raise ValueError('更新操作无效。')
            with self._lock:
                if action=='cancel' and self._update_pending_cancel is not None:
                    if self._update_thread and self._update_thread.is_alive():
                        return ok({'started':True})
                    self._update_thread=threading.Thread(target=self._retry_update_cancel,daemon=False,
                        name='portable-update-cancel')
                    self._update_thread.start()
                    return ok({'started':True})
                if self._closed.is_set() or self._exit_pending:
                    raise RuntimeError('应用正在关闭，请等待当前操作完成。')
                if action=='install':
                    blockers=self._update_blockers()
                    if blockers:raise RuntimeError('\n'.join(blockers))
                    if self._updates.snapshot().get('state')!='ready':
                        raise RuntimeError('请先完成更新包下载与校验。')
                    self._invalidate_device_inventory(running_only=True)
                    self._exit_pending=self._update_installing=True
                    self._update_install_error=None
                    self._update_thread=threading.Thread(target=self._install_update,daemon=False,name='portable-update-close')
                    self._update_thread.start()
                    return ok({'started':True})
                self._update_install_error=None
                if action=='check':
                    include=payload.get('include_prerelease',False)
                    if type(include) is not bool:raise ValueError('预览版选项必须为开启或关闭。')
                    result=self._updates.check(include_prerelease=include)
                elif action=='download':result=self._updates.download()
                elif action=='cancel':result=self._updates.cancel()
                else:
                    from urllib.parse import urlsplit
                    url=self._updates.snapshot().get('release_url') or 'https://github.com/Elkhiffa/think-aloud-recorder/releases'
                    parts=urlsplit(url)
                    if (parts.scheme!='https' or parts.netloc!='github.com' or parts.query or parts.fragment
                            or not (parts.path=='/Elkhiffa/think-aloud-recorder/releases'
                                    or parts.path.startswith('/Elkhiffa/think-aloud-recorder/releases/tag/'))):
                        raise ValueError('更新发布页地址无效。')
                    if not open_externally(url, webbrowser.open):raise RuntimeError('未能打开 GitHub 发布页，请稍后重试。')
                    result=None
                if isinstance(result,dict) and result.get('ok') is False:
                    raise RuntimeError(result.get('error') or '更新操作未完成。')
                return ok(self._update_snapshot())
        except Exception as error:
            return self._error(error)

    def _install_update(self):
        prepared=None
        try:
            # Admission set _exit_pending under the same lock used by record,
            # model, processing and viewer creation. Drain any idle OBS probe.
            with self._operation_lock:
                with self._lock:
                    blockers=self._update_blockers(installing=True)
                    if blockers:raise RuntimeError('\n'.join(blockers))
                prepared=self._updates.prepare_install(os.getpid())
                result=recorder.shutdown_owned_obs(self.root)
                if result.get('status') not in ('closed','terminated_after_close_timeout','not_owned','already_exited'):
                    raise RuntimeError('录制引擎尚未确认正常退出，未开始更新。请检查 OBS 后重试。')
                with self._lock:self._obs_shutdown_result=dict(result)
                launched=self._updates.launch_install(prepared)
                if not isinstance(launched,dict) or launched.get('ready') is not True:
                    raise RuntimeError('更新助手尚未确认就绪，未关闭应用窗口。')
                with self._lock:self._update_commit=True
                self._update_close_windows()
        except Exception as error:
            if prepared is not None:
                # Revoke native close permission before attempting cancellation.
                # A failed durable write must never turn into a later install
                # when the user closes the app through the ordinary window X.
                with self._lock:
                    self._update_commit=False
                    self._closed.clear()
                    self._update_pending_cancel=prepared
                try:self._cancel_prepared_update(prepared)
                except Exception:
                    with self._lock:
                        self._update_install_error='更新助手尚未确认取消。应用已阻止关闭，请点击“重试取消”。'
                    return
            self._restore_after_update_failure(error)

    def _cancel_prepared_update(self, prepared):
        result=self._updates.cancel_install(prepared)
        if not isinstance(result,dict) or result.get('cancelled') is not True:
            raise RuntimeError('更新助手未确认取消。')

    def _retry_update_cancel(self):
        with self._lock:prepared=self._update_pending_cancel
        if prepared is None:return
        try:self._cancel_prepared_update(prepared)
        except Exception:
            with self._lock:
                self._update_install_error='更新助手尚未确认取消。应用已阻止关闭，请点击“重试取消”。'
            return
        self._restore_after_update_failure('已取消这次安装，当前版本保留。')

    def _restore_after_update_failure(self, error):
        # Reopen only this app's connection gate, never adopt or kill OBS.
        # Do not reach here while an unrevoked helper could still install.
        with recorder._obs_process_lock:
            recorder._obs_closed_roots.discard(self.root)
        with self._lock:
            self._obs_shutdown_result=None
            self._closed.clear()
            self._update_pending_cancel=None
            self._exit_pending=self._update_installing=self._update_commit=False
            self._update_install_error=self._safe_text(error)
            if not self._monitor.is_alive():
                self._monitor=threading.Thread(target=self._monitor_loop,daemon=True,name='recording-health')
                self._monitor.start()
        self._request_readiness(invalidate=True)


    def _recover(self):
        connected = False
        recording_path = None
        interrupted = False
        active_unknown = False
        try:
            with recorder.obs_connection(False) as client:
                recording = client.get_record_status()
                if recording.output_active:
                    # A positive status alone cannot establish whose recording this
                    # is. Do not classify other sessions as stopped until its output
                    # directory is also known.
                    active_unknown = True
                    directory = client.send('GetRecordDirectory').record_directory
                    if not isinstance(directory, str) or not directory or not Path(directory).is_absolute():
                        raise ValueError('OBS 未返回可确认的录制目录。')
                    recording_path = Path(directory).resolve()
                    active_unknown = False
                connected = True
        except Exception:
            pass
        with self._lock:
            self._obs_uncertain = active_unknown or (self._obs_uncertain and not connected)
            for ident, path in self._session_paths().items():
                if self._background_for(path):
                    continue
                session = recorder.Session(path)
                if recording_path == path:
                    if session.meta.get('test'):
                        self._progress('OBS 正在录制合成测试场次，未接管或停止它。')
                        continue
                    if self._active and self._active.path.resolve() == path.resolve():
                        session = self._active
                    else:
                        session.finish_inputs(interrupted=True,error='上次操作采集已中断，恢复录像连接不会重新开启采集。')
                    self._arm_microphone_alert(session)
                    self._active = session
                    self._uncertain_ids.discard(ident)
                    session.update(state='录制中', recording_uncertain=False)
                    self._progress('已接回 OBS 确认仍在进行的录制。', status='录制中')
                elif (session.meta.get('state') in SUSPECT_STATES | {'转写中'}
                      or session.meta.get('recording_uncertain') or session.meta.get('background_processing')):
                    uncertain = not connected and (session.meta.get('state') in SUSPECT_STATES or session.meta.get('recording_uncertain'))
                    if uncertain:
                        self._uncertain_ids.add(ident)
                    else:
                        self._uncertain_ids.discard(ident)
                    try:
                        @recorder.session_lock
                        def recover(owned):
                            owned.meta = recorder.read(owned.path / 'session.json')
                            if owned.meta.get('state') == '可回看':
                                if owned.meta.get('background_processing'):
                                    owned.update(background_processing=None)
                                return False
                            if owned.meta.get('background_processing'):
                                owned.update(state='待整理', background_processing=None,
                                    warning='上次后台整理已中断，原始资料已保留。请手动恢复整理；不会自动上传。')
                                return True
                            if owned.meta.get('state') in SUSPECT_STATES | {'转写中'} or owned.meta.get('recording_uncertain'):
                                active = self._active
                                capture_owner = active if active and active.path.resolve() == owned.path.resolve() else owned
                                capture_owner.finish_inputs(interrupted=True,error='上次录制或操作采集已中断。')
                                owned.update(state='失败', recording_uncertain=bool(uncertain),
                                    error='上次操作中断，原始资料已保留。请恢复整理；状态不明时请先打开预设并重新检查录制状态。')
                                return True
                            return False
                        interrupted = recover(session) or interrupted
                    except RuntimeError:
                        self._progress('有场次仍由另一整理进程持有，已保留其状态。', status='场次正在后台整理')
                elif connected:
                    self._uncertain_ids.discard(ident)
            if self._obs_uncertain:
                self._progress('OBS 曾确认仍在录制，但当前无法确认录制目录。请打开预设并重新检查录制状态；暂不允许开始新作业或退出。',
                               status='录制归属待确认')
            if (self._active is None and not self._uncertain_ids and not self._obs_uncertain
                    and self._activity['status'] in ('检查上次场次', '检查录制状态')):
                # A completed startup check must not keep showing an in-flight
                # label. Keep specific errors and external-worker warnings intact.
                if interrupted:
                    self._progress('发现上次中断的场次，原始资料已保留，可在场次页恢复整理。', status='有场次待恢复')
                else:
                    self._activity['status'] = '待开始'

    def _monitor_loop(self):
        while not self._closed.wait(5):
            with self._lock:
                if self._activity['busy']:
                    continue
                idle = self._active is None and not self._uncertain_ids and not self._obs_uncertain
            if idle:
                self._request_readiness()
                continue
            self._launch('recording' if self._active else 'devices', self._inspect_recording if self._active else self._recover,
                         status='检查录制状态', allow_active=True)

    def _inspect_recording(self):
        with self._lock:
            session = self._active
        if session is None:
            return
        try:
            with recorder.obs_connection(False) as client:
                before = time.perf_counter()
                state = client.get_record_status()
                after = time.perf_counter()
                directory = Path(client.send('GetRecordDirectory').record_directory).resolve() if state.output_active else None
                picture = []
                if state.output_active and directory == session.path.resolve():
                    session.ensure_microphone_monitor(client)
                    try:
                        picture = session.picture.observe(client)
                    except Exception:
                        # Path 2: an engine that cannot answer about its picture still records it.
                        pass
        except Exception:
            # Inputs are timed by the system clock and go on; a busy machine
            # misses one answer far more often than the engine is gone.
            session.close_microphone_monitor()
            self._progress('无法连接 OBS，录像可能仍在继续。正在重连，请勿重复开始。', status='录制连接中断')
            return
        if not state.output_active:
            session.close_microphone_monitor()
            session.finish_inputs(interrupted=True,error='OBS 录制意外停止。')
            session.update(state='失败', error='OBS 录制意外停止。原录像已保留，请选择恢复整理。')
            with self._lock:
                self._active = None
            self._progress(session.meta['error'], status='录制已中断')
            return
        if directory != session.path.resolve():
            session.close_microphone_monitor()
            session.finish_inputs(interrupted=True,error='录制归属已变化，操作采集已停止。')
            session.update(state='失败', error='OBS 已切换到其他录制目录。本场次原文件已保留，未停止其他录制。')
            with self._lock:
                self._active = None
            self._progress(session.meta['error'], status='录制归属已变化')
            return
        session.observe_input_clock(state, before, after)
        if shutil.disk_usage(session.path).free < 2 * 1024 ** 3:
            session.stop()
            session.update(state='待整理', warning='磁盘剩余空间不足 2 GB，已停止并保存录像。')
            with self._lock:
                self._active = None
            self._progress(session.meta['warning'], status='待整理')
        else:
            self._report_recording_state(session,
                '录像正在保存，麦克风状态可在录制卡片中查看。', picture)

    def close_allowed(self, *, for_update=False):
        """Only durable work blocks close. Idle readiness never owns the window."""
        with self._lock:
            if self._update_installing:
                allowed=for_update and self._update_commit
                if allowed:
                    self._invalidate_device_inventory(running_only=True)
                    self._closed.set()
                return allowed
            foreground = self._activity['busy'] and self._activity['kind'] not in ('devices', 'idle')
            blocked = (foreground or self._active is not None or bool(self._uncertain_ids)
                       or bool(self._background_jobs) or self._obs_uncertain or self._dialog_open
                       or self._review_opening > 0)
            if not blocked:
                self._model.pause_download()
                self._ocr.pause_download()
                blocked = self._model.wait(timeout=0) is False or self._ocr.wait(timeout=0) is False
            if blocked:
                return False
            self._invalidate_device_inventory(running_only=True)
            self._closed.set()
            return True

    def update_close_ready(self):
        with self._lock:return self._update_installing and self._update_commit

    def update_in_progress(self):
        with self._lock:return self._update_installing

    def close_reason(self):
        with self._lock:
            if self._active is not None:
                return '当前场次仍在录制，退出前需要先保存录像。'
            if self._uncertain_ids or self._obs_uncertain:
                return '录制状态尚未确认，请先重新检查录制引擎。'
            if self._background_jobs:
                return '还有场次正在整理或排队，完成后可以安全关闭。'
            return '当前操作尚未完成，需要等到资料安全保存后关闭。'

    def shutdown(self):
        """Native-only cleanup after accepted close; idle probes finish first."""
        if not self._closed.is_set():
            return {'status': 'close_not_accepted'}
        with self._shutdown_lock:
            if self._active is not None:
                self._active.close_microphone_monitor()
                self._active.finish_inputs(interrupted=True,error='应用已关闭，操作采集已停止。')
            if self._obs_shutdown_result is None:
                timer = recorder.StageTimer()
                with self._operation_lock:
                    self._obs_shutdown_result = recorder.shutdown_owned_obs(self.root)
                # Path 5: an engine left running after close shows no window; the reason code
                # in the diagnostic file is the only place it can be read back from.
                self._record_timing('obs_shutdown', timer, status=self._obs_shutdown_result.get('status'))
            return dict(self._obs_shutdown_result)

    def finish_for_close(self):
        with self._lock:
            if self._uncertain_ids or self._obs_uncertain:
                raise RuntimeError('无法确认录制已停止，请先重新检查录制引擎。')
            if self._dialog_open:
                raise RuntimeError('请先完成或取消当前文件选择。')
            self._invalidate_device_inventory(running_only=True)
            self._exit_pending = True
        stop_requested = False
        try:
            while not self._closed.is_set():
                with self._lock:
                    if self._uncertain_ids or self._obs_uncertain:
                        raise RuntimeError('录制状态无法确认，请重新检查后关闭。')
                    active, busy = self._active is not None, self._activity['busy']
                    if active and not busy:
                        if stop_requested:
                            raise RuntimeError('录像尚未确认保存成功，请处理录制错误后再关闭。')
                        result = self.stop_recording()
                        if not result['ok']:
                            raise RuntimeError(result['error'])
                        stop_requested = True
                if self.close_allowed():
                    return
                self._closed.wait(.2)
        except Exception:
            with self._lock:
                self._exit_pending = False
            raise
