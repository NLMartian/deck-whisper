import asyncio
import string
import struct

from Xlib import X, XK, display, error
from Xlib.ext import ge, xinput

from .gamescope import DISPLAY_ERRORS, GamescopeError, cardinal, display_name, gamescope_display, property_value


KEY_SHORTCUTS = {
    **{f"F{number}": f"F{number}" for number in range(1, 13)},
    **{key: key.lower() for key in string.ascii_uppercase + string.digits},
    "Insert": "Insert", "Delete": "Delete", "Home": "Home", "End": "End",
    "PageUp": "Prior", "PageDown": "Next", "Pause": "Pause",
    "Space": "space", "Enter": "Return", "Tab": "Tab", "Esc": "Escape",
    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
}

# python-xlib leaves XI2 raw events as bytes after the 10-byte XGE header.
# xXIRawEvent contains device ID, time, keycode, source ID, mask length and flags.
RAW_KEY = struct.Struct("=HIIHHI")
KEY_REPEAT = 1 << 16
RAW_KEY_EVENTS = (xinput.RawKeyPress, xinput.RawKeyRelease)
FOCUS_PROPERTIES = (
    "GAMESCOPE_FOCUSED_APP_GFX", "GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUS_DISPLAY",
)
X_ERRORS = (*DISPLAY_ERRORS, error.XError)


class KeyEdges:
    def __init__(self, keycode, held, on_press, on_release):
        self.keycode = keycode
        self.blocked = held
        self.pressed = set()
        self.on_press = on_press
        self.on_release = on_release

    def handle(self, event_type, data):
        if len(data) < RAW_KEY.size:
            return
        device, _, keycode, source, _, flags = RAW_KEY.unpack_from(data)
        if keycode != self.keycode or flags & KEY_REPEAT:
            return
        token = source or device
        if event_type == xinput.RawKeyPress:
            if not self.blocked and token not in self.pressed:
                first = not self.pressed
                self.pressed.add(token)
                if first:
                    self.on_press()
        elif self.blocked:
            self.blocked = False
        elif token in self.pressed:
            self.pressed.remove(token)
            if not self.pressed:
                self.on_release()


class RawKeyboard:
    def __init__(self, name, key, on_press, on_release, on_error):
        self.connection = display.Display(name)
        self.on_press = on_press
        self.on_release = on_release
        self.on_error = on_error
        self.key = key
        self.loop = asyncio.get_running_loop()
        self.fd = self.connection.fileno()
        try:
            extension = self.connection.query_extension(xinput.extname)
            if extension is None or not self.connection.has_extension(ge.extname):
                raise GamescopeError("当前游戏没有可用的 XInput2 键盘事件。")
            self.opcode = extension.major_opcode
            # XI 2.1 keeps delivering raw events even when the game grabs input.
            version = xinput.XIQueryVersion(
                display=self.connection.display, opcode=self.opcode, major_version=2, minor_version=1,
            )
            if (version.major_version, version.minor_version) < (2, 1):
                raise GamescopeError("当前游戏的 XInput2 版本不支持键盘快捷键。")
            self._map_key()
            catch = error.CatchError()
            xinput.XISelectEvents(
                display=self.connection.display, opcode=self.opcode, window=self.connection.screen().root,
                masks=[(xinput.AllMasterDevices, xinput.RawKeyPressMask | xinput.RawKeyReleaseMask)],
                onerror=catch,
            )
            self.connection.sync()
            if catch.get_error():
                raise GamescopeError("无法监听当前游戏的键盘快捷键。")
            self.loop.add_reader(self.fd, self._ready)
            self._ready()
        except Exception:
            self.close()
            raise

    def _map_key(self):
        keysym = XK.string_to_keysym(KEY_SHORTCUTS[self.key])
        keycode = self.connection.keysym_to_keycode(keysym)
        if not keycode:
            raise GamescopeError("当前游戏的键盘布局没有这个键。")
        keymap = self.connection.query_keymap()
        held = bool(keymap[keycode // 8] & (1 << (keycode % 8)))
        self.edges = KeyEdges(keycode, held, self.on_press, self.on_release)

    def _ready(self):
        if self.connection is None:
            return
        try:
            # Only the configured key is used. No keys are grabbed or forwarded by this listener.
            while self.connection.pending_events():
                event = self.connection.next_event()
                if (event.type == ge.GenericEventCode and event.extension == self.opcode
                        and event.evtype in RAW_KEY_EVENTS):
                    self.edges.handle(event.evtype, event.data)
                elif event.type == X.MappingNotify and event.request == X.MappingKeyboard:
                    was_pressed = bool(self.edges.pressed)
                    self.connection.refresh_keyboard_mapping(event)
                    self._map_key()
                    if was_pressed:
                        self.on_release()
        except (GamescopeError, *X_ERRORS):
            self.close()
            self.on_error()

    def close(self):
        if self.connection is None:
            return
        self.loop.remove_reader(self.fd)
        try:
            self.connection.close()
        except X_ERRORS:
            pass
        self.connection = None


class KeyboardShortcut:
    def __init__(self, on_press, on_release, on_disconnect, on_status):
        self.on_press = on_press
        self.on_release = on_release
        self.on_disconnect = on_disconnect
        self.on_status = on_status
        self.changed = asyncio.Event()
        self.key = None

    def configure(self, key):
        self.key = key
        self.changed.set()

    async def run(self):
        while True:
            self.changed.clear()
            key = self.key
            if key is None:
                self.on_status("disabled")
                await self.changed.wait()
                continue
            try:
                await self._watch_focus(key, gamescope_display())
            except (GamescopeError, *X_ERRORS):
                self.on_status("waiting_game")
                # The Gamescope session can be replaced on resume or mode changes.
                try:
                    await asyncio.wait_for(self.changed.wait(), 2)
                except asyncio.TimeoutError:
                    pass

    async def _watch_focus(self, key, server):
        loop = asyncio.get_running_loop()
        connection = display.Display(server)
        fd = connection.fileno()
        source = None
        focus = None
        disconnected = False

        def root_ready():
            nonlocal disconnected
            try:
                while connection.pending_events():
                    event = connection.next_event()
                    if event.type == X.PropertyNotify and event.atom in focus_atoms:
                        self.changed.set()
            except X_ERRORS:
                disconnected = True
                self.changed.set()

        def pressed():
            if key == self.key:
                self.on_press()

        def released():
            if key == self.key:
                self.on_release()

        try:
            focus_atoms = {connection.intern_atom(name) for name in FOCUS_PROPERTIES}
            connection.screen().root.change_attributes(event_mask=X.PropertyChangeMask)
            connection.sync()
            loop.add_reader(fd, root_ready)
            root_ready()
            while key == self.key and not disconnected:
                self.changed.clear()
                target = self._focused_game(connection)
                if source and (target != focus or source.connection is None):
                    source.close()
                    source = None
                    self.on_disconnect()
                focus = target
                if target is None:
                    self.on_status("waiting_game")
                elif source is None:
                    try:
                        source = RawKeyboard(target[0], key, pressed, released, self.changed.set)
                    except (GamescopeError, *X_ERRORS):
                        self.on_status("keyboard_unavailable")
                    else:
                        self.on_status("ready")
                try:
                    await asyncio.wait_for(self.changed.wait(), 1 if target and not source else None)
                except asyncio.TimeoutError:
                    pass
        finally:
            loop.remove_reader(fd)
            try:
                connection.close()
            except X_ERRORS:
                pass
            if source:
                source.close()
                self.on_disconnect()

    @staticmethod
    def _focused_game(connection):
        # Track the game's XWayland server even when a Steam overlay briefly takes keyboard focus.
        app = cardinal(connection, FOCUS_PROPERTIES[0]) or cardinal(connection, FOCUS_PROPERTIES[1])
        name = display_name(property_value(connection, FOCUS_PROPERTIES[2]))
        if name and app not in (0, 769):
            return name, app
        return None
