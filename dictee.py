#!/usr/bin/env python3
"""Tiny dictation tool: press once to record, press again to transcribe and copy.

The first `dictee toggle` stays alive for the whole dictation and holds a lock.
The second one finds the lock taken, signals the first, and exits.
"""

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MACOS = sys.platform == "darwin"
MAX_SECONDS = 600  # 19 MB of 16 kHz mono WAV; OpenRouter refuses uploads over 25 MB
HTTP_TIMEOUT = 120
QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


class DicteeError(Exception):
    """An error worth showing to the user."""


def runtime_dir() -> Path:
    # XDG_RUNTIME_DIR is a private tmpfs on Linux, so audio never reaches the disk.
    path = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / "dictee"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def load_config() -> dict:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = base / "dictee" / "config.toml"
    try:
        config = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise DicteeError(f"Cannot read {path}: {e}") from e
    for key in ("url", "model"):
        if not config.get(key):
            raise DicteeError(f"Missing '{key}' in {path}")
    return config


def notify(message: str) -> None:
    print(f"dictee: {message}", file=sys.stderr)
    if MACOS:
        script = "on run argv\ndisplay notification (item 1 of argv) with title \"Dictée\"\nend run"
        command = ["osascript", "-e", script, message]
    else:
        command = ["notify-send", "--app-name=Dictée", "Dictée", message]
    try:
        subprocess.run(command, **QUIET, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass  # already on stderr


def play(sound: str | None) -> None:
    if sound:
        try:
            subprocess.Popen(["afplay" if MACOS else "pw-play", sound], **QUIET)
        except OSError:
            pass  # a missing sound must not break a dictation


def record(path: Path, stop: threading.Event, start_sound: str | None) -> None:
    if MACOS:
        command = ["sox", "-q", "-d", "-r", "16000", "-c", "1", "-b", "16", str(path)]
    else:
        command = ["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", str(path)]
    try:
        recorder = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
    except OSError as e:
        raise DicteeError(f"Cannot start {command[0]}: {e}") from e
    try:
        play(start_sound)
        deadline = time.monotonic() + MAX_SECONDS
        while not stop.wait(0.05) and time.monotonic() < deadline:
            if recorder.poll() is not None:
                detail = recorder.stderr.read().decode(errors="replace").strip()
                raise DicteeError(f"Recording failed: {detail or recorder.returncode}")
        time.sleep(0.2)  # let the last buffer through, or the final syllable is cut
    finally:
        # Both recorders finish the WAV header on SIGTERM.
        recorder.terminate()
        try:
            recorder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            recorder.kill()
            recorder.wait()
        recorder.stderr.close()


def multipart(fields: list[tuple[str, str]], audio: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
        "Content-Type: audio/wav\r\n\r\n".encode()
        + audio
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def transcribe(config: dict, audio: bytes) -> str:
    fields = [("model", config["model"])]
    if config.get("language"):
        fields.append(("language", config["language"]))
    fields += [("keyterms[]", term) for term in config.get("keyterms", [])]
    body, content_type = multipart(fields, audio)

    headers = {"Content-Type": content_type, "User-Agent": "dictee"}
    if config.get("api_key_file"):
        try:
            key = Path(config["api_key_file"]).read_text().strip()
        except OSError as e:
            raise DicteeError(f"Cannot read the API key: {e}") from e
        headers["Authorization"] = f"Bearer {key}"

    url = config["url"].rstrip("/") + "/v1/audio/transcriptions"
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return json.load(response)["text"].strip()
    except urllib.error.HTTPError as e:
        detail = e.read(300).decode(errors="replace").strip()
        raise DicteeError(f"HTTP {e.code} from {url}: {detail}") from e
    except (OSError, ValueError, KeyError) as e:
        raise DicteeError(f"Request to {url} failed: {e}") from e


def copy(text: str) -> None:
    command = ["pbcopy"] if MACOS else ["wl-copy", "--type", "text/plain;charset=utf-8"]
    env = {**os.environ, "LC_CTYPE": "UTF-8"} if MACOS else None  # pbcopy mangles accents otherwise
    try:
        # wl-copy leaves a child serving the clipboard: do not capture its output, or we would hang.
        subprocess.run(
            command,
            input=text.encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise DicteeError(f"Cannot copy to the clipboard: {e}") from e


def dictate(stop: threading.Event) -> None:
    config = load_config()
    with tempfile.TemporaryDirectory(dir=runtime_dir()) as tmp:
        path = Path(tmp) / "audio.wav"
        record(path, stop, config.get("start_sound"))
        try:
            audio = path.read_bytes()
        except OSError as e:
            raise DicteeError(f"No audio recorded: {e}") from e
    text = transcribe(config, audio)
    if not text:
        raise DicteeError("Nothing was transcribed")
    copy(text)
    play(config.get("end_sound"))


def toggle() -> None:
    stop = threading.Event()
    # Installed before the lock is taken, so a very fast second press is never fatal.
    signal.signal(signal.SIGUSR1, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # run the cleanup on logout

    with open(runtime_dir() / "lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            pid = lock.read().strip()
            if pid:
                os.kill(int(pid), signal.SIGUSR1)
            return
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()
        try:
            dictate(stop)
        finally:
            lock.truncate(0)


def main() -> int:
    parser = argparse.ArgumentParser(prog="dictee", description="Dictate to the clipboard.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("toggle", help="start recording, or stop, transcribe and copy")
    parser.parse_args()
    try:
        toggle()
    except DicteeError as e:
        notify(str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
