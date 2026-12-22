
"""
Local Vosk wake-word detection for KAREN.

The microphone callback only queues audio frames.
Vosk recognition runs in a separate background thread.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Callable

SAMPLE_RATE = 16000
WAKE_PHRASE = "karen"
MODEL_PATH = (
    Path(__file__).resolve().parent.parent
    / "vosk-model"
    / "vosk-model-small-en-us-0.15"
)


def is_installed() -> bool:
    try:
        import vosk
        return True
    except ImportError:
        return False


def is_ready() -> bool:
    return is_installed() and (MODEL_PATH / "am").is_dir()


def install_and_download(
    logger: Callable[[str], None] = print,
    notify: Callable[[str], None] | None = None,
) -> tuple[bool, str]:
    if is_ready():
        return True, "Vosk wake-word model is ready."

    message = f"Vosk model not found: {MODEL_PATH}"
    logger(message)
    if notify:
        notify(message)
    return False, message


class WakeWordDetector:

    def __init__(
        self,
        on_detect: Callable[[], None],
        threshold: float = 0.5,
        logger: Callable[[str], None] = print,
        notify: Callable[[str], None] | None = None,
    ):
        self._on_detect = on_detect
        self._logger = logger
        self._notify = notify or (lambda _msg: None)

        self._queue: queue.Queue = queue.Queue(maxsize=50)
        self._thread: threading.Thread | None = None
        self._running = False
        self._ready = False

        self._model = None
        self._recognizer = None
        self._reset_pending = False
        self._last_detection = 0.0

    @property
    def ready(self) -> bool:
        return self._ready

    def start(self) -> bool:
        if self._running:
            return True

        if not is_ready():
            self._logger("Wake word: Vosk model is missing.")
            self._notify("Wake word unavailable — check the Vosk model folder.")
            return False

        try:
            from vosk import Model, KaldiRecognizer

            self._model = Model(str(MODEL_PATH))

            grammar = json.dumps([WAKE_PHRASE])
            self._recognizer = KaldiRecognizer(
                self._model, SAMPLE_RATE, grammar
            )

            self._running = True
            self._ready = True

            self._thread = threading.Thread(
                target=self._loop,
                daemon=True,
                name="VoskWakeWordThread",
            )
            self._thread.start()

            self._logger("Wake word: listening for 'Karen'.")
            return True

        except Exception as e:
            self._logger(f"Wake word: could not start Vosk — {e}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            self._model = None
            self._recognizer = None
            self._ready = False
            self._running = False
            return False

    def stop(self) -> None:
        self._running = False
        self._ready = False
        thread = self._thread

        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._thread = None
        self._recognizer = None
        self._model = None

    def reset(self) -> None:
        self._reset_pending = True

    def feed(self, frame_int16) -> None:
        """Non-blocking audio submission from the microphone callback."""
        if not self._running:
            return

        try:
            data = (
                frame_int16[:, 0].copy()
                if getattr(frame_int16, "ndim", 1) > 1
                else frame_int16.copy()
            )
            self._queue.put_nowait(data.tobytes())
        except queue.Full:
            pass
        except Exception:
            pass

    def _loop(self) -> None:
        while self._running:
            try:
                frame = self._queue.get(timeout=0.2)

                if frame is None or not self._running:
                    break

                if self._reset_pending:
                    self._reset_pending = False
                    self._drain()
                    self._new_recognizer()

                if self._recognizer is None:
                    continue

                if self._recognizer.AcceptWaveform(frame):
                    result = json.loads(self._recognizer.Result())
                    words = result.get("text", "").lower().split()

                    if WAKE_PHRASE in words:
                        now = time.monotonic()

                        if now - self._last_detection >= 2.0:
                            self._last_detection = now
                            self._drain()
                            self._new_recognizer()

                            try:
                                self._on_detect()
                            except Exception as e:
                                self._logger(
                                    f"Wake word: callback error — {e}"
                                )

            except queue.Empty:
                continue
            except Exception as e:
                self._logger(f"Wake word: recognition error — {e}")

    def _new_recognizer(self) -> None:
        try:
            from vosk import KaldiRecognizer

            grammar = json.dumps([WAKE_PHRASE])
            self._recognizer = KaldiRecognizer(
                self._model, SAMPLE_RATE, grammar
            )
        except Exception as e:
            self._logger(f"Wake word: recognizer reset failed — {e}")
            self._recognizer = None

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
