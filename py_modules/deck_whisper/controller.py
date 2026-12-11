import asyncio
import os
import struct
from pathlib import Path


BUTTONS = {
    "L4": 0x0200 << 32,
    "R4": 0x0400 << 32,
    "L5": 0x8000,
    "R5": 0x10000,
}
SHORTCUTS = {**BUTTONS, "L4+R4": BUTTONS["L4"] | BUTTONS["R4"],
             "L5+R5": BUTTONS["L5"] | BUTTONS["R5"]}


def deck_buttons(report):
    # Valve DeckState report. The 4-byte header is followed by the packet
    # number, then the low and high 32-bit button masks (SDL_hidapi_steamdeck).
    if len(report) == 64 and report[:3] == b"\x01\x00\x09":
        return struct.unpack_from("<Q", report, 8)[0]
    return None


def deck_devices():
    for node in Path("/sys/class/hidraw").glob("hidraw*"):
        try:
            device = (node / "device").resolve(strict=True)
            properties = (device / "uevent").read_text().splitlines()
            if "HID_ID=0003:000028DE:00001205" not in properties:
                continue
            if (device.parent / "bInterfaceNumber").read_text().strip() == "02":
                yield Path("/dev") / node.name
        except OSError:
            continue


class Controller:
    def __init__(self, on_press, on_release, on_disconnect, on_status):
        self.on_press = on_press
        self.on_release = on_release
        self.on_disconnect = on_disconnect
        self.on_status = on_status
        self.changed = asyncio.Event()
        self.mask = 0

    def configure(self, shortcut):
        self.mask = SHORTCUTS[shortcut] if shortcut else 0
        self.changed.set()

    async def run(self):
        while True:
            self.changed.clear()
            if not self.mask:
                self.on_status("disabled")
                await self.changed.wait()
                continue

            fd = None
            denied = False
            for path in deck_devices():
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                    break
                except PermissionError:
                    denied = True
                except OSError:
                    continue

            if fd is None:
                self.on_status("permission" if denied else "waiting")
                try:
                    await asyncio.wait_for(self.changed.wait(), 2)
                except asyncio.TimeoutError:
                    pass
                continue

            try:
                await self._read(fd, self.mask)
            finally:
                os.close(fd)

    async def _read(self, fd, mask):
        loop = asyncio.get_running_loop()
        armed = False
        pressed = False
        seen = False
        last_report = loop.time()

        def ready():
            nonlocal armed, pressed, seen, last_report
            if self.changed.is_set():
                return
            # Drain only a bounded batch so Decky RPCs and audio stay responsive.
            for _ in range(32):
                try:
                    report = os.read(fd, 64)
                except BlockingIOError:
                    return
                except OSError:
                    self.changed.set()
                    return
                if not report:
                    self.changed.set()
                    return
                buttons = deck_buttons(report)
                if buttons is None:
                    continue
                last_report = loop.time()
                if not seen:
                    seen = True
                    self.on_status("ready")
                down = (buttons & mask) == mask
                if not armed:
                    armed = not buttons & mask
                    continue
                if down and not pressed:
                    self.on_press()
                if pressed and not down:
                    self.on_release()
                pressed = down

        loop.add_reader(fd, ready)
        try:
            while not self.changed.is_set():
                try:
                    await asyncio.wait_for(self.changed.wait(), 2)
                except asyncio.TimeoutError:
                    if loop.time() - last_report > 3:
                        break
        finally:
            loop.remove_reader(fd)
            if pressed:
                self.on_disconnect()
            self.on_status("waiting" if self.mask else "disabled")
        if not self.changed.is_set():
            await asyncio.sleep(1)
