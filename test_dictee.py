"""End-to-end tests with fake recorder, clipboard and API. No microphone, no network."""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("dictee.py")

# Writes its file only when terminated, like a recorder finishing its header.
RECORDER = """#!{python}
import signal, sys, time
def done(*_):
    open(sys.argv[-1], "wb").write(b"RIFFfake-audio")
    sys.exit(0)
signal.signal(signal.SIGTERM, done)
open({ready!r}, "w").close()
time.sleep(30)
"""


class Api(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.requests.append(
            (self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"])))
        )
        time.sleep(self.server.delay)
        status, payload = self.server.reply
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *_):
        pass


class ToggleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        for d in ("bin", "run", "config/dictee"):
            (self.root / d).mkdir(parents=True)
        self.ready, self.clipboard, self.notified = (
            self.root / n for n in ("ready", "clipboard", "notified")
        )
        recorder = RECORDER.format(python=sys.executable, ready=str(self.ready))
        for name in ("pw-record", "sox"):
            self.tool(name, recorder)
        for name in ("wl-copy", "pbcopy"):
            self.tool(name, f"#!/bin/sh\ncat > '{self.clipboard}'\n")
        for name in ("notify-send", "osascript"):
            self.tool(name, f"#!/bin/sh\necho \"$@\" > '{self.notified}'\n")

        self.api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
        self.api.requests, self.api.delay = [], 0
        self.api.reply = (200, {"text": " Déployer le chart Helm.\n"})
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)

        (self.root / "key").write_text("s3cret\n")
        self.configure()
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "no_proxy": "127.0.0.1",
        }

    def tool(self, name, content):
        (self.bin / name).write_text(content)
        (self.bin / name).chmod(0o755)

    def configure(self, extra=""):
        (self.root / "config/dictee/config.toml").write_text(
            f'url = "http://127.0.0.1:{self.api.server_port}/api"\nmodel = "some/model"\n'
            f'api_key_file = "{self.root / "key"}"\n{extra}'
        )

    def toggle(self):
        process = subprocess.Popen(
            [sys.executable, SCRIPT, "toggle"], env=self.env, stderr=subprocess.PIPE
        )
        self.addCleanup(process.stderr.close)
        return process

    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.01)

    def start(self):
        process = self.toggle()
        self.wait_for(self.ready.exists)
        return process

    def assert_no_audio_left(self):
        self.assertEqual([p.name for p in (self.root / "run/dictee").iterdir()], ["lock"])

    def test_records_then_transcribes_and_copies(self):
        self.configure('keyterms = ["kubectl", "Helm"]\n')
        first = self.start()
        self.assertEqual(self.toggle().wait(10), 0)
        self.assertEqual(first.wait(10), 0)

        self.assertEqual(self.clipboard.read_text(), "Déployer le chart Helm.")
        [(path, headers, body)] = self.api.requests
        self.assertEqual(path, "/api/v1/audio/transcriptions")
        self.assertEqual(headers["Authorization"], "Bearer s3cret")
        self.assertIn(b"RIFFfake-audio", body)
        self.assertIn(b"some/model", body)
        self.assertEqual(body.count(b'name="keyterms[]"'), 2)
        self.assert_no_audio_left()

    def test_can_dictate_twice(self):
        for _ in range(2):
            self.ready.unlink(missing_ok=True)
            first = self.start()
            self.toggle().wait(10)
            self.assertEqual(first.wait(10), 0)
        self.assertEqual(len(self.api.requests), 2)

    def test_press_during_transcription_is_ignored(self):
        self.api.delay = 1
        first = self.start()
        self.toggle().wait(10)
        self.wait_for(lambda: self.api.requests)
        self.assertEqual(self.toggle().wait(10), 0)
        self.assertEqual(first.wait(10), 0)
        self.assertEqual(len(self.api.requests), 1)

    def test_api_error_is_shown_and_clipboard_untouched(self):
        self.api.reply = (401, {"error": "bad key"})
        first = self.start()
        self.toggle().wait(10)
        self.assertEqual(first.wait(10), 1)
        self.assertIn("401", self.notified.read_text())
        self.assertFalse(self.clipboard.exists())
        self.assert_no_audio_left()

    def test_recorder_failure_is_shown(self):
        for name in ("pw-record", "sox"):
            self.tool(name, "#!/bin/sh\necho no microphone >&2\nexit 1\n")
        self.assertEqual(self.toggle().wait(10), 1)
        self.assertIn("no microphone", self.notified.read_text())
        self.assertEqual(self.api.requests, [])

    def test_sigterm_deletes_audio(self):
        first = self.start()
        first.terminate()
        self.assertEqual(first.wait(10), 1)
        self.assertEqual(self.api.requests, [])
        self.assert_no_audio_left()


if __name__ == "__main__":
    unittest.main()
