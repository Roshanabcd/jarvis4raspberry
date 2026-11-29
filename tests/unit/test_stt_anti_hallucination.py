"""Unit tests for Voice Anti-Hallucination and Real-Speech Gating."""

import math
import os
import struct
import tempfile
import wave
from unittest.mock import MagicMock, patch

import pytest

from apps.voice.stt import (
    SpeechToText,
    check_audio_speech_quality,
    is_hallucinated_transcript,
)
from apps.voice.wake_word_engine import WakeState, WakeWordEngine


def test_is_hallucinated_transcript_rejects_19x_repetition():
    """Live bug reproduction: Whisper repeating the same phrase 19 times."""
    ghost_text = (
        "I'm here to talk about the action. What's up Aliya? Hello, ladies. "
        "I'm here to talk about the action. " * 19
    )
    assert is_hallucinated_transcript(ghost_text) is True


def test_is_hallucinated_transcript_rejects_ngram_and_word_repetition():
    """Detect repetitive n-grams and repeated single words."""
    # 2-word n-gram repeating 5 times
    phrase_2gram = "the action the action the action the action the action"
    assert is_hallucinated_transcript(phrase_2gram) is True

    # 1-word repeating >= 5 times
    repeated_words = "you you you you you you you"
    assert is_hallucinated_transcript(repeated_words) is True

    # Low lexical diversity long string
    low_diversity = "talk action talk action talk action talk action talk action talk action"
    assert is_hallucinated_transcript(low_diversity) is True


def test_is_hallucinated_transcript_rejects_known_silence_artifacts():
    """Detect common Whisper silence/subtitle hallucinations."""
    artifacts = [
        "Thank you for watching.",
        "Thanks for watching!",
        "Please subscribe to my channel",
        "Like and subscribe",
        "Subtitles by Amara.org",
        "Subtitles created by community",
        "I don't know what I'm talking about.",
        "What's up Aliya?",
        "Hello ladies",
        "See you next time",
        "Thanks for listening",
        "you",
        "bye",
        "silence",
    ]
    for text in artifacts:
        assert is_hallucinated_transcript(text) is True, f"Failed to reject artifact: {text}"


def test_is_hallucinated_transcript_accepts_valid_speech():
    """Ensure legitimate user voice commands are never falsely rejected."""
    valid_commands = [
        "what is the time",
        "open youtube in chrome",
        "what is running on my pc",
        "turn on the living room lights",
        "can you play tu thodi der on youtube",
        "check system temperature and cpu status",
        "stop",
        "mute",
        "yes please",
        "no thank you",
        "hello jarvis what is my system status",
    ]
    for cmd in valid_commands:
        assert is_hallucinated_transcript(cmd) is False, f"Falsely rejected valid command: {cmd}"


def test_check_audio_speech_quality_pure_silence():
    """Reject pure silence WAV files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        silent_wav = os.path.join(tmpdir, "silent.wav")
        with wave.open(silent_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 16000)  # 1.0s of pure silence

        is_speech, rms, active_dur = check_audio_speech_quality(silent_wav)
        assert is_speech is False
        assert rms == 0.0
        assert active_dur == 0.0


def test_check_audio_speech_quality_low_energy_noise():
    """Reject ambient noise floor without human speech."""
    with tempfile.TemporaryDirectory() as tmpdir:
        noise_wav = os.path.join(tmpdir, "noise.wav")
        with wave.open(noise_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            # Low-amplitude room hum (RMS ~ 15)
            frames = struct.pack("<16000h", *([15] * 16000))
            wf.writeframes(frames)

        is_speech, rms, active_dur = check_audio_speech_quality(noise_wav, min_rms=35.0)
        assert is_speech is False
        assert rms < 35.0


def test_check_audio_speech_quality_short_click_rejected():
    """Reject short blip/click failing sustained speech duration (>= 0.35s)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        click_wav = os.path.join(tmpdir, "click.wav")
        with wave.open(click_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            # 50ms of high amplitude click, followed by 1.5s of silence
            click_samples = [800] * 800  # 50ms at 16kHz
            silence_samples = [0] * (16000 + 8000)  # 1.5s silence
            all_samples = click_samples + silence_samples
            wf.writeframes(struct.pack(f"<{len(all_samples)}h", *all_samples))

        is_speech, rms, active_dur = check_audio_speech_quality(
            click_wav,
            min_speech_duration_s=0.35,
        )
        assert is_speech is False
        assert active_dur == 0.05  # only 50ms active, below 0.35s


def test_check_audio_speech_quality_valid_speech():
    """Accept audio with sustained speech energy."""
    with tempfile.TemporaryDirectory() as tmpdir:
        speech_wav = os.path.join(tmpdir, "speech.wav")
        with wave.open(speech_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            # 0.8s of sustained speech energy (amplitude 600)
            speech_samples = [600] * int(16000 * 0.8)
            wf.writeframes(struct.pack(f"<{len(speech_samples)}h", *speech_samples))

        is_speech, rms, active_dur = check_audio_speech_quality(
            speech_wav,
            min_speech_duration_s=0.35,
        )
        assert is_speech is True
        assert rms >= 500.0
        assert active_dur >= 0.75


def test_whisper_segment_filtering_rejects_hallucinations(monkeypatch, tmp_path):
    """Verify segment-level threshold gating in SpeechToText.transcribe."""
    audio_path = tmp_path / "test_audio.wav"
    with wave.open(str(audio_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<16000h", *([500] * 16000)))

    stt = SpeechToText(simulation_mode=False)
    monkeypatch.setattr(stt, "_ensure_model", lambda: None)

    # 1. Reject segment with no_speech_prob > 0.6
    fake_whisper = MagicMock()
    fake_whisper.transcribe.return_value = {
        "text": "hallucinated silence ghost",
        "segments": [
            {
                "text": "hallucinated silence ghost",
                "no_speech_prob": 0.88,
                "avg_logprob": -0.4,
                "compression_ratio": 1.1,
            }
        ],
    }
    stt.model = fake_whisper
    result = stt.transcribe(str(audio_path))
    assert result == ""
    assert stt.last_status == "unintelligible"

    # 2. Reject segment with avg_logprob < -1.0
    fake_whisper.transcribe.return_value = {
        "text": "low confidence noise",
        "segments": [
            {
                "text": "low confidence noise",
                "no_speech_prob": 0.1,
                "avg_logprob": -1.8,
                "compression_ratio": 1.2,
            }
        ],
    }
    result = stt.transcribe(str(audio_path))
    assert result == ""

    # 3. Reject segment with compression_ratio > 2.2
    fake_whisper.transcribe.return_value = {
        "text": "repeat repeat repeat repeat",
        "segments": [
            {
                "text": "repeat repeat repeat repeat",
                "no_speech_prob": 0.1,
                "avg_logprob": -0.3,
                "compression_ratio": 2.7,
            }
        ],
    }
    result = stt.transcribe(str(audio_path))
    assert result == ""

    # 4. Reject known hallucination phrase even if segment metrics pass
    fake_whisper.transcribe.return_value = {
        "text": "Thank you for watching.",
        "segments": [
            {
                "text": "Thank you for watching.",
                "no_speech_prob": 0.05,
                "avg_logprob": -0.2,
                "compression_ratio": 1.1,
            }
        ],
    }
    result = stt.transcribe(str(audio_path))
    assert result == ""
    assert stt.last_status == "hallucination_rejected"

    # 5. Accept valid clean command
    fake_whisper.transcribe.return_value = {
        "text": "open youtube in chrome",
        "segments": [
            {
                "text": "open youtube in chrome",
                "no_speech_prob": 0.04,
                "avg_logprob": -0.15,
                "compression_ratio": 1.05,
            }
        ],
    }
    result = stt.transcribe(str(audio_path))
    assert result == "open youtube in chrome"
    assert stt.last_status == "recognized"


def test_wake_word_engine_discards_silence_without_calling_whisper(monkeypatch, tmp_path):
    """Ensure WakeWordEngine in COMMAND_SUBMITTED skips Whisper on pure ambient noise."""
    engine = WakeWordEngine(temp_dir=str(tmp_path))
    engine.ambient_noise_floor = 40.0
    engine._is_running = True
    engine.set_state(WakeState.LISTENING_SPEECH)
    engine.silence_timeout_s = 0.0

    # Write silent speech chunk
    def fake_silent_record(path, duration_s=1.5):
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 16000)
        return True

    monkeypatch.setattr(engine, "_record_audio_chunk", fake_silent_record)
    monkeypatch.setattr(engine, "_check_daemon_commands", lambda: None)
    monkeypatch.setattr(engine, "_is_tts_playing", lambda: False)

    rms_seq = [150.0, 10.0]
    def mock_rms(_):
        return rms_seq.pop(0) if rms_seq else 10.0
    monkeypatch.setattr(engine, "_calculate_audio_rms", mock_rms)

    transcribe_mock = MagicMock(return_value="should never be called")
    monkeypatch.setattr(engine, "_transcribe", transcribe_mock)

    executed_cmds = []
    def record_exec(cmd):
        executed_cmds.append(cmd)
        engine.stop()
    monkeypatch.setattr(engine, "_execute_command_and_respond", record_exec)

    orig_set_state = engine.set_state
    def tracking_set_state(s):
        orig_set_state(s)
        if s == WakeState.STANDBY_LISTENING:
            engine.stop()
    monkeypatch.setattr(engine, "set_state", tracking_set_state)

    engine._run_loop()

    # Whisper should NEVER be called on pure silence, and no command executed
    transcribe_mock.assert_not_called()
    assert executed_cmds == []
