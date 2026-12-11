import asyncio
import importlib.util
import json
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


HAS_XLIB = importlib.util.find_spec("Xlib") is not None

if HAS_XLIB:
    from Xlib.ext import ge, xinput

    from py_modules.deck_whisper.keyboard_shortcut import KEY_REPEAT, KEY_SHORTCUTS, RAW_KEY, KeyEdges


@unittest.skipUnless(HAS_XLIB, "requires the plugin's packaged python-xlib dependency")
class KeyboardEventsTest(unittest.TestCase):
    def setUp(self):
        self.press = Mock()
        self.release = Mock()
        self.events = KeyEdges(74, False, self.press, self.release)

    def emit(self, event_type, keycode=74, source=12, flags=0):
        header = struct.pack("=BBHIH", ge.GenericEventCode, 131, 1, 0, event_type)
        raw = RAW_KEY.pack(3, 123, keycode, source, 0, flags) + bytes(4)
        event = ge.GenericEvent(binarydata=header + raw)
        self.events.handle(event.evtype, event.data)

    def test_ignores_other_keys_and_does_not_count_auto_repeat_as_short_presses(self):
        self.emit(xinput.RawKeyPress, keycode=75)
        self.emit(xinput.RawKeyPress)
        self.emit(xinput.RawKeyPress, flags=KEY_REPEAT)
        self.emit(xinput.RawKeyRelease, flags=KEY_REPEAT)
        self.press.assert_called_once()
        self.release.assert_not_called()
        self.emit(xinput.RawKeyRelease)
        self.release.assert_called_once()
        self.emit(xinput.RawKeyPress)
        self.assertEqual(self.press.call_count, 2)

    def test_originally_held_key_must_be_released_before_it_can_trigger(self):
        self.events = KeyEdges(74, True, self.press, self.release)
        self.emit(xinput.RawKeyPress)
        self.emit(xinput.RawKeyRelease)
        self.press.assert_not_called()
        self.release.assert_not_called()
        self.emit(xinput.RawKeyPress)
        self.emit(xinput.RawKeyRelease)
        self.press.assert_called_once()
        self.release.assert_called_once()

    def test_two_keyboards_holding_the_same_key_produce_one_press_and_release(self):
        self.emit(xinput.RawKeyPress, source=12)
        self.emit(xinput.RawKeyPress, source=13)
        self.emit(xinput.RawKeyRelease, source=12)
        self.press.assert_called_once()
        self.release.assert_not_called()
        self.emit(xinput.RawKeyRelease, source=13)
        self.release.assert_called_once()


@unittest.skipUnless(HAS_XLIB, "requires the plugin's packaged python-xlib dependency")
class RecordingModesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        packages = patch.dict(sys.modules, {"decky": types.SimpleNamespace()})
        paths = patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "py_modules"), *sys.path])
        with packages, paths:
            from main import Plugin
        self.plugin = Plugin()
        self.plugin.settings = {"enabled": True, "shortcut": "F8", "dota_terms": True, "recording_mode": "hold"}
        self.plugin.phase = "idle"
        self.plugin.test = False
        self.plugin.job = None
        self.plugin.stop_recording = None
        self.plugin._update = Mock()
        self.plugin._dictate = self._dictate

    async def _dictate(self, stop, test):
        await stop.wait()

    async def test_hold_stops_on_key_release(self):
        self.plugin._press()
        self.assertFalse(self.plugin.stop_recording.is_set())
        self.plugin._release()
        self.assertTrue(self.plugin.stop_recording.is_set())
        await self.plugin.job

    async def test_toggle_records_across_release_and_stops_on_next_press(self):
        self.plugin.settings["recording_mode"] = "toggle"
        self.plugin._press()
        self.plugin._release()
        self.assertFalse(self.plugin.stop_recording.is_set())
        self.plugin._press()
        self.plugin._release()
        self.assertTrue(self.plugin.stop_recording.is_set())
        await self.plugin.job

    async def test_mode_and_keyboard_key_can_be_saved_over_previous_back_button_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            self.plugin.settings_path = Path(directory) / "settings.json"
            self.plugin.settings_path.write_text('{"enabled": true, "shortcut": "R5", "dota_terms": true}')
            self.plugin.settings = self.plugin._load_settings()
            self.assertEqual(self.plugin.settings["recording_mode"], "hold")
            self.assertEqual(self.plugin.settings["shortcut"], "R5")
            self.plugin._configure_shortcut = Mock()
            self.plugin._snapshot = lambda: self.plugin.settings
            await self.plugin.set_settings(True, "F8", True, "toggle")
            saved = json.loads(self.plugin.settings_path.read_text())
            self.assertIn(saved["shortcut"], KEY_SHORTCUTS)
            self.assertEqual(saved["recording_mode"], "toggle")
            self.plugin._configure_shortcut.assert_called_once()
