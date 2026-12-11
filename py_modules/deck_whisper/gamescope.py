import asyncio
import fcntl
import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from Xlib import X, XK, Xatom, display, error
from Xlib.protocol import event


class GamescopeError(Exception):
    pass


DISPLAY_ERRORS = (OSError, error.DisplayError, error.ConnectionClosedError, error.XauthError)


@dataclass(frozen=True)
class GameFocus:
    server: str
    keyboard: str
    app: int
    window: int
    input_window: int


def property_value(connection, name):
    atom = connection.intern_atom(name, only_if_exists=True)
    if atom:
        value = connection.screen().root.get_full_property(atom, X.AnyPropertyType)
        if value is not None:
            return value.value
    return None


def cardinal(connection, name):
    value = property_value(connection, name)
    return value[0] if value is not None and len(value) else 0


def display_name(value):
    if not value:
        return None
    # Gamescope writes short local display names into 32-bit CARDINAL properties.
    # On x86-64 the display number is packed into the first word.
    raw = value if isinstance(value, bytes) else value[0].to_bytes(4, "little")
    name = raw.split(b"\0", 1)[0].decode("ascii", errors="replace")
    if re.fullmatch(r":\d+(?:\.\d+)?", name):
        return name
    return None


def gamescope_display():
    for socket in sorted(Path("/tmp/.X11-unix").glob("X[0-9]*")):
        name = ":" + socket.name[1:]
        if not re.fullmatch(r":\d+", name):
            continue
        try:
            connection = display.Display(name)
        except DISPLAY_ERRORS:
            continue
        try:
            if property_value(connection, "GAMESCOPE_FOCUSED_WINDOW") is not None:
                return name
        except DISPLAY_ERRORS:
            continue
        finally:
            connection.close()
    raise GamescopeError("找不到游戏模式的 Gamescope 会话。")


def game_focus(server=None):
    server = server or gamescope_display()
    connection = display.Display(server)
    try:
        app = cardinal(connection, "GAMESCOPE_FOCUSED_APP")
        graphics_app = cardinal(connection, "GAMESCOPE_FOCUSED_APP_GFX")
        window = cardinal(connection, "GAMESCOPE_FOCUSED_WINDOW")
        graphics = display_name(property_value(connection, "GAMESCOPE_FOCUS_DISPLAY"))
        keyboard = display_name(property_value(connection, "GAMESCOPE_KEYBOARD_FOCUS_DISPLAY"))
        if not app or app == 769 or (graphics_app and app != graphics_app) or not window:
            raise GamescopeError("请关闭 Steam 菜单，先聚焦游戏内的输入框。")
        if not graphics or keyboard != graphics:
            raise GamescopeError("当前键盘焦点不在可输入的游戏窗口。")
    finally:
        connection.close()

    connection = display.Display(keyboard)
    try:
        focus = connection.get_input_focus().focus
        focus_id = getattr(focus, "id", 0)
        if not focus_id or focus_id == connection.screen().root.id:
            raise GamescopeError("当前游戏没有可用的 XWayland 键盘焦点。")
        return GameFocus(server, keyboard, app, window, focus_id)
    finally:
        connection.close()


def xtest_paste(focus):
    connection = display.Display(focus.keyboard)
    try:
        if not connection.has_extension("XTEST"):
            raise GamescopeError("虚拟键盘不可用，请从插件面板复制结果。")
        ctrl = connection.keysym_to_keycode(XK.string_to_keysym("Control_L"))
        v_key = connection.keysym_to_keycode(XK.string_to_keysym("v"))
        if not ctrl or not v_key:
            raise GamescopeError("当前键盘布局无法发送 Ctrl+V，请手动粘贴。")
        if getattr(connection.get_input_focus().focus, "id", 0) != focus.input_window:
            raise GamescopeError("游戏焦点已变化，请从插件面板复制结果。")
        for key, action in ((ctrl, X.KeyPress), (v_key, X.KeyPress),
                            (v_key, X.KeyRelease), (ctrl, X.KeyRelease)):
            connection.xtest_fake_input(action, key)
        connection.sync()
    finally:
        connection.close()


class Clipboard:
    def __init__(self, name, text):
        self.loop = asyncio.get_running_loop()
        self.connection = display.Display(name)
        self.window = None
        self.fd = self.connection.fileno()
        try:
            root = self.connection.screen().root
            self.window = root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
            self.selection = self.connection.intern_atom("CLIPBOARD")
            self.targets = self.connection.intern_atom("TARGETS")
            utf8 = self.connection.intern_atom("UTF8_STRING")
            text_atom = self.connection.intern_atom("TEXT")
            encoded = text.encode("utf-8")
            self.formats = {utf8: (utf8, encoded), text_atom: (utf8, encoded)}
            for mime in ("text/plain;charset=utf-8", "text/plain"):
                atom = self.connection.intern_atom(mime)
                self.formats[atom] = (atom, encoded)
            if text.isascii():
                self.formats[Xatom.STRING] = (Xatom.STRING, encoded)
            self.window.set_selection_owner(self.selection, X.CurrentTime)
            owner = self.connection.get_selection_owner(self.selection)
            if getattr(owner, "id", 0) != self.window.id:
                raise GamescopeError("无法写入 Gamescope 剪贴板。")
            self.loop.add_reader(self.fd, self.serve)
            self.serve()
        except Exception:
            self.close()
            raise

    def serve(self):
        try:
            while self.connection.pending_events():
                request = self.connection.next_event()
                if request.type == X.SelectionClear:
                    self.close()
                    return
                if request.type == X.SelectionRequest:
                    self.respond(request)
            self.connection.flush()
        except DISPLAY_ERRORS:
            self.close()

    def respond(self, request):
        destination = request.property or request.target
        if request.target == self.targets:
            request.requestor.change_property(
                destination, Xatom.ATOM, 32, [self.targets, *self.formats],
            )
        elif request.target in self.formats:
            atom, data = self.formats[request.target]
            request.requestor.change_property(destination, atom, 8, data)
        else:
            destination = X.NONE
        request.requestor.send_event(event.SelectionNotify(
            time=request.time, requestor=request.requestor, selection=request.selection,
            target=request.target, property=destination,
        ))

    def close(self):
        if self.connection is None:
            return
        self.loop.remove_reader(self.fd)
        try:
            self.connection.close()  # Closing destroys its window and releases the selection.
        except DISPLAY_ERRORS:
            pass
        finally:
            self.connection = None


# Linux uinput ioctls and input_event layout on Steam Deck (x86-64).
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
EV_KEY = 1
KEY_LEFTCTRL = 29
KEY_V = 47
INPUT_EVENT = struct.Struct("@llHHi")


class Keyboard:
    def __init__(self):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            # Expose a normal keyboard range so libinput classifies the device as a keyboard.
            for code in range(1, 59):
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
            setup = struct.pack("@HHHH80sI", 0x03, 0, 0, 1, b"Deck Whisper Keyboard", 0)
            fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            self.close()
            raise

    def paste(self):
        sync = INPUT_EVENT.pack(0, 0, 0, 0, 0)
        events = b"".join(INPUT_EVENT.pack(0, 0, EV_KEY, key, down) + sync for key, down in (
            (KEY_LEFTCTRL, 1), (KEY_V, 1), (KEY_V, 0), (KEY_LEFTCTRL, 0),
        ))
        if os.write(self.fd, events) != len(events):
            self.close()
            raise GamescopeError("发送粘贴快捷键失败，请手动粘贴识别结果。")

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
