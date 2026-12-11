"""Build a self-contained Decky ZIP with the pinned offline models and dependencies."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / ".build"
SHERPA_RELEASE = "v1.12.39"
SHERPA_CACHE = BUILD / "sherpa"
SHERPA_SDK = f"sherpa-onnx-{SHERPA_RELEASE}-linux-x64-shared-no-tts-lib"
SHERPA_GIT = f"https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/{SHERPA_RELEASE}"
PARAFORMER = "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-paraformer-bilingual-zh-en/resolve/8e40c43232a1c5c66c82111efc5820d3accca11b"
SILERO = "https://raw.githubusercontent.com/snakers4/silero-vad/v5.1.2"
ONNX_RUNTIME = "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.24.4"
MODELS = {
    "encoder.int8.onnx": (
        f"{PARAFORMER}/encoder.int8.onnx",
        "81a70226a8934e6ed92aa1d4fc486b428b5398e2f2619ed4897b7294cab90e9a",
    ),
    "decoder.int8.onnx": (
        f"{PARAFORMER}/decoder.int8.onnx",
        "f3cca9f77bb9d93c8fcbfb63ae617b6b1ee96818df3aa3b151c40658fe38594f",
    ),
    "tokens.txt": (
        f"{PARAFORMER}/tokens.txt",
        "59aba8873a2ed1e122c25fee421e25f283b63290efbde85c1f01a853d83cb6e6",
    ),
    "silero_vad.onnx": (
        f"{SILERO}/src/silero_vad/data/silero_vad.onnx",
        "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f",
    ),
}
WHEELS = {
    "opencc_python_reimplemented-0.1.7-py2.py3-none-any.whl": (
        "30/6b/055b7806f320cc8f2cdf23c5f70221c0dc1683fca9ffaf76dfc2ad4b91b6",
        "41b3b92943c7bed291f448e9c7fad4b577c8c2eae30fcfe5a74edf8818493aa6",
    ),
    "python_xlib-0.33-py2.py3-none-any.whl": (
        "fc/b8/ff33610932e0ee81ae7f1269c890f697d56ff74b9f5b2ee5d9b7fa2c5355",
        "c3534038d42e0df2f1392a1b30a15a4ff5fdc2b86cfa94f072bf11b10a164398",
    ),
    "six-1.17.0-py2.py3-none-any.whl": (
        "b7/ce/149a00dd41f10bc29e5921b496af8b574d8413afcd5e30dfa0ed46c2cc5e",
        "4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274",
    ),
}


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(path, url, sha=None):
    if path.is_file() and (sha is None or checksum(path) == sha):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".part")
    try:
        print(f"Downloading {path.name}", flush=True)
        subprocess.run([
            "curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
            "--connect-timeout", "15", "--max-time", "600", "-o", str(pending), url,
        ], check=True)
        if sha is not None and checksum(pending) != sha:
            raise SystemExit(f"Unexpected checksum for {path.name}")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return path


def unpack_dependencies(destination):
    for name, (folder, sha) in WHEELS.items():
        wheel = fetch(BUILD / "wheels" / name, f"https://files.pythonhosted.org/packages/{folder}/{name}", sha)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(destination)


def add_engine(stage):
    if platform.system() == "Linux" and platform.machine() == "x86_64":
        compiler = [os.environ.get("CC", "cc")]
    else:
        zig = os.environ.get("ZIG") or shutil.which("zig")
        if not zig:
            raise SystemExit("Install Zig 0.14.1 or set ZIG to cross-compile the Steam Deck runner.")
        compiler = [zig, "cc", "-target", "x86_64-linux-gnu.2.34"]

    filename = f"{SHERPA_SDK}.tar.bz2"
    sdk = fetch(
        SHERPA_CACHE / filename,
        f"https://github.com/k2-fsa/sherpa-onnx/releases/download/{SHERPA_RELEASE}/{filename}",
        "c6b9a2ad9320f16566ab46ab2f811c57abe10e71adc3f538d9ade2291cd67a83",
    )
    header = fetch(
        SHERPA_CACHE / "c-api.h", f"{SHERPA_GIT}/sherpa-onnx/c-api/c-api.h",
        "437b1279047877167d8fadc74a60d47f3df514d703fdac1c1b6851da9bc2fdb4",
    )
    lib = stage / "lib"
    lib.mkdir()
    with tarfile.open(sdk) as archive:
        for name in ("libsherpa-onnx-c-api.so", "libonnxruntime.so"):
            with archive.extractfile(f"{SHERPA_SDK}/lib/{name}") as source, (lib / name).open("wb") as dest:
                shutil.copyfileobj(source, dest)

    engine = stage / "bin" / "paraformer"
    engine.parent.mkdir()
    subprocess.run([
        *compiler, "-std=c11", "-Wall", "-Wextra", "-O2", "-I", str(header.parent),
        str(ROOT / "scripts/paraformer.c"), "-L", str(lib), "-lsherpa-onnx-c-api",
        "-Wl,-rpath,$ORIGIN/../lib", "-Wl,--allow-shlib-undefined", "-o", str(engine),
    ], check=True)
    os.chmod(engine, 0o755)
    with engine.open("rb") as binary:
        elf = binary.read(20)
    if len(elf) != 20 or elf[:6] != b"\x7fELF\x02\x01" or elf[18:20] != b"\x3e\x00":
        raise SystemExit("The packaged Paraformer runner must be a Linux x86-64 ELF executable.")


def package():
    version = json.loads((ROOT / "package.json").read_text())["version"]
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as temporary:
        stage = Path(temporary) / "deck-whisper"
        stage.mkdir()
        for name in ("main.py", "package.json", "plugin.json", "README.md", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / name, stage)
        shutil.copytree(ROOT / "py_modules", stage / "py_modules", ignore=shutil.ignore_patterns("__pycache__"))
        unpack_dependencies(stage / "py_modules")
        (stage / "dist").mkdir()
        shutil.copy2(ROOT / "dist/index.js", stage / "dist/index.js")
        add_engine(stage)
        (stage / "licenses").mkdir()
        for name, module in {"decky-api": "@decky/api", "react-icons": "react-icons"}.items():
            shutil.copy2(ROOT / "node_modules" / module / "LICENSE", stage / "licenses" / f"{name}.txt")
        for name, url in {
            "sherpa-onnx.txt": f"{SHERPA_GIT}/LICENSE",
            "onnxruntime.txt": f"{ONNX_RUNTIME}/LICENSE",
            "onnxruntime-notices.txt": f"{ONNX_RUNTIME}/ThirdPartyNotices.txt",
            "silero-vad.txt": f"{SILERO}/LICENSE",
        }.items():
            shutil.copy2(fetch(BUILD / "licenses" / name, url), stage / "licenses" / name)
        (stage / "models").mkdir()
        for name, (url, sha) in MODELS.items():
            shutil.copy2(fetch(SHERPA_CACHE / "models" / name, url, sha), stage / "models" / name)

        filename = f"deck-whisper-{version}"
        archive = shutil.make_archive(str(Path(temporary) / filename), "zip", temporary, stage.name)
        destination = release / f"{filename}.zip"
        Path(archive).replace(destination)
        print(destination)


if __name__ == "__main__":
    package()
