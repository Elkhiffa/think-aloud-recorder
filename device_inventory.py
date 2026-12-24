"""Read Windows device identities without opening capture streams or OBS sources.

IDs follow OBS's WASAPI/window/display property formats. These are availability
checks; configure_scene still verifies the selected target against OBS before
recording. No input listeners or microphone samples are read here; window pixels
are read only by window_pictures(), for the picker, and are not stored.
"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import os
import uuid

import psutil


def item(name, value):
    return dict(itemName=name, itemValue=value, itemEnabled=True)


def window_id(title, window_class, executable):
    return ':'.join(value.replace('#', '#22').replace(':', '#3A')
                    for value in (title, window_class, executable))


def _dll(name, signatures):
    dll = C.WinDLL(name, use_last_error=True)
    for method, args, result in signatures:
        fn = getattr(dll, method)
        fn.argtypes, fn.restype = args, result
    return dll


class GUID(C.Structure):
    _fields_ = [('bytes', C.c_ubyte * 16)]

    def __init__(self, value):
        super().__init__((C.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


class PropertyKey(C.Structure):
    _fields_ = [('fmtid', GUID), ('pid', W.DWORD)]


class VariantData(C.Union):
    _fields_ = [('pointer', C.c_void_p), ('alignment', C.c_ulonglong * 2)]


class PropVariant(C.Structure):
    _fields_ = [('vt', W.USHORT), ('reserved', W.USHORT * 3), ('data', VariantData)]


def _com(pointer, index, args=(), result=C.c_int32):
    table = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(result, C.c_void_p, *args)(table[index])


def _checked(hr):
    if hr < 0:
        raise OSError('Windows 设备查询失败：0x%08X' % (hr & 0xffffffff))


@contextmanager
def _interface():
    pointer = C.c_void_p()
    try:
        yield pointer
    finally:
        if pointer.value:
            _com(pointer, 2, result=W.ULONG)(pointer)  # IUnknown::Release


def microphones():
    """IMMDevice enumeration only; never call IMMDevice::Activate/IAudioClient."""
    ole = _dll('ole32', [
        ('CoInitializeEx', [C.c_void_p, W.DWORD], C.c_int32),
        ('CoUninitialize', [], None),
        ('CoCreateInstance', [C.POINTER(GUID), C.c_void_p, W.DWORD, C.POINTER(GUID), C.POINTER(C.c_void_p)], C.c_int32),
        ('CoTaskMemFree', [C.c_void_p], None),
        ('PropVariantClear', [C.POINTER(PropVariant)], C.c_int32),
    ])
    initialized = ole.CoInitializeEx(None, 0)
    # A caller's STA is also valid. Balance only our successful COM initialize.
    if initialized not in (0, 1, -2147417850):
        _checked(initialized)
    try:
        with _interface() as enumerator, _interface() as collection:
            _checked(ole.CoCreateInstance(C.byref(GUID('bcde0395-e52f-467c-8e3d-c4579291692e')), None, 1,
                C.byref(GUID('a95664d2-9614-4f35-a746-de8db63617e6')), C.byref(enumerator)))
            _checked(_com(enumerator, 3, (C.c_int, W.DWORD, C.POINTER(C.c_void_p)))(
                enumerator, 1, 1, C.byref(collection)))  # eCapture, DEVICE_STATE_ACTIVE
            count = W.UINT()
            _checked(_com(collection, 3, (C.POINTER(W.UINT),))(collection, C.byref(count)))
            result = []
            for index in range(count.value):
                with _interface() as device, _interface() as properties:
                    if _com(collection, 4, (W.UINT, C.POINTER(C.c_void_p)))(collection, index, C.byref(device)) < 0:
                        continue  # May disappear during enumeration.
                    identity = C.c_void_p()
                    try:
                        _checked(_com(device, 5, (C.POINTER(C.c_void_p),))(device, C.byref(identity)))
                        value = C.wstring_at(identity) if identity.value else ''
                    finally:
                        ole.CoTaskMemFree(identity)
                    if not value:
                        continue
                    label = value
                    if _com(device, 4, (W.DWORD, C.POINTER(C.c_void_p)))(device, 0, C.byref(properties)) >= 0:
                        key = PropertyKey(GUID('a45c254e-df1c-4efd-8020-67d146a850e0'), 14)
                        variant = PropVariant()
                        try:
                            hr = _com(properties, 5, (C.POINTER(PropertyKey), C.POINTER(PropVariant)))(
                                properties, C.byref(key), C.byref(variant))
                            if hr >= 0 and variant.vt == 31 and variant.data.pointer:
                                label = C.wstring_at(variant.data.pointer) or value
                        finally:
                            ole.PropVariantClear(C.byref(variant))
                    result.append(item(label, value))
            with _interface() as default:
                hr = _com(enumerator, 4, (C.c_int, C.c_int, C.POINTER(C.c_void_p)))(
                    enumerator, 1, 2, C.byref(default))  # Same eCommunications default as OBS.
                if hr >= 0 and default.value and result:
                    result.insert(0, item('默认麦克风', 'default'))
            return result
    finally:
        if initialized in (0, 1):
            ole.CoUninitialize()


class MonitorInfo(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT), ('rcWork', W.RECT),
                ('dwFlags', W.DWORD), ('szDevice', W.WCHAR * 32)]


class DisplayDevice(C.Structure):
    _fields_ = [('cb', W.DWORD), ('DeviceName', W.WCHAR * 32), ('DeviceString', W.WCHAR * 128),
                ('StateFlags', W.DWORD), ('DeviceID', W.WCHAR * 128), ('DeviceKey', W.WCHAR * 128)]


def monitor_pictures(limit=(480, 300)):
    """[{itemName, itemValue, picture}]: what each display shows at this moment."""
    return monitors(limit)


def monitors(pictures=None):
    callback = C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)
    user = _dll('user32', [
        ('EnumDisplayMonitors', [W.HDC, C.POINTER(W.RECT), callback, W.LPARAM], W.BOOL),
        ('GetMonitorInfoW', [W.HANDLE, C.POINTER(MonitorInfo)], W.BOOL),
        ('EnumDisplayDevicesW', [W.LPCWSTR, W.DWORD, C.POINTER(DisplayDevice), W.DWORD], W.BOOL),
        ('GetDC', [W.HWND], W.HDC), ('ReleaseDC', [W.HWND, W.HDC], C.c_int),
    ])
    gdi = _gdi() if pictures else None
    result = []

    def picture(rect):
        width, height = rect.right-rect.left, rect.bottom-rect.top
        screen = user.GetDC(None)
        if not screen or width < 16 or height < 16:
            return ''
        try:
            return _reduced(gdi, screen, screen, rect.left, rect.top, width, height, pictures)
        finally:
            user.ReleaseDC(None, screen)

    @callback
    def visit(handle, _dc, _rect, _data):
        info = MonitorInfo(cbSize=C.sizeof(MonitorInfo))
        if user.GetMonitorInfoW(handle, C.byref(info)):
            device = DisplayDevice(cb=C.sizeof(DisplayDevice))
            found = user.EnumDisplayDevicesW(info.szDevice, 0, C.byref(device), 1)
            identity = device.DeviceID if found and device.DeviceID else info.szDevice
            rect = info.rcMonitor
            label = f'{device.DeviceString or info.szDevice}: {rect.right-rect.left}×{rect.bottom-rect.top}'
            if info.dwFlags & 1:
                label += '（主显示器）'
            result.append(dict(item(label, identity), picture=picture(rect)) if pictures else item(label, identity))
        return True

    if not user.EnumDisplayMonitors(None, None, visit, 0):
        raise OSError('无法读取当前显示器列表。')
    return result


def _png(width, height, bgrx):
    import struct, zlib
    stride, rows = width * 4, bytearray()
    for y in range(height):
        line, rgb = bgrx[y*stride:(y+1)*stride], bytearray(width*3)
        rgb[0::3], rgb[1::3], rgb[2::3] = line[2::4], line[1::4], line[0::4]
        rows += b'\0' + rgb

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))


def _gdi():
    return _dll('gdi32', [
        ('CreateCompatibleDC', [W.HDC], W.HDC), ('CreateCompatibleBitmap', [W.HDC, C.c_int, C.c_int], W.HBITMAP),
        ('SelectObject', [W.HDC, W.HGDIOBJ], W.HGDIOBJ), ('DeleteObject', [W.HGDIOBJ], W.BOOL),
        ('DeleteDC', [W.HDC], W.BOOL), ('SetStretchBltMode', [W.HDC, C.c_int], C.c_int),
        ('StretchBlt', [W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.DWORD], W.BOOL),
        ('GetStockObject', [C.c_int], W.HGDIOBJ),
        ('GetDIBits', [W.HDC, W.HBITMAP, C.c_uint, C.c_uint, C.c_void_p, C.c_void_p, C.c_uint], C.c_int)])


def _reduced(gdi, like, source, x, y, width, height, limit):
    """The source rectangle, shrunk to fit `limit`, as a PNG data URL ('' when it cannot be read)."""
    scale = min(limit[0]/width, limit[1]/height, 1)
    small = max(1, round(width*scale)), max(1, round(height*scale))
    small_dc, reduced = gdi.CreateCompatibleDC(like), gdi.CreateCompatibleBitmap(like, *small)
    try:
        gdi.SelectObject(small_dc, reduced)
        gdi.SetStretchBltMode(small_dc, 4)
        if not gdi.StretchBlt(small_dc, 0, 0, small[0], small[1], source, x, y, width, height, 0x00CC0020):
            return ''
        header = (C.c_int32*10)(40, small[0], -small[1], 1 | 32 << 16, 0, 0, 0, 0, 0, 0)
        pixels = C.create_string_buffer(small[0]*small[1]*4)
        gdi.SelectObject(small_dc, gdi.GetStockObject(0))
        if not gdi.GetDIBits(small_dc, reduced, 0, small[1], pixels, header, 0):
            return ''
        import base64
        return 'data:image/png;base64,' + base64.b64encode(_png(small[0], small[1], pixels.raw)).decode('ascii')
    finally:
        gdi.DeleteObject(reduced)
        gdi.DeleteDC(small_dc)


def _picture(user, gdi, handle, limit):
    """A small picture of one window as it is now, without bringing it forward.

    A minimised window has nothing to show and yields ''."""
    rect = W.RECT()
    if user.IsIconic(handle) or not user.GetWindowRect(handle, C.byref(rect)):
        return ''
    width, height = rect.right-rect.left, rect.bottom-rect.top
    if width < 16 or height < 16:
        return ''
    window_dc = user.GetWindowDC(handle)
    if not window_dc:
        return ''
    full_dc, full = gdi.CreateCompatibleDC(window_dc), gdi.CreateCompatibleBitmap(window_dc, width, height)
    try:
        gdi.SelectObject(full_dc, full)
        # PW_RENDERFULLCONTENT: also pictures windows drawn by the graphics card.
        if not user.PrintWindow(handle, full_dc, 2):
            return ''
        return _reduced(gdi, window_dc, full_dc, 0, 0, width, height, limit)
    finally:
        gdi.DeleteDC(full_dc)
        gdi.DeleteObject(full)
        user.ReleaseDC(handle, window_dc)


def window_pictures(limit=(480, 300)):
    """[{itemName, itemValue, picture}] for the windows `windows()` lists, read at this moment."""
    return windows(pictures=limit)


def windows(pictures=None):
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user = _dll('user32', [
        ('EnumWindows', [callback, W.LPARAM], W.BOOL),
        ('IsWindowVisible', [W.HWND], W.BOOL),
        ('GetWindowLongPtrW', [W.HWND, C.c_int], C.c_ssize_t),
        ('GetWindowTextLengthW', [W.HWND], C.c_int),
        ('GetWindowTextW', [W.HWND, W.LPWSTR, C.c_int], C.c_int),
        ('GetClassNameW', [W.HWND, W.LPWSTR, C.c_int], C.c_int),
        ('GetWindowThreadProcessId', [W.HWND, C.POINTER(W.DWORD)], W.DWORD),
        ('FindWindowExW', [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR], W.HWND),
    ])
    dwm = _dll('dwmapi', [('DwmGetWindowAttribute', [W.HWND, W.DWORD, C.c_void_p, W.DWORD], C.c_int32)])
    gdi = None
    if pictures:
        for method, args, restype in (
                ('IsIconic', [W.HWND], W.BOOL), ('GetWindowRect', [W.HWND, C.POINTER(W.RECT)], W.BOOL),
                ('GetWindowDC', [W.HWND], W.HDC), ('ReleaseDC', [W.HWND, W.HDC], C.c_int),
                ('PrintWindow', [W.HWND, W.HDC, C.c_uint], W.BOOL)):
            fn = getattr(user, method)
            fn.argtypes, fn.restype = args, restype
        gdi = _gdi()
    internal = {'startmenuexperiencehost.exe', 'applicationframehost.exe', 'peopleexperiencehost.exe',
        'shellexperiencehost.exe', 'microsoft.notes.exe', 'systemsettings.exe', 'textinputhost.exe',
        'searchapp.exe', 'video.ui.exe', 'searchui.exe', 'lockapp.exe', 'cortana.exe', 'gamebar.exe',
        'tabtip.exe', 'time.exe'}
    result = []

    def pid_of(handle):
        pid = W.DWORD()
        user.GetWindowThreadProcessId(handle, C.byref(pid))
        return pid.value

    def describe(handle):
        pid = pid_of(handle)
        if not pid or pid == os.getpid():
            return
        try:
            executable = psutil.Process(pid).name()
        except psutil.Error:
            return
        if executable.casefold() in internal or executable.casefold().startswith('windowsinternal'):
            return
        length = user.GetWindowTextLengthW(handle)
        if not 0 < length <= 32767:
            return
        title, cls = C.create_unicode_buffer(length+1), C.create_unicode_buffer(256)
        if user.GetWindowTextW(handle, title, len(title)) and user.GetClassNameW(handle, cls, len(cls)):
            value = window_id(title.value, cls.value, executable)
            entry = item(f'[{executable}]: {title.value}', value)
            result.append(dict(entry, picture=_picture(user, gdi, handle, pictures)) if pictures else entry)

    @callback
    def visit(handle, _data):
        if not user.IsWindowVisible(handle) or user.GetWindowLongPtrW(handle, -20) & 0x80 or user.GetWindowLongPtrW(handle, -16) & 0x40000000:
            return True
        cloaked = W.DWORD()
        if dwm.DwmGetWindowAttribute(handle, 14, C.byref(cloaked), C.sizeof(cloaked)) >= 0 and cloaked.value:
            return True
        cls = C.create_unicode_buffer(256)
        user.GetClassNameW(handle, cls, len(cls))
        if cls.value in ('ApplicationFrameWindow', 'WinUIDesktopWin32WindowClass'):
            parent_pid, child = pid_of(handle), user.FindWindowExW(handle, None, None, None)
            while child:
                if pid_of(child) != parent_pid:
                    describe(child)
                    return True
                child = user.FindWindowExW(handle, child, None, None)
        describe(handle)
        return True

    if not user.EnumWindows(visit, 0):
        raise OSError('无法读取当前窗口列表。')
    return result


def devices(check=lambda: None):
    if os.name != 'nt':
        raise OSError('录制设备列表仅支持 Windows。')
    result = {}
    for key, query in (('mic', microphones), ('window', windows), ('monitor', monitors)):
        check()
        result[key] = query()
    check()
    return result
