"""The chooser window: pictures of the open windows or the displays, one click picks."""
import threading


class PickerAPI:
    def __init__(self, kind, current, picked):
        self._kind, self._current, self._picked = kind, current, picked
        self._window = None

    def load(self):
        try:
            import device_inventory
            items = getattr(device_inventory, self._kind + '_pictures')()
        except Exception:
            return dict(ok=False, error='没能读取当前的' + ('窗口' if self._kind == 'window' else '显示器') + '，请重试。')
        return dict(ok=True, data=dict(kind=self._kind, current=self._current, items=items))

    def pick(self, value):
        if not isinstance(value, str) or not value:
            return dict(ok=False, error='请选择一项。')
        self._picked(value)
        # Closing from inside its own call would wait on itself.
        threading.Thread(target=self._window.destroy, daemon=True, name='capture-picker-close').start()
        return dict(ok=True)
