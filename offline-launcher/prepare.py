"""Use the recorder's existing offline verification and activation. No downloads, no profile writes."""
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
app = root / "程序" / "app"
assets = root / "配套文件" / "offline" / "models"
if Path.cwd().resolve() != app or Path(sys.executable).resolve() != app / "runtime" / "python.exe":
    raise SystemExit(4)
sys.path.insert(0, str(app))
from model_manager import ModelManager
from ocr_component import OcrComponent


def activate(manager):
    # Path 1: a user reopens this copy or moves it. Keep a different user-selected model.
    relative = manager.default_directory().relative_to(app / "models")
    target = assets / relative
    known = manager.resolve_model()
    if known:
        now = Path(known)
        if now == target:
            return True
        parts = target.relative_to(root).parts
        if now.parts[-len(parts):] != parts or not target.is_dir():
            return True
    # Path 5: an incomplete transfer must not try to download anything.
    if not target.is_dir():
        return False
    answer = manager.use_existing(target)
    if not answer['ok'] or not manager.wait():
        return False
    result = manager.status()
    return result['state'] == 'ready' and Path(result['path']) == target


def prepare():
    result = 0
    for bit, kind in ((1, ModelManager), (2, OcrComponent)):
        try:
            ready = activate(kind(app))
        except (OSError, ValueError, RuntimeError):
            ready = False
        if not ready:
            result |= bit
    return result


if __name__ == '__main__':
    sys.exit(prepare())
