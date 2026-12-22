"""Double-clap detection for audio frames from KAREN's existing mic stream."""
from __future__ import annotations

import math
import threading
import time
from typing import Callable

import numpy as np


class DoubleClapWakeDetector:
    """Detect two sharp audio transients without opening an audio stream."""

    _STARTUP_WARMUP = 3.0
    _MIN_CLAP_GAP = 0.06
    _TRIGGER_COOLDOWN = 1.25

    def __init__(
        self,
        on_detect: Callable[[], None],
        *,
        enabled: bool = False,
        sensitivity: int | str = 7,
        interval: float | str = 0.5,
        logger: Callable[[str], None] = print,
    ):
        self._on_detect = on_detect
        self._logger = logger
        self._lock = threading.Lock()
        self._enabled = False
        self._sensitivity = 7
        self._interval = 0.5
        self._first_clap_at: float | None = None
        self._last_clap_at = float("-inf")
        self._cooldown_until = float("-inf")
        self._started_at: float | None = None
        self._noise_floor = 0.01
        self._armed = True
        self.configure(enabled=enabled, sensitivity=sensitivity, interval=interval)

    @staticmethod
    def _clamp_sensitivity(value: int | str) -> int:
        try:
            return max(1, min(10, int(value)))
        except (TypeError, ValueError):
            return 7

    @staticmethod
    def _clamp_interval(value: float | str) -> float:
        try:
            seconds = float(value)
            if not math.isfinite(seconds):
                return 0.5
            return max(0.35, min(1.5, seconds))
        except (TypeError, ValueError):
            return 0.5

    def configure(
        self,
        *,
        enabled: bool,
        sensitivity: int | str,
        interval: float | str,
    ) -> None:
        """Apply validated settings; a partial clap sequence never crosses edits."""
        with self._lock:
            self._enabled = bool(enabled)
            self._sensitivity = self._clamp_sensitivity(sensitivity)
            self._interval = self._clamp_interval(interval)
            self._first_clap_at = None
            self._last_clap_at = float("-inf")
            self._cooldown_until = float("-inf")
            self._started_at = None
            self._noise_floor = 0.01
            self._armed = True

    def reset(self) -> None:
        with self._lock:
            self._first_clap_at = None
            self._last_clap_at = float("-inf")
            self._cooldown_until = float("-inf")
            self._started_at = None
            self._noise_floor = 0.01
            self._armed = True

    def process_frame(self, frame, now: float | None = None) -> bool:
        """Inspect one int16 mic frame and return True when a double clap fires."""
        try:
            samples = np.asarray(frame)
            if samples.size == 0:
                return False
            samples = samples.astype(np.float32, copy=False)
            peak = float(np.max(np.abs(samples)))
            rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float32))))
        except (TypeError, ValueError, OverflowError):
            return False

        if not math.isfinite(peak) or not math.isfinite(rms):
            return False

        scale = 1.0 if peak <= 1.0 else 32768.0
        peak_level = peak / scale
        rms_level = rms / scale
        try:
            timestamp = time.monotonic() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(timestamp):
            return False
        detected = False
        log_message = None

        with self._lock:
            if not self._enabled:
                return False

            if self._started_at is None:
                self._started_at = timestamp
            if timestamp - self._started_at < self._STARTUP_WARMUP:
                self._first_clap_at = None
                self._armed = True
                self._noise_floor = (
                    self._noise_floor * 0.97 + min(rms_level, 0.1) * 0.03
                )
                return False

            if (self._first_clap_at is not None
                    and timestamp - self._first_clap_at > self._interval):
                self._first_clap_at = None

            threshold = 0.70 - ((self._sensitivity - 1) / 9.0) * 0.54
            threshold = max(threshold, self._noise_floor * 4.0)
            active_floor = max(threshold * 0.2, self._noise_floor * 2.0)
            active_fraction = (
                float(np.count_nonzero(np.abs(samples) / scale >= active_floor))
                / samples.size
            )
            crest_factor = peak_level / max(rms_level, 1e-6)
            is_clap = (
                peak_level >= threshold
                and crest_factor >= 2.7
                and active_fraction >= 0.035
            )

            if not is_clap:
                self._armed = True
                if peak_level < max(threshold * 0.65, self._noise_floor * 3.0):
                    self._noise_floor = (
                        self._noise_floor * 0.97 + min(rms_level, 0.4) * 0.03
                    )
                return False
            if not self._armed:
                return False
            self._armed = False
            if timestamp < self._cooldown_until:
                return False
            if timestamp - self._last_clap_at < self._MIN_CLAP_GAP:
                return False
            self._last_clap_at = timestamp

            if self._first_clap_at is None:
                self._first_clap_at = timestamp
                log_message = "Double-clap detector heard the first clap"
            elif timestamp - self._first_clap_at <= self._interval:
                self._first_clap_at = None
                self._cooldown_until = timestamp + self._TRIGGER_COOLDOWN
                detected = True
                log_message = "Double-clap detector confirmed both claps"
            else:
                self._first_clap_at = timestamp
                log_message = "Double-clap detector restarted its clap window"

        if log_message:
            try:
                self._logger(log_message)
            except Exception as exc:
                print(f"Double clap wake: diagnostic log error — {exc}")
        if detected:
            try:
                self._on_detect()
            except Exception as exc:
                self._logger(f"Double clap wake: callback error — {exc}")
        return detected
