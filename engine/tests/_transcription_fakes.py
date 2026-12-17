"""Deterministic stand-ins for faster-whisper used by the transcription tests.

Nothing here downloads or loads a model. The fake ``WhisperModel`` records
every load and inference call so a test can prove that the backend split
kept the same call order, and it derives its segments from the chunk file
name so the transcript text is stable across runs and hosts.
"""

from __future__ import annotations

import json
import os
import sys
import types
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from vea.checkpoint import canonical_hash

# Keys of transcript metadata that change on every run or host (wall time,
# memory peaks, absolute paths). Golden comparisons drop them.
VOLATILE_METADATA_KEYS = ("elapsed_seconds", "peak_ram_mb", "peak_vram_mb", "progress_log")
# Keys PCC-02 added. The golden files predate them, so the byte comparison
# drops them and separate tests assert their values.
BACKEND_METADATA_KEYS = ("backend", "backend_version", "chunk_backends")


def write_silent_wav(path: Path, seconds: float) -> None:
    """Write a synthetic 16 kHz mono silent WAV (no personal media)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16_000)
        output.writeframes(b"\0\0" * int(16_000 * seconds))


def register_default_roughcut(project: Path, transcribe_indexes: list[int] | None = None) -> None:
    """Attach synthetic selection and generation records to a default roughcut WAV."""
    audio = project / "05_AUDIO" / "roughcut_voice.wav"
    selected = [1] if transcribe_indexes is None else list(transcribe_indexes)
    source_fingerprint = {"size_bytes": 123, "mtime_ns": 456}
    audio_streams = [{"audio_ordinal": 0, "global_index": 1, "title": "Synthetic"}]
    track_signature = canonical_hash(audio_streams)
    (project / "03_ANALYSIS").mkdir(parents=True, exist_ok=True)
    tracks = {"audio_streams": audio_streams, "source_fingerprint": source_fingerprint}
    selection = {
        "schema_version": 1,
        "transcribe_global_stream_indexes": selected,
        "output_global_stream_indexes": selected,
        "track_signature": track_signature,
        "source_fingerprint": source_fingerprint,
        "selected_by_user": True,
        "legacy_fallback_used": False,
    }
    voice_tracks = {
        "schema_version": 1,
        "transcribe_global_stream_indexes": selected,
        "output_global_stream_indexes": selected,
        "selected_global_stream_indexes": selected,
        "outputs": [audio.name],
        "roughcut_voice_fingerprint": {
            "size_bytes": audio.stat().st_size,
            "mtime_ns": audio.stat().st_mtime_ns,
        },
        "track_signature": track_signature,
        "source_fingerprint": source_fingerprint,
    }
    (project / "03_ANALYSIS" / "tracks.json").write_text(json.dumps(tracks), encoding="utf-8")
    (project / "03_ANALYSIS" / "voice_selection.json").write_text(json.dumps(selection), encoding="utf-8")
    (project / "05_AUDIO" / "voice_tracks.json").write_text(json.dumps(voice_tracks), encoding="utf-8")


class FakeWhisperFactory:
    """Build a fake ``faster_whisper`` module whose model can fail on demand.

    ``fail_load`` and ``fail_transcribe`` hold ``(model, device, compute)``
    tuples; ``None`` in a position matches anything.
    """

    def __init__(
        self,
        *,
        version: str | None = "1.1.1",
        fail_load: list[tuple[Any, Any, Any]] | None = None,
        fail_transcribe: list[tuple[Any, Any, Any]] | None = None,
        with_words: bool = True,
    ) -> None:
        self.version = version
        self.fail_load = fail_load or []
        self.fail_transcribe = fail_transcribe or []
        self.with_words = with_words
        self.calls: list[tuple[Any, ...]] = []
        self.load_options: list[dict[str, Any]] = []
        self.load_environment: list[dict[str, str | None]] = []

    @staticmethod
    def _matches(rules: list[tuple[Any, Any, Any]], key: tuple[str, str, str]) -> bool:
        return any(all(want is None or want == got for want, got in zip(rule, key)) for rule in rules)

    def module(self) -> types.ModuleType:
        factory = self

        class WhisperModel:
            def __init__(self, name: str, device: str, compute_type: str, **options: Any):
                factory.calls.append(("load", name, device, compute_type))
                factory.load_options.append(dict(options))
                factory.load_environment.append(
                    {
                        key: os.environ.get(key)
                        for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")
                    }
                )
                self.key = (name, device, compute_type)
                if factory._matches(factory.fail_load, self.key):
                    raise RuntimeError(f"synthetic load failure {name}/{device}/{compute_type}")

            def transcribe(self, path: str, **kwargs: Any):
                factory.calls.append(("transcribe", *self.key, Path(path).name, tuple(sorted(kwargs.items()))))
                if factory._matches(factory.fail_transcribe, self.key):
                    raise RuntimeError(f"synthetic CUDA out of memory {self.key}")
                stem = Path(path).stem
                index = int(stem.rsplit("_", 1)[-1])
                segments = []
                for offset, (start, end) in enumerate(((0.5, 2.25), (3.0, 5.125))):
                    words = None
                    if factory.with_words:
                        words = [
                            SimpleNamespace(start=start, end=start + 0.5, word=" 합성", probability=0.9),
                            SimpleNamespace(start=start + 0.5, end=end, word=f" 문장{index}-{offset}", probability=0.8),
                        ]
                    segments.append(
                        SimpleNamespace(
                            start=start,
                            end=end,
                            text=f" 합성 문장 {index}-{offset} ({self.key[0]})",
                            avg_logprob=-0.125 - offset / 8,
                            no_speech_prob=0.0625,
                            words=words,
                        )
                    )
                return iter(segments), SimpleNamespace(language=kwargs.get("language"), language_probability=0.875)

        module = types.ModuleType("faster_whisper")
        module.WhisperModel = WhisperModel  # type: ignore[attr-defined]
        if self.version is not None:
            module.__version__ = self.version  # type: ignore[attr-defined]
        return module

    def install(self, monkeypatch: Any) -> "FakeWhisperFactory":
        monkeypatch.setitem(sys.modules, "faster_whisper", self.module())
        return self


def normalized_transcript_outputs(project: Path, transcript_name: str = "transcript") -> dict[str, Any]:
    """Collect transcript outputs with run-specific values removed."""
    output_dir = project / "07_TRANSCRIPTS"
    payload = json.loads((output_dir / f"{transcript_name}.json").read_text(encoding="utf-8"))
    metadata = dict(payload["metadata"])
    for key in (*VOLATILE_METADATA_KEYS, *BACKEND_METADATA_KEYS):
        metadata.pop(key, None)
    # Depends on the OS running the test, not on the backend split; the golden
    # files were made on macOS. test_hardware_check_by_platform covers it.
    metadata["hardware_check"] = "<host dependent>"
    requested = dict(metadata["requested"])
    requested["source"] = "<source fingerprint>"
    metadata["requested"] = requested
    payload["metadata"] = metadata
    chunks = {}
    for path in sorted((output_dir / ".chunks").glob("*.json")):
        chunk = json.loads(path.read_text(encoding="utf-8"))
        for key in (*BACKEND_METADATA_KEYS, "chunk_signature"):
            chunk.pop(key, None)
        chunk["requested"] = {**chunk["requested"], "source": "<source fingerprint>"}
        chunks[path.name] = chunk
    events = []
    progress = output_dir / "transcription_progress.jsonl"
    if progress.is_file():
        for line in progress.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            if item["event"] == "heartbeat":
                continue
            events.append([item["event"], item["chunk_index"], item["actual"], item["terminal_status"]])
    return {
        "srt": (output_dir / f"{transcript_name}.srt").read_bytes().decode("utf-8"),
        "text": (output_dir / f"{transcript_name}.txt").read_bytes().decode("utf-8"),
        "review": (output_dir / f"{transcript_name}_review.md").read_bytes().decode("utf-8"),
        "json": payload,
        "chunks": chunks,
        "progress_events": events,
    }


SCENARIOS: dict[str, dict[str, Any]] = {
    # Two chunks, word timestamps and glossary prompt on CPU.
    "cpu_two_chunks_words": {
        "audio_seconds": 90.0,
        "factory": {},
        "kwargs": {
            "model_name": "small",
            "fallback_models": ["base"],
            "device": "cpu",
            "compute_type": "int8_float16",
            "chunk_seconds": 60,
            "word_timestamps": True,
            "glossary": ["고유명사", "VEA"],
        },
    },
    # CUDA: the primary model fails to load, the fallback model then runs out
    # of memory during inference on every CUDA compute type, and the CPU
    # fallback finishes. Exercises the whole fallback order.
    "cuda_fallback_to_cpu": {
        "audio_seconds": 70.0,
        "factory": {
            "fail_load": [("large-v3", "cuda", None)],
            "fail_transcribe": [(None, "cuda", None)],
            "with_words": False,
        },
        "kwargs": {
            "model_name": "large-v3",
            "fallback_models": ["medium"],
            "device": "cuda",
            "compute_type": "int8_float16",
            "chunk_seconds": 60,
            "cpu_fallback": True,
        },
    },
    # One chunk exactly: chunk_seconds longer than the audio.
    "single_chunk": {
        "audio_seconds": 2.0,
        "factory": {"with_words": False},
        "kwargs": {
            "model_name": "small",
            "fallback_models": ["base"],
            "device": "cpu",
            "compute_type": "int8",
            "chunk_seconds": 600,
        },
    },
}


def run_scenario(tmp_path: Path, monkeypatch: Any, name: str, transcribe: Any, **extra: Any) -> tuple[Any, Any, Path]:
    """Run one golden scenario and return ``(result, factory, project)``."""
    scenario = SCENARIOS[name]
    project = tmp_path / "project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", scenario["audio_seconds"])
    register_default_roughcut(project)
    factory = FakeWhisperFactory(**scenario["factory"]).install(monkeypatch)
    kwargs = dict(scenario["kwargs"])
    kwargs.update(extra)
    glossary = kwargs.pop("glossary", None)
    if glossary:
        glossary_path = tmp_path / "glossary.txt"
        glossary_path.write_text("\n".join(glossary) + "\n", encoding="utf-8")
        kwargs["glossary_file"] = glossary_path
    result = transcribe(project, allow_non_windows=True, **kwargs)
    return result, factory, project
