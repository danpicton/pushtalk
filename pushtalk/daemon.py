"""Push-to-talk STT daemon.

Holds a faster-whisper model warm, keeps the microphone open into a small
ring buffer (so recordings include pre-roll from just before the keypress),
and listens on a Unix socket for start/stop/toggle/cancel commands from
sttctl. On stop, the recorded audio is transcribed and the text is typed
into the focused window via `wtype -` (text is passed on stdin).
"""

import argparse
import os
import queue
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque

import numpy as np

from .paths import default_socket_path, default_state_path

SAMPLE_RATE = 16000
NOTIFY_ID = "919191"  # stable replace-id so notifications update in place

__all__ = ["default_socket_path", "default_state_path", "main"]


def log(msg):
    print(f"[sttd] {msg}", file=sys.stderr, flush=True)


class Recorder:
    """Always-on microphone capture with a pre-roll ring buffer."""

    def __init__(self, preroll_sec, max_sec, device=None):
        self.preroll_samples = int(preroll_sec * SAMPLE_RATE)
        self.max_samples = int(max_sec * SAMPLE_RATE)
        self.device = device
        self.lock = threading.Lock()
        self.preroll = deque()  # (chunk, len) pairs, trimmed to preroll_samples
        self.preroll_len = 0
        self.chunks = []
        self.recorded = 0
        self.recording = False
        self.overrun = threading.Event()
        self.session = 0  # bumped per recording, so a late overrun can't
        self.overrun_session = None  # auto-stop the *next* recording
        self.stream = None

    def start_stream(self):
        import sounddevice as sd

        self.stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            device=self.device,
            callback=self._callback,
        )
        self.stream.start()

    def _callback(self, indata, frames, time_info, status):
        if status:
            log(f"audio status: {status}")
        chunk = indata[:, 0].copy()
        with self.lock:
            if self.recording:
                self.chunks.append(chunk)
                self.recorded += len(chunk)
                if self.recorded >= self.max_samples:
                    self.overrun_session = self.session
                    self.overrun.set()
            else:
                self.preroll.append(chunk)
                self.preroll_len += len(chunk)
                # keep at least preroll_samples, but never empty the deque
                # (preroll_samples can legitimately be 0)
                while (len(self.preroll) > 1
                       and self.preroll_len - len(self.preroll[0])
                       >= self.preroll_samples):
                    self.preroll_len -= len(self.preroll.popleft())

    def start(self):
        with self.lock:
            if self.recording:
                return False
            self.chunks = list(self.preroll)
            self.recorded = sum(len(c) for c in self.chunks)
            self.recording = True
            self.session += 1
            self.overrun.clear()
            return True

    def stop(self, session=None):
        """Stop and return the recording. `session`, if given, only stops
        that specific recording — a stale watchdog wakeup is ignored."""
        with self.lock:
            if not self.recording:
                return None
            if session is not None and session != self.session:
                return None
            self.recording = False
            chunks, self.chunks = self.chunks, []
            self.preroll.clear()
            self.preroll_len = 0
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks)

    def cancel(self):
        with self.lock:
            was = self.recording
            self.recording = False
            self.chunks = []
            # drop the pre-roll too (as stop() does), otherwise the audio
            # captured just before this recording would be prepended to the
            # next one — replaying the start of what the user just discarded
            self.preroll.clear()
            self.preroll_len = 0
        return was


class Daemon:
    def __init__(self, args):
        self.args = args
        self.recorder = Recorder(args.preroll, args.max_duration, args.audio_device)
        self.jobs = queue.Queue()  # audio arrays awaiting transcription
        self.model = None
        self.server = None
        self.running = True
        self.have_notify = shutil.which("notify-send") is not None
        self.state_lock = threading.Lock()
        self.pending = 0  # jobs queued or in flight
        self.published = None  # last state written, to skip no-op writes

    # -- feedback ---------------------------------------------------------

    def current_state(self):
        """Derive the state rather than tracking it in a variable: the accept
        loop and the worker both publish, and a recording started while the
        previous one is still transcribing must not be reported as idle."""
        if self.recorder.recording:
            return "recording"
        with self.state_lock:
            return "transcribing" if self.pending else "idle"

    def publish_state(self, state=None):
        """Write the state file and poke whatever renders it."""
        state = state or self.current_state()
        with self.state_lock:
            if state == self.published:
                return
            self.published = state
        path = self.args.state_file
        if path:
            try:
                # write-and-rename: a reader must never see a half-written
                # file, and waybar reads this on a signal we're about to send
                tmp = f"{path}.{os.getpid()}.tmp"
                with open(tmp, "w") as fh:
                    fh.write(state + "\n")
                os.replace(tmp, path)
            except OSError as e:
                log(f"cannot write state file {path}: {e}")
        if self.args.state_cmd:
            try:
                subprocess.run(shlex.split(self.args.state_cmd),
                               check=False, timeout=2)
            except (OSError, subprocess.SubprocessError) as e:
                log(f"state command failed: {e!r}")

    def notify(self, body, ms=2000):
        if self.args.no_notify or not self.have_notify:
            return
        try:
            # timeout: notify() runs on the socket accept loop, so a wedged
            # notification daemon must not stall start/stop commands
            subprocess.run(
                ["notify-send", "-a", "pushtalk", "-r", NOTIFY_ID,
                 "-t", str(ms), "pushtalk", body],
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    # -- typing -----------------------------------------------------------

    def inject(self, text):
        cmd = shlex.split(self.args.type_cmd)
        try:
            subprocess.run(cmd, input=text.encode(), check=True, timeout=30)
        except FileNotFoundError:
            log(f"type command not found: {cmd[0]!r} — transcript was: {text}")
            self.notify(f"{cmd[0]} not found — see log")
        except subprocess.CalledProcessError as e:
            log(f"type command failed ({e.returncode}) — transcript was: {text}")
            self.notify("typing failed — see log")
        except subprocess.TimeoutExpired:
            log(f"type command timed out — transcript was: {text}")
            self.notify("typing timed out — see log")
        except OSError as e:
            # e.g. the type command exists but isn't executable
            log(f"type command unusable ({e}) — transcript was: {text}")
            self.notify("typing failed — see log")

    # -- transcription ----------------------------------------------------

    def load_model(self):
        from faster_whisper import WhisperModel

        t0 = time.monotonic()
        log(f"loading model {self.args.model!r} ({self.args.compute_type}, "
            f"{self.args.threads} threads)…")
        self.model = WhisperModel(
            self.args.model,
            device="cpu",
            compute_type=self.args.compute_type,
            cpu_threads=self.args.threads,
        )
        log(f"model ready in {time.monotonic() - t0:.1f}s")

    def transcribe(self, audio):
        t0 = time.monotonic()
        segments, _info = self.model.transcribe(
            audio,
            language=self.args.language,
            beam_size=self.args.beam_size,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
        )
        text = "".join(s.text for s in segments).strip()
        dur = len(audio) / SAMPLE_RATE
        log(f"transcribed {dur:.1f}s audio in {time.monotonic() - t0:.1f}s: "
            f"{text[:80]!r}")
        return text

    def worker(self):
        """Single worker so transcripts are injected in the order spoken."""
        while True:
            audio = self.jobs.get()
            if audio is None:
                return
            # everything is inside the try: an escaping exception would kill
            # the only worker, leaving the daemon silently accepting jobs it
            # will never transcribe
            try:
                text = self.transcribe(audio)
                if text:
                    if not self.args.no_trailing_space:
                        text += " "
                    self.inject(text)
                    self.notify("done", ms=800)
                else:
                    self.notify("(no speech detected)", ms=1200)
            except Exception as e:
                log(f"job failed: {e!r}")
                try:
                    self.notify("transcription failed — see log")
                except Exception:
                    pass
            finally:
                # in the finally: a failed job must still clear the
                # transcribing indicator, or the bar sticks on amber forever
                with self.state_lock:
                    self.pending -= 1
                self.publish_state()

    # -- commands ---------------------------------------------------------

    def cmd_start(self):
        if self.recorder.start():
            self.notify("recording…", ms=60000)
            self.publish_state()
            return "recording"
        return "already-recording"

    def cmd_stop(self, session=None):
        audio = self.recorder.stop(session=session)
        if audio is None:
            return "not-recording"
        self.notify("transcribing…", ms=30000)
        # count the job before queueing it, so the worker can't finish and
        # decrement before we've incremented
        with self.state_lock:
            self.pending += 1
        self.jobs.put(audio)
        self.publish_state()
        return "transcribing"

    def cmd_toggle(self):
        if self.recorder.recording:
            return self.cmd_stop()
        return self.cmd_start()

    def cmd_cancel(self):
        if self.recorder.cancel():
            self.notify("cancelled", ms=800)
            self.publish_state()
            return "cancelled"
        return "not-recording"

    def cmd_status(self):
        return self.current_state()

    def handle(self, line):
        handlers = {
            "start": self.cmd_start,
            "stop": self.cmd_stop,
            "toggle": self.cmd_toggle,
            "cancel": self.cmd_cancel,
            "status": self.cmd_status,
        }
        fn = handlers.get(line)
        return fn() if fn else f"unknown-command:{line}"

    # -- main loop --------------------------------------------------------

    def watchdog(self):
        """Auto-stop if a release event was lost and recording runs long."""
        while self.running:
            if self.recorder.overrun.wait(timeout=0.5):
                session = self.recorder.overrun_session
                self.recorder.overrun.clear()
                # session-scoped: if the user already stopped and started a
                # new recording, this wakeup must not cut the new one short
                if self.cmd_stop(session=session) != "not-recording":
                    log("max duration reached, auto-stopped")

    def bind_socket(self):
        """Claim the control socket. Done before the model loads so a second
        instance fails fast instead of paying for a model load (and, under
        systemd Restart=on-failure, looping on it)."""
        path = self.args.socket
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, mode=0o700, exist_ok=True)
        if os.path.exists(path):
            # refuse to clobber a live daemon; clean up a stale socket
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(path)
                probe.close()
                log(f"another daemon is already listening on {path}")
                sys.exit(1)
            except ConnectionRefusedError:
                os.unlink(path)
            except OSError:
                os.unlink(path)

        server = socket.socket(socket.AF_UNIX)
        # umask, not a post-bind chmod: chmod leaves a window in which the
        # socket is connectable by other local users
        old_umask = os.umask(0o077)
        try:
            server.bind(path)
        finally:
            os.umask(old_umask)
        server.listen(4)
        server.settimeout(0.5)
        self.server = server
        log(f"listening on {path}")

    def serve(self):
        path = self.args.socket
        server = self.server

        def shutdown(signum, frame):
            self.running = False

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, shutdown)
            signal.signal(signal.SIGINT, shutdown)

        try:
            while self.running:
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    try:
                        conn.settimeout(2)
                        line = conn.recv(256).decode().strip()
                        reply = self.handle(line)
                        conn.sendall((reply + "\n").encode())
                    except OSError:
                        pass
        finally:
            server.close()
            if os.path.exists(path):
                os.unlink(path)
            # "off", not a deleted file: a bar reading this can tell "daemon
            # stopped" apart from "daemon never started / file not created"
            self.publish_state("off")
            log("shut down")

    def run(self):
        self.bind_socket()
        self.load_model()
        # warm up: first inference pays one-off allocation costs
        self.transcribe(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))
        self.recorder.start_stream()
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.watchdog, daemon=True).start()
        self.notify("ready", ms=1500)
        self.publish_state("idle")
        self.serve()


def main():
    p = argparse.ArgumentParser(description="Push-to-talk STT daemon")
    p.add_argument("--model", default="small.en",
                   help="faster-whisper model name or path (default: small.en)")
    p.add_argument("--compute-type", default="int8",
                   help="ctranslate2 compute type (default: int8)")
    p.add_argument("--threads", type=int, default=os.cpu_count() or 4,
                   help="CPU threads for inference")
    p.add_argument("--language", default="en",
                   help="language code, or 'auto' to detect (default: en)")
    p.add_argument("--beam-size", type=int, default=5)
    p.add_argument("--preroll", type=float, default=0.5,
                   help="seconds of audio kept from before the keypress")
    p.add_argument("--max-duration", type=float, default=120,
                   help="auto-stop after this many seconds of recording")
    p.add_argument("--socket", default=default_socket_path())
    p.add_argument("--audio-device", default=None,
                   help="sounddevice input device name/index (default: system default)")
    p.add_argument("--type-cmd", default="wtype -",
                   help="command that types stdin into the focused window "
                        "(default: 'wtype -'; try 'ydotool type --file -' as fallback)")
    p.add_argument("--no-trailing-space", action="store_true",
                   help="don't append a space after each injected transcript")
    p.add_argument("--no-notify", action="store_true",
                   help="disable notify-send status notifications")
    p.add_argument("--state-file", default=default_state_path(),
                   help="file updated with idle/recording/transcribing/off "
                        "on every transition; '' to disable")
    p.add_argument("--state-cmd", default="",
                   help="command run after each state change, e.g. "
                        "'pkill -RTMIN+8 waybar' to refresh a status bar")
    args = p.parse_args()
    try:
        shlex.split(args.state_cmd)
    except ValueError as e:
        p.error(f"--state-cmd is not valid shell syntax: {e}")
    if args.language == "auto":
        args.language = None
    try:
        type_cmd = shlex.split(args.type_cmd)
    except ValueError as e:
        p.error(f"--type-cmd is not valid shell syntax: {e}")
    if not type_cmd:
        p.error("--type-cmd must not be empty")
    if args.preroll < 0:
        p.error("--preroll must not be negative")
    if args.max_duration <= 0:
        p.error("--max-duration must be positive")

    Daemon(args).run()


if __name__ == "__main__":
    main()
