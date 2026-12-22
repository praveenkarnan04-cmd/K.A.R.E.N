import numpy as np

from core.clap_wake import DoubleClapWakeDetector


def _clap(level=22000):
    frame = np.zeros(1024, dtype=np.int16)
    frame[80:160] = level
    return frame


def _quiet():
    return np.zeros(1024, dtype=np.int16)


def _click(level=22000):
    frame = np.zeros(1024, dtype=np.int16)
    frame[80:100] = level
    return frame


def test_two_claps_inside_interval_activate_once():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=7, interval=0.8
    )

    detector.process_frame(_quiet(), now=0.0)
    assert detector.process_frame(_clap(), now=3.0) is False
    detector.process_frame(_quiet(), now=3.1)
    assert detector.process_frame(_clap(), now=3.4) is True
    assert activations == [True]


def test_claps_outside_interval_do_not_activate():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, interval=0.5
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_clap(), now=3.0)
    detector.process_frame(_quiet(), now=3.1)
    assert detector.process_frame(_clap(), now=3.7) is False
    assert activations == []


def test_disabled_and_non_transient_audio_do_not_activate():
    activations = []
    detector = DoubleClapWakeDetector(lambda: activations.append(True))

    assert detector.process_frame(_clap(), now=1.0) is False
    detector.configure(enabled=True, sensitivity=7, interval=0.8)
    sustained_tone = np.full(1024, 18000, dtype=np.int16)
    assert detector.process_frame(sustained_tone, now=2.0) is False
    assert activations == []


def test_sensitivity_and_interval_are_clamped():
    detector = DoubleClapWakeDetector(
        lambda: None, enabled=True, sensitivity=99, interval=10
    )

    assert detector._sensitivity == 10
    assert detector._interval == 1.5


def test_quiet_environmental_transient_below_threshold_is_ignored():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=7
    )

    detector.process_frame(_quiet(), now=0.0)
    assert detector.process_frame(_clap(level=9000), now=3.0) is False
    detector.process_frame(_quiet(), now=3.1)
    assert detector.process_frame(_clap(level=9000), now=3.4) is False
    assert activations == []


def test_short_click_like_impulses_are_not_claps():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=7
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_click(), now=3.0)
    detector.process_frame(_quiet(), now=3.1)
    assert detector.process_frame(_click(), now=3.4) is False
    assert activations == []


def test_one_double_clap_sequence_cannot_trigger_repeatedly():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, interval=0.8
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_clap(), now=3.0)
    detector.process_frame(_quiet(), now=3.1)
    assert detector.process_frame(_clap(), now=3.4) is True
    detector.process_frame(_quiet(), now=3.5)
    detector.process_frame(_clap(), now=3.8)
    detector.process_frame(_quiet(), now=3.9)
    assert detector.process_frame(_clap(), now=4.1) is False
    assert activations == [True]

    detector.process_frame(_quiet(), now=4.8)
    detector.process_frame(_clap(), now=5.0)
    detector.process_frame(_quiet(), now=5.1)
    assert detector.process_frame(_clap(), now=5.3) is True
    assert activations == [True, True]


def test_microphone_startup_transients_are_ignored_during_warmup():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=10
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_clap(), now=1.0)
    detector.process_frame(_quiet(), now=1.1)
    assert detector.process_frame(_clap(), now=1.4) is False
    detector.process_frame(_quiet(), now=4.0)
    detector.process_frame(_clap(), now=4.2)
    detector.process_frame(_quiet(), now=4.4)
    assert detector.process_frame(_clap(), now=4.6) is True
    assert activations == [True]


def test_max_sensitivity_detects_moderate_double_clap():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=10
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_quiet(), now=3.0)
    detector.process_frame(_clap(level=7000), now=3.2)
    detector.process_frame(_quiet(), now=3.4)

    assert detector.process_frame(_clap(level=7000), now=3.6) is True
    assert activations == [True]


def test_double_claps_with_short_gap_are_accepted():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=10
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_quiet(), now=3.0)
    detector.process_frame(_clap(level=7000), now=3.2)
    detector.process_frame(_quiet(), now=3.3)

    assert detector.process_frame(_clap(level=7000), now=3.36) is True
    assert activations == [True]


def test_double_claps_with_very_short_gap_are_accepted():
    activations = []
    detector = DoubleClapWakeDetector(
        lambda: activations.append(True), enabled=True, sensitivity=10
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_quiet(), now=3.0)
    detector.process_frame(_clap(level=7000), now=3.2)
    detector.process_frame(_quiet(), now=3.24)

    assert detector.process_frame(_clap(level=7000), now=3.28) is True
    assert activations == [True]


def test_detector_logs_each_clap_candidate_and_confirmed_pair():
    messages = []
    detector = DoubleClapWakeDetector(
        lambda: None,
        enabled=True,
        sensitivity=10,
        logger=messages.append,
    )

    detector.process_frame(_quiet(), now=0.0)
    detector.process_frame(_quiet(), now=3.0)
    detector.process_frame(_clap(level=7000), now=3.2)
    detector.process_frame(_quiet(), now=3.3)
    detector.process_frame(_clap(level=7000), now=3.6)

    assert messages == [
        "Double-clap detector heard the first clap",
        "Double-clap detector confirmed both claps",
    ]
