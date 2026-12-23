"""视频字幕提取：本地 faster-whisper + PyAV 解音频。

设计：

- **解码**不调 ffmpeg CLI：用 PyAV（faster-whisper 的依赖）把任意音视频文件
  解成 16k mono float32，避免依赖系统 ffmpeg，也绕开 faster-whisper 自带
  ``decode_audio`` 在 PyAV 19 上的参数兼容问题；
- **模型**进程内按 (model, device, compute_type) 缓存，避免每个任务重新加载；
- **提供方**通过 ``settings.viral_asr_provider`` 切换：默认 ``faster_whisper``；
  ``stub`` 给无模型环境（测试/演示）一个固定字幕，把链路跑通；
- 时间统一毫秒；文本按段返回 ``TranscriptSegment``，供结构分析和前端时间轴使用。
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import structlog

from xing.core.config import settings

log = structlog.get_logger(__name__)

SAMPLE_RATE = 16000


class ViralAsrError(RuntimeError):
    """字幕提取失败。``code`` 原样带给任务错误与 API 提示。"""

    def __init__(self, message: str, *, code: str = "VIRAL_ASR_FAILED") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    start_ms: int
    end_ms: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"start_ms": self.start_ms, "end_ms": self.end_ms, "text": self.text}


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    segments: list[TranscriptSegment]
    language: str | None
    duration_ms: int
    provider: str

    @property
    def text(self) -> str:
        return "\n".join(seg.text for seg in self.segments if seg.text.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "provider": self.provider,
            "duration_ms": self.duration_ms,
            "text": self.text,
            "segments": [seg.to_dict() for seg in self.segments],
        }


def compute_video_stats(result: TranscriptResult) -> dict[str, Any]:
    """由字幕算出的确定性视频统计（不花钱、可复现）。"""
    text = result.text
    chars = len("".join(text.split()))
    duration_s = max(result.duration_ms / 1000.0, 0.001)
    gaps = [
        max(0, nxt.start_ms - cur.end_ms)
        for cur, nxt in zip(result.segments, result.segments[1:], strict=False)
    ]
    first = result.segments[0].text.strip()[:120] if result.segments else ""
    return {
        "duration_ms": result.duration_ms,
        "duration_s": round(duration_s, 2),
        "segment_count": len(result.segments),
        "char_count": chars,
        "chars_per_second": round(chars / duration_s, 2),
        "longest_pause_ms": max(gaps) if gaps else 0,
        "first_sentence": first,
        "language": result.language,
        "provider": result.provider,
    }


def decode_audio_to_float32(path: str | Path, *, max_seconds: int = 0) -> tuple[Any, int]:
    """把音视频文件解成 16k mono float32 数组，返回 ``(audio, duration_ms)``。"""
    try:
        import av
        import numpy as np
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给可执行提示
        raise ViralAsrError(
            "未安装本地音视频解码依赖（av / numpy），请先 uv sync",
            code="VIRAL_ASR_UNAVAILABLE",
        ) from exc

    try:
        container = av.open(str(path), mode="r")
    except Exception as exc:  # noqa: BLE001
        raise ViralAsrError(f"无法打开音视频文件：{exc}", code="VIRAL_ASR_DECODE_FAILED") from exc

    chunks: list[Any] = []
    try:
        audio_streams = [stream for stream in container.streams if stream.type == "audio"]
        if not audio_streams:
            raise ViralAsrError("文件里没有音轨，无法提取字幕", code="VIRAL_ASR_NO_AUDIO")
        stream = audio_streams[0]
        resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            out = resampler.resample(frame)  # type: ignore[arg-type]
            if out is None:
                continue
            frames = out if isinstance(out, list) else [out]
            for item in frames:
                chunks.append(item.to_ndarray().reshape(-1))
    except ViralAsrError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ViralAsrError(f"音频解码失败：{exc}", code="VIRAL_ASR_DECODE_FAILED") from exc
    finally:
        container.close()

    if not chunks:
        raise ViralAsrError("音频解码为空", code="VIRAL_ASR_NO_AUDIO")
    audio = np.concatenate(chunks).astype(np.float32)
    if max_seconds and max_seconds > 0:
        audio = audio[: max_seconds * SAMPLE_RATE]
    duration_ms = int(round(len(audio) / SAMPLE_RATE * 1000))
    return audio, duration_ms


_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_MODEL_LOCK = threading.Lock()


def _apply_hf_env() -> None:
    """把 ``viral_asr_hf_endpoint`` 写进 huggingface_hub 认的环境变量。

    时机很关键：``huggingface_hub.constants`` 的 ``ENDPOINT`` / ``HF_URL_HOSTS`` /
    ``HF_HUB_DISABLE_XET`` 都是 **import 时** 从环境变量求值的模块常量，而
    ``faster_whisper.download_model`` 调 ``snapshot_download`` 时并不传 endpoint ——
    等 import 完再改 ``os.environ`` 是空转，模型仍然从 huggingface.co 拉。
    所以要在 ``faster_whisper`` / ``huggingface_hub`` 首次 import 之前调用。
    """

    endpoint = (settings.viral_asr_hf_endpoint or "").strip()
    if not endpoint:
        return
    os.environ.setdefault("HF_ENDPOINT", endpoint)
    # Xet CAS 只有官方 hub 提供；镜像站不支持，开着会卡死在 xet 下载上。
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")


def _sync_hf_constants() -> None:
    """兜底：huggingface_hub 若在本模块之前已被 import，同步它 import 时固化的常量。"""

    endpoint = (settings.viral_asr_hf_endpoint or "").strip()
    if not endpoint:
        return
    constants: Any = sys.modules.get("huggingface_hub.constants")
    if constants is None or getattr(constants, "ENDPOINT", endpoint) == endpoint:
        return
    constants.ENDPOINT = endpoint
    if hasattr(constants, "HUGGINGFACE_CO_URL_TEMPLATE"):
        constants.HUGGINGFACE_CO_URL_TEMPLATE = (
            endpoint + "/{repo_id}/resolve/{revision}/{filename}"
        )
    if hasattr(constants, "HF_URL_HOSTS"):
        host = urlsplit(endpoint).hostname
        if host:
            constants.HF_URL_HOSTS = frozenset({*constants.HF_URL_HOSTS, host.lower()})
    if hasattr(constants, "HF_HUB_DISABLE_XET"):
        constants.HF_HUB_DISABLE_XET = True


# worker 启动导入 handler 时会先 import 本模块 —— 赶在任何 huggingface_hub
# import 之前把镜像地址写进环境变量（否则配置形同虚设）。
_apply_hf_env()


def _load_whisper_model() -> Any:
    _apply_hf_env()
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ViralAsrError(
            "未安装 faster-whisper：请在 worker 环境执行 uv sync（或 uv add faster-whisper）",
            code="VIRAL_ASR_UNAVAILABLE",
        ) from exc

    _sync_hf_constants()

    key = (settings.viral_asr_model, settings.viral_asr_device, settings.viral_asr_compute_type)
    with _MODEL_LOCK:
        model = _MODEL_CACHE.get(key)
        if model is None:
            try:
                model = WhisperModel(
                    settings.viral_asr_model,
                    device=settings.viral_asr_device,
                    compute_type=settings.viral_asr_compute_type,
                )
            except Exception as exc:  # noqa: BLE001
                raise ViralAsrError(
                    f"加载语音识别模型失败（{settings.viral_asr_model}）：{exc}",
                    code="VIRAL_ASR_MODEL_FAILED",
                ) from exc
            _MODEL_CACHE[key] = model
    return model


def _stub_transcript() -> TranscriptResult:
    """无模型环境（测试/演示）下的固定字幕，只用于把链路跑通。"""
    segments = [
        TranscriptSegment(0, 2500, "你收藏了几百个方法，为什么一个都没用上？"),
        TranscriptSegment(2500, 7000, "不是因为方法不好，而是收藏让你误以为自己在进步。"),
        TranscriptSegment(7000, 12000, "真正的改变，从删掉三个用不上的方法开始。"),
    ]
    return TranscriptResult(segments=segments, language="zh", duration_ms=12000, provider="stub")


def transcribe_file(path: str | Path, *, language: str | None = None) -> TranscriptResult:
    """同步提取字幕（在 worker 里用 ``transcribe_video_file`` 放到线程中跑）。"""
    provider = (settings.viral_asr_provider or "faster_whisper").strip().lower()
    if provider == "stub":
        return _stub_transcript()
    if provider != "faster_whisper":
        raise ViralAsrError(f"不支持的 ASR 提供方：{provider}", code="VIRAL_ASR_UNAVAILABLE")

    audio, duration_ms = decode_audio_to_float32(path, max_seconds=settings.viral_video_max_seconds)
    model = _load_whisper_model()
    lang = (language or settings.viral_asr_language or "auto").strip()
    kwargs: dict[str, Any] = {"vad_filter": True, "beam_size": 5}
    if lang and lang.lower() != "auto":
        kwargs["language"] = lang

    try:
        raw_segments, info = model.transcribe(audio, **kwargs)
        segments: list[TranscriptSegment] = []
        for seg in raw_segments:
            text = (seg.text or "").strip()
            if not text:
                continue
            segments.append(
                TranscriptSegment(
                    start_ms=int(round(seg.start * 1000)),
                    end_ms=int(round(seg.end * 1000)),
                    text=text,
                )
            )
    except ViralAsrError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ViralAsrError(f"语音识别失败：{exc}", code="VIRAL_ASR_FAILED") from exc

    if not segments:
        raise ViralAsrError(
            "没有识别到语音内容（可能是纯音乐或无人声视频），请手动粘贴文案",
            code="VIRAL_ASR_EMPTY",
        )
    detected = getattr(info, "language", None) or None
    return TranscriptResult(
        segments=segments,
        language=str(detected) if detected else None,
        duration_ms=duration_ms,
        provider="faster_whisper",
    )


async def transcribe_video_file(path: str | Path) -> TranscriptResult:
    """在线程池中跑同步 ASR，避免阻塞 worker 事件循环。"""
    return await asyncio.to_thread(transcribe_file, path)


__all__ = [
    "SAMPLE_RATE",
    "TranscriptResult",
    "TranscriptSegment",
    "ViralAsrError",
    "compute_video_stats",
    "decode_audio_to_float32",
    "transcribe_file",
    "transcribe_video_file",
]
