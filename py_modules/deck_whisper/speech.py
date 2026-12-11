import asyncio
import os
import re
import sys
from array import array
from functools import lru_cache
from pathlib import Path

from .dota2 import correct_terms


RATE = 16000
MAX_SECONDS = 20
MAX_BYTES = RATE * 2 * MAX_SECONDS
MODEL_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt", "silero_vad.onnx")


class SpeechError(Exception):
    pass


async def stop_process(process):
    if process.returncode is not None:
        return
    # communicate() drains the stdout pipe even if the recorder stops mid-buffer.
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(process.communicate(), 1)
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.communicate()


def system_environment():
    env = dict(os.environ)
    # Decky's PyInstaller runtime can prepend private libraries to this path.
    original_library_path = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original_library_path is None:
        env.pop("LD_LIBRARY_PATH", None)
    else:
        env["LD_LIBRARY_PATH"] = original_library_path
    return env


async def capture(stop, send_audio):
    env = system_environment()
    env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/pw-record", "--rate", str(RATE), "--channels", "1",
            "--channel-map", "mono", "--format", "s16", "--media-role", "Communication", "-",
            env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise SpeechError("无法启动 PipeWire 录音，请检查 SteamOS 的麦克风。") from exc

    pcm = bytearray()
    stopped = asyncio.create_task(stop.wait())
    deadline = asyncio.get_running_loop().time() + MAX_SECONDS
    try:
        while len(pcm) < MAX_BYTES:
            data = asyncio.create_task(process.stdout.read(min(8192, MAX_BYTES - len(pcm))))
            try:
                await asyncio.wait(
                    (data, stopped), timeout=max(0, deadline - asyncio.get_running_loop().time()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if data.done():
                    chunk = data.result()
                    if not chunk and not stop.is_set():
                        raise SpeechError("录音提前结束，请检查默认麦克风是否可用。")
                    pcm.extend(chunk)
                    send_audio(chunk)
                if stop.is_set() or asyncio.get_running_loop().time() >= deadline:
                    break
            finally:
                if not data.done():
                    data.cancel()
                    await asyncio.gather(data, return_exceptions=True)
    finally:
        stopped.cancel()
        await stop_process(process)

    return bytes(pcm[:len(pcm) // 2 * 2])


def has_audio(pcm):
    if len(pcm) < RATE * 2 // 3:
        return False
    samples = array("h", pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    return max(map(abs, samples), default=0) >= 128


@lru_cache(maxsize=1)
def simplifier():
    from opencc import OpenCC

    return OpenCC("t2s")


async def recognize(plugin_dir: Path, stop, on_finalize, dota_terms):
    engine = plugin_dir / "bin" / "paraformer"
    models = [plugin_dir / "models" / filename for filename in MODEL_FILES]
    if not all(path.is_file() for path in models):
        raise SpeechError("找不到普通话模型，请重新安装完整的插件 ZIP。")

    try:
        process = await asyncio.create_subprocess_exec(
            str(engine), *map(str, models), env=system_environment(),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise SpeechError("无法启动离线识别引擎，请检查是否安装了 Steam Deck 版本。") from exc

    def send_audio(chunk):
        if process.returncode is not None:
            raise SpeechError(f"离线识别引擎提前退出（退出码 {process.returncode}）。")
        process.stdin.write(chunk)

    try:
        # Limit buffered audio to the recording cap. The microphone stays responsive
        # while the recognizer loads or briefly falls behind.
        pcm = await capture(stop, send_audio)
        if not has_audio(pcm) and process.returncode in (None, 0):
            return None
        on_finalize()
        # Flush the audio already written and close stdin to trigger the final decode.
        output, _ = await asyncio.wait_for(process.communicate(b""), 45)
    except asyncio.TimeoutError as exc:
        raise SpeechError("识别超时，请试着缩短录音。") from exc
    finally:
        await stop_process(process)
        process.stdin.close()
        try:
            await process.stdin.wait_closed()
        except (BrokenPipeError, ConnectionResetError):
            # Cancelled or silent recordings can stop the worker with audio still queued.
            pass

    if process.returncode:
        raise SpeechError(f"离线识别失败（退出码 {process.returncode}）。")

    text = " ".join(output.decode("utf-8", errors="replace").split())
    text = re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", text)
    text = simplifier().convert(text)
    return correct_terms(text) if dota_terms else text
