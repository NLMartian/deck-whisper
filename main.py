import asyncio
import json
from pathlib import Path

import decky

from deck_whisper.controller import Controller, SHORTCUTS
from deck_whisper.dota2 import APP_ID as DOTA2_APP_ID
from deck_whisper.gamescope import (
    DISPLAY_ERRORS, Clipboard, GamescopeError, Keyboard, game_focus, gamescope_display, xtest_paste,
)
from deck_whisper.keyboard_shortcut import KEY_SHORTCUTS, KeyboardShortcut
from deck_whisper.speech import SpeechError, recognize


class Plugin:
    async def _main(self):
        self.settings_path = Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "settings.json"
        self.settings = self._load_settings()
        self.plugin_dir = Path(__file__).resolve().parent
        self.revision = 0
        self.controller_status = "waiting" if self.settings["enabled"] else "disabled"
        self.phase = "idle"
        self.test = False
        self.message = ""
        self.transcript = ""
        self.job = None
        self.stop_recording = None
        self.keyboard = None
        self.clipboard = None
        self.pending_toast = ""
        self.updated = asyncio.Event()
        self.controller = Controller(
            self._press, self._release, lambda: self._disconnect(False),
            lambda status: self._shortcut_status(False, status),
        )
        self.keyboard_shortcut = KeyboardShortcut(
            self._press, self._release, lambda: self._disconnect(True),
            lambda status: self._shortcut_status(True, status),
        )
        self._configure_shortcut()
        self.controller_task = asyncio.create_task(self.controller.run())
        self.keyboard_task = asyncio.create_task(self.keyboard_shortcut.run())
        self.events_task = asyncio.create_task(self._send_updates())

    async def _unload(self):
        tasks = (self.controller_task, self.keyboard_task, self.events_task, self.job)
        active = [task for task in tasks if task is not None]
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)
        if self.keyboard is not None:
            self.keyboard.close()
        if self.clipboard is not None:
            self.clipboard.close()

    def _load_settings(self):
        try:
            stored = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        enabled = stored.get("enabled")
        shortcut = stored.get("shortcut")
        dota_terms = stored.get("dota_terms")
        mode = stored.get("recording_mode")
        return {
            "enabled": enabled if isinstance(enabled, bool) else True,
            "shortcut": shortcut if self._valid_shortcut(shortcut) else "L4",
            "dota_terms": dota_terms if isinstance(dota_terms, bool) else True,
            "recording_mode": mode if mode in ("hold", "toggle") else "hold",
        }

    @staticmethod
    def _valid_shortcut(shortcut):
        return isinstance(shortcut, str) and (shortcut in SHORTCUTS or shortcut in KEY_SHORTCUTS)

    def _configure_shortcut(self):
        shortcut = self.settings["shortcut"] if self.settings["enabled"] else None
        self.controller.configure(shortcut if shortcut in SHORTCUTS else None)
        self.keyboard_shortcut.configure(shortcut if shortcut in KEY_SHORTCUTS else None)
        if not shortcut:
            self.controller_status = "disabled"
        else:
            self.controller_status = "waiting_game" if shortcut in KEY_SHORTCUTS else "waiting"

    def _snapshot(self):
        return {
            **self.settings, "revision": self.revision, "controller": self.controller_status,
            "phase": self.phase, "test": self.test, "message": self.message, "transcript": self.transcript,
        }

    def _update(self, toast=""):
        self.revision += 1
        if toast:
            self.pending_toast = toast
        self.updated.set()

    async def _send_updates(self):
        while True:
            await self.updated.wait()
            self.updated.clear()
            toast, self.pending_toast = self.pending_toast, ""
            try:
                await decky.emit("dictation_status", self._snapshot())
                if toast:
                    await decky.emit("dictation_toast", toast)
            except Exception:
                decky.logger.warning("Could not send update to the Decky frontend")

    async def get_status(self):
        return self._snapshot()

    async def get_keyboard_keys(self):
        return list(KEY_SHORTCUTS)

    async def set_settings(self, enabled, shortcut, dota_terms=None, recording_mode=None):
        if dota_terms is None:
            dota_terms = self.settings["dota_terms"]
        if recording_mode is None:
            recording_mode = self.settings["recording_mode"]
        if (not isinstance(enabled, bool) or not self._valid_shortcut(shortcut)
                or not isinstance(dota_terms, bool) or recording_mode not in ("hold", "toggle")):
            raise ValueError("Invalid dictation settings")
        settings = {
            "enabled": enabled, "shortcut": shortcut, "dota_terms": dota_terms, "recording_mode": recording_mode,
        }
        if self.settings != settings:
            temp = self.settings_path.with_suffix(".tmp")
            temp.write_text(json.dumps(settings), encoding="utf-8")
            temp.replace(self.settings_path)
            shortcut_changed = enabled != self.settings["enabled"] or shortcut != self.settings["shortcut"]
            mode_changed = recording_mode != self.settings["recording_mode"]
            self.settings = settings
            if shortcut_changed:
                self._configure_shortcut()
            if shortcut_changed or mode_changed:
                self._cancel_game_dictation()
            self._update()
        return self._snapshot()

    async def toggle_test(self):
        if self.phase == "idle":
            self._begin(test=True)
        elif self.test and self.phase == "recording":
            self.stop_recording.set()
        return self._snapshot()

    async def copy_transcript(self):
        if self.transcript and self.phase == "idle":
            try:
                self._copy(gamescope_display())
                self.message = "已复制到剪贴板。"
            except (GamescopeError, *DISPLAY_ERRORS):
                self.message = "无法访问游戏模式剪贴板。"
            self._update()
        return self._snapshot()

    def _shortcut_status(self, keyboard, status):
        if not self.settings["enabled"] and status != "disabled":
            return
        if keyboard == (self.settings["shortcut"] in KEY_SHORTCUTS) and status != self.controller_status:
            self.controller_status = status
            self._update()

    def _press(self):
        if not self.settings["enabled"]:
            return
        if self.phase == "idle":
            self._begin(test=False)
        elif self.phase == "recording" and not self.test and self.settings["recording_mode"] == "toggle":
            self.stop_recording.set()

    def _release(self):
        if not self.test and self.stop_recording is not None and self.settings["recording_mode"] == "hold":
            self.stop_recording.set()

    def _disconnect(self, keyboard):
        if self.phase == "recording" and keyboard == (self.settings["shortcut"] in KEY_SHORTCUTS):
            # A stop already requested by the user can still deliver a transcript.
            if not self.stop_recording.is_set():
                self._cancel_game_dictation()

    def _cancel_game_dictation(self):
        if self.job is not None and not self.job.done() and not self.test:
            self.job.cancel()

    def _begin(self, test):
        if self.phase != "idle":
            return
        self.phase = "recording"
        self.test = test
        self.stop_recording = asyncio.Event()
        if test:
            self.message = "正在录音并识别，最多 20 秒。"
        elif self.settings["recording_mode"] == "toggle":
            self.message = "正在录音并识别 · 再按一次快捷键完成输入"
        else:
            self.message = "正在录音并识别 · 松开快捷键完成输入"
        self.job = asyncio.create_task(self._dictate(self.stop_recording, test))
        self.job.add_done_callback(self._finish)
        self._update()

    def _finish(self, task):
        if task is self.job:
            self.job = None
            self.phase = "idle"
            self.test = False
            self.stop_recording = None
            if task.cancelled():
                self.message = "已取消录音或识别。"
            self._update()

    def _copy(self, display_name):
        clipboard = Clipboard(display_name, self.transcript)
        if self.clipboard is not None:
            self.clipboard.close()
        self.clipboard = clipboard

    def _finalize_recognition(self):
        self.phase = "recognizing"
        self.message = "正在整理识别结果…"
        self._update()

    async def _dictate(self, stop, test):
        try:
            if not test:
                target = game_focus()
                if self.keyboard is None:
                    try:
                        self.keyboard = Keyboard()
                    except OSError:
                        pass  # XTEST can send the shortcut on the same display.
                self._update(self.message)

            dota_terms = self.settings["dota_terms"] and (test or target.app == DOTA2_APP_ID)
            result = await recognize(self.plugin_dir, stop, self._finalize_recognition, dota_terms)
            if result is None:
                self.message = "没听清语音，请录一段完整的话再试。"
            elif not result:
                self.message = "没有识别出文字。"
            else:
                self.transcript = result
                if test:
                    self.message = "试录识别完成。"
                else:
                    if game_focus(target.server) != target:
                        raise GamescopeError("游戏焦点已变化，请从插件面板复制结果。")
                    self._copy(target.keyboard)
                    if game_focus(target.server) != target:
                        raise GamescopeError("游戏焦点已变化，识别结果已复制到剪贴板。")
                    if self.keyboard is not None and self.keyboard.fd is not None:
                        try:
                            self.keyboard.paste()
                        except OSError:
                            self.keyboard.close()
                            self.keyboard = None
                            xtest_paste(target)
                    else:
                        xtest_paste(target)
                    self.message = "已识别简体中文并发送 Ctrl+V。"
        except (GamescopeError, SpeechError) as exc:
            self.message = str(exc)
        except DISPLAY_ERRORS:
            self.message = "游戏输入会话不可用，请在插件面板查看识别结果。"
        except Exception:
            decky.logger.exception("Unexpected dictation failure")
            self.message = "语音输入发生错误，请重试。"
        if not test:
            self._update(self.message)
