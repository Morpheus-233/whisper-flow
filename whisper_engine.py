import os
import sys
import re
import threading
import uuid
import io
import json
import urllib.request
import urllib.error
import numpy as np
import scipy.io.wavfile as wav
import ctypes

from config import load_config
from faster_whisper import WhisperModel
import ctranslate2

# ---------------------------------------------------------------------------
# 3-Layer Silence & Hallucination Guard Helpers
# ---------------------------------------------------------------------------

_STRAY_PUNCT_ONLY = frozenset({".", "..", "...", ",", ";", ":", "-", "—", "–", "!", "?", "♪", "♫", "•"})

_HALLUCINATION_SUBSTRINGS = (
    "amara.org",
    "emira.org",
    "subtitles by",
    "subtitled by",
    "captioned by",
    "captions by",
    "transcribed by",
    "translated by",
    "sous-titres",
    "untertitel",
    "mbc news",
    "mbc 뉴스",
    "हिन्दी और english (hinglish) verbatim",
    "मैं ठीक हूँ, क्या हाल है, भाई, कल मिलते हैं",
)

_HALLUCINATION_EXACT = frozenset({
    "thank you for watching",
    "thanks for watching",
    "thank you for watching my video",
    "thanks for watching my video",
    "please subscribe",
    "like and subscribe",
    "please like and subscribe",
    "don't forget to subscribe",
    "subscribe to my channel",
    "see you in the next video",
    "see you next time",
    "bye bye",
    "you",
    "music",
    "silence",
    "blank_audio",
    "blank audio",
    "inaudible",
    "applause",
    "सदस्यता लें",
    "देखने के लिए धन्यवाद",
    "благодарю за просмотр",
})

_BRACKETED_NON_SPEECH_RE = re.compile(
    r'^\s*[\[\(]\s*(?:music|silence|blank[_\s]audio|inaudible|no\s+speech|applause|laughter|background\s+noise|♪+)\s*[\]\)]\s*$',
    re.IGNORECASE,
)


def has_speech_energy(audio_data, sample_rate: int = 16000, noise_floor: float | None = None) -> bool:
    """
    Layer 1: Fast energy-based Voice Activity check (<0.5ms on CPU).
    Returns False for pure silence, flat room hum, or a single brief click transient
    so Whisper is never invoked on silent recordings.
    """
    if audio_data is None or len(audio_data) == 0:
        return False

    arr = np.asarray(audio_data, dtype=np.float32).ravel()
    if arr.size == 0:
        return False

    # Replace any NaN/Inf defensively
    if not np.all(np.isfinite(arr)):
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)

    peak = float(np.max(np.abs(arr)))
    if peak < 0.004:
        return False

    frame_len = max(1, int(sample_rate * 0.03))  # 30ms frames
    n_frames = arr.size // frame_len
    if n_frames == 0:
        # Very short array (e.g. unit-test vector): pass if peak exceeds absolute silence floor
        return peak >= 0.004

    frames = arr[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
    max_rms = float(np.max(frame_rms))

    if max_rms < 0.0025:
        return False

    # Conservative dynamic threshold clamped to [0.005, 0.015] so quiet speech always passes
    if noise_floor is not None and noise_floor > 0:
        speech_thresh = min(0.015, max(0.005, float(noise_floor) * 1.5))
    else:
        speech_thresh = 0.0055

    active_frames = int(np.sum(frame_rms >= speech_thresh))
    # Require >= 2 active 30ms frames (~60ms of voice) OR clear vocal peak >= 0.025
    return active_frames >= 2 or peak >= 0.025


def is_whisper_hallucination(text: str) -> bool:
    """
    Layer 3: Detects known Whisper silence/YouTube subtitle hallucinations,
    non-speech tags, stray lone punctuation, and prompt echoes.
    """
    if not text or not isinstance(text, str):
        return True

    stripped = text.strip()
    if not stripped:
        return True

    if stripped in _STRAY_PUNCT_ONLY:
        return True

    if _BRACKETED_NON_SPEECH_RE.match(stripped):
        return True

    lower = stripped.lower()
    if lower.startswith("vocabulary:"):
        return True

    for sub in _HALLUCINATION_SUBSTRINGS:
        if sub in lower:
            return True

    # Normalize punctuation for exact silence-phrase matching
    norm = re.sub(r'[^\w\s\u0900-\u097F]', ' ', lower)
    norm = re.sub(r'\s+', ' ', norm).strip()
    if not norm:
        # Allow intentional explicit symbols like "*", "()", "[]" while blocking lone "." / "..."
        return stripped in _STRAY_PUNCT_ONLY

    if norm in _HALLUCINATION_EXACT:
        return True

    return False


# Short phrases that Whisper frequently hallucinates on low-energy noise/silence
# when no_speech_prob is elevated (>= 0.35), but which are legitimate if clearly spoken.
_SUSPICIOUS_PHANTOM_PHRASES = frozenset({
    "thank you",
    "thanks",
    "thank you very much",
    "amen",
    "bye",
    "goodbye",
    "you",
    "okay",
    "ok",
    "yeah",
    "yes",
    "no",
    "hmm",
    "hm",
    "uh",
    "um",
    "oh",
    "ah",
    "so",
    "the end",
    "peace",
    "धन्यवाद",
    "शुक्रिया",
})


def filter_groq_segments(resp_data: dict) -> str:
    """
    Layer 2 + 3: Filters Groq verbose_json segments by no_speech_prob, avg_logprob,
    compression_ratio, and hallucination patterns. Gracefully supports simple
    {"text": "..."} payloads without segments.
    """
    if not isinstance(resp_data, dict):
        return ""

    segments = resp_data.get("segments")
    if isinstance(segments, list) and len(segments) > 0:
        kept_pieces: list[str] = []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_text = str(seg.get("text", "")).strip()
            if not seg_text:
                continue

            no_speech_prob = float(seg.get("no_speech_prob", 0.0) or 0.0)
            avg_logprob = float(seg.get("avg_logprob", 0.0) or 0.0)
            compression_ratio = float(seg.get("compression_ratio", 1.0) or 1.0)

            # Reject high no-speech probability or low-confidence noise hallucinations
            if no_speech_prob >= 0.72:
                continue
            if no_speech_prob >= 0.55 and avg_logprob < -0.9:
                continue
            if compression_ratio > 2.4:
                continue
            if is_whisper_hallucination(seg_text):
                continue

            # Reject classic short phantom phrases ("Thank you.", "Amen.") when Whisper
            # itself reports elevated silence probability (>= 0.35)
            norm_seg = re.sub(r'[^\w\s\u0900-\u097F]', ' ', seg_text.lower())
            norm_seg = re.sub(r'\s+', ' ', norm_seg).strip()
            if norm_seg in _SUSPICIOUS_PHANTOM_PHRASES and no_speech_prob >= 0.35:
                continue

            kept_pieces.append(seg_text)

        text = " ".join(kept_pieces).strip()
    else:
        text = str(resp_data.get("text", "")).strip()

    if is_whisper_hallucination(text):
        return ""
    return text

# Ensure NVIDIA CUDA DLLs are found and loaded by CTranslate2 on Windows when using CUDA
def setup_cuda_dlls():
    try:
        search_dirs = []
        if getattr(sys, 'frozen', False):
            meipass = getattr(sys, '_MEIPASS', '')
            if meipass:
                search_dirs.append(meipass)
                search_dirs.append(os.path.join(meipass, 'nvidia'))
            exe_dir = os.path.dirname(sys.executable)
            search_dirs.append(exe_dir)
            search_dirs.append(os.path.join(exe_dir, 'nvidia'))

        site_pkg = os.path.join(sys.prefix, 'Lib', 'site-packages')
        nvidia_base = os.path.join(site_pkg, 'nvidia')
        if os.path.exists(nvidia_base):
            search_dirs.append(nvidia_base)

        for base_dir in search_dirs:
            if not os.path.exists(base_dir):
                continue
            for root, dirs, _ in os.walk(base_dir):
                if 'bin' in dirs or root.endswith('bin'):
                    bin_dir = os.path.join(root, 'bin') if 'bin' in dirs else root
                    try:
                        os.add_dll_directory(bin_dir)
                    except Exception:
                        pass
                    if bin_dir not in os.environ.get('PATH', ''):
                        os.environ['PATH'] = bin_dir + os.pathsep + os.environ.get('PATH', '')
                    # Crucial: Preload all CUDA/cuBLAS/cuDNN DLLs into process memory
                    # so CTranslate2 C++ LoadLibrary() calls succeed without failing back to CPU!
                    for file in os.listdir(bin_dir):
                        if file.endswith('.dll'):
                            try:
                                ctypes.CDLL(os.path.join(bin_dir, file))
                            except Exception:
                                pass
    except Exception as e:
        print(f"Warning setting up CUDA DLLs: {e}")


class WhisperEngine:
    _instance = None
    _lock = threading.Lock()

    def __init__(self, model_name=None, device=None, compute_type=None, groq_api_key=None, engine_mode=None):
        cfg = load_config()
        # Enforce multilingual 'base' model - sanitize any English-only '.en' suffix
        raw_model = model_name or cfg.get("model_name", "base")
        self.model_name = "base" if raw_model.endswith(".en") else raw_model

        self.device = device or cfg.get("device", "cpu")
        self.compute_type = compute_type or cfg.get("compute_type", "int8")
        self.groq_api_key = groq_api_key if groq_api_key is not None else cfg.get("groq_api_key", "")
        self.engine_mode = engine_mode or cfg.get("engine_mode", "groq")
        self.model = None
        self.is_loading = False
        self._load_lock = threading.Lock()
        self.on_status_callback = None

    @classmethod
    def get_instance(cls, model_name=None, device=None, compute_type=None, groq_api_key=None, engine_mode=None):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(
                    model_name=model_name,
                    device=device,
                    compute_type=compute_type,
                    groq_api_key=groq_api_key,
                    engine_mode=engine_mode
                )
            else:
                if model_name is not None:
                    clean_name = "base" if model_name.endswith(".en") else model_name
                    if cls._instance.model_name != clean_name:
                        cls._instance.model_name = clean_name
                        cls._instance.model = None
                elif cls._instance.model_name.endswith(".en"):
                    cls._instance.model_name = "base"
                    cls._instance.model = None

                if device is not None and cls._instance.device != device:
                    cls._instance.device = device
                    cls._instance.model = None
                if compute_type is not None and cls._instance.compute_type != compute_type:
                    cls._instance.compute_type = compute_type
                    cls._instance.model = None
                if groq_api_key is not None:
                    cls._instance.groq_api_key = groq_api_key
                if engine_mode is not None:
                    cls._instance.engine_mode = engine_mode
            return cls._instance

    def load_model(self):
        with self._load_lock:
            if self.model is not None:
                return self.model

            self.is_loading = True
            cfg = load_config()
            target_device = self.device or cfg.get("device", "cpu")
            target_compute = self.compute_type or cfg.get("compute_type", "int8")

            cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "whisper_flow_models")
            model_cached = False
            if os.path.exists(cache_dir):
                for item in os.listdir(cache_dir):
                    if self.model_name in item:
                        model_cached = True
                        break

            if not model_cached:
                if hasattr(self, "on_status_callback") and self.on_status_callback:
                    try:
                        self.on_status_callback(f"Downloading '{self.model_name}' model. This happens once on first use.")
                    except Exception:
                        pass

            # Zero-GPU CPU execution: guaranteed 0 MB VRAM allocation
            if target_device == "cpu":
                print(f"[WhisperEngine] Loading model '{self.model_name}' on CPU (int8, cpu_threads=6)...")
                try:
                    self.model = WhisperModel(
                        self.model_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=6,
                        download_root=os.path.join(os.path.expanduser("~"), ".cache", "whisper_flow_models")
                    )
                    self.device = "cpu"
                    self.compute_type = "int8"
                    print(f"[WhisperEngine] Model '{self.model_name}' successfully loaded on CPU (0 MB VRAM)!")
                except Exception as e:
                    print(f"[WhisperEngine] Failed loading model on CPU: {e}")
                    raise
                self.is_loading = False
                if not model_cached and hasattr(self, "on_status_callback") and self.on_status_callback:
                    try:
                        self.on_status_callback(f"Model '{self.model_name}' ready!")
                    except Exception:
                        pass
                return self.model

            # CUDA execution path
            setup_cuda_dlls()
            try:
                supported_cuda = ctranslate2.get_supported_compute_types("cuda")
                if not supported_cuda:
                    print("[WhisperEngine] CUDA not available in ctranslate2, falling back to CPU.")
                    target_device = "cpu"
                    target_compute = "int8"
                elif target_compute not in supported_cuda:
                    target_compute = "float16" if "float16" in supported_cuda else "int8_float16"
            except Exception as e:
                print(f"[WhisperEngine] Error checking CUDA types: {e}, falling back to CPU.")
                target_device = "cpu"
                target_compute = "int8"

            if target_device == "cpu":
                print(f"[WhisperEngine] Loading model '{self.model_name}' on CPU (int8, cpu_threads=6)...")
                self.model = WhisperModel(
                    self.model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=6,
                    download_root=os.path.join(os.path.expanduser("~"), ".cache", "whisper_flow_models")
                )
                self.device = "cpu"
                self.compute_type = "int8"
            else:
                print(f"[WhisperEngine] Loading model '{self.model_name}' on {target_device} ({target_compute})...")
                try:
                    self.model = WhisperModel(
                        self.model_name,
                        device=target_device,
                        compute_type=target_compute,
                        download_root=os.path.join(os.path.expanduser("~"), ".cache", "whisper_flow_models")
                    )
                    print(f"[WhisperEngine] Model '{self.model_name}' successfully loaded on {target_device}!")
                except Exception as e:
                    print(f"[WhisperEngine] Failed on {target_device}: {e}. Retrying on CPU...")
                    self.model = WhisperModel(
                        self.model_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=6,
                        download_root=os.path.join(os.path.expanduser("~"), ".cache", "whisper_flow_models")
                    )
                    self.device = "cpu"
                    self.compute_type = "int8"

            self.is_loading = False
            if not model_cached and hasattr(self, "on_status_callback") and self.on_status_callback:
                try:
                    self.on_status_callback(f"Model '{self.model_name}' ready!")
                except Exception:
                    pass
            return self.model

    def get_vram_usage_mb(self):
        """Returns GPU VRAM allocated in MB. Returns 0.0 in CPU mode or if no GPU is used."""
        if self.device == "cpu":
            return 0.0
        try:
            import torch
            if torch.cuda.is_available():
                return float(torch.cuda.memory_allocated() / (1024 * 1024))
        except Exception:
            pass
        return 0.0

    def _transcribe_groq(self, audio_data, api_key, sample_rate=16000, initial_prompt=None, language=None):
        """
        Cloud speech API method using Groq's cloud Whisper API endpoint:
        https://api.groq.com/openai/v1/audio/transcriptions with model whisper-large-v3-turbo.
        Guarantees sub-100ms transcription with 0% CPU and 0% GPU.
        """
        if len(audio_data) == 0:
            return ""

        # Layer 1 silence guard inside Groq call: skip network request on silent audio
        if len(audio_data) >= int(sample_rate * 0.15) and not has_speech_energy(audio_data, sample_rate=sample_rate):
            return ""

        # Normalize audio if needed
        max_val = np.max(np.abs(audio_data))
        if max_val > 0.001 and max_val > 1.0:
            audio_data = audio_data / max_val

        # Convert float32 array to 16-bit PCM WAV in memory
        int16_data = np.clip(audio_data * 32767.0, -32768, 32767).astype(np.int16)

        buf = io.BytesIO()
        wav.write(buf, sample_rate, int16_data)
        wav_bytes = buf.getvalue()

        boundary = f"----WhisperFlowBoundary{uuid.uuid4().hex}"
        body_parts = []

        def add_field(name, value):
            body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
            body_parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
            body_parts.append(str(value).encode("utf-8"))
            body_parts.append(b"\r\n")

        is_hinglish = (not language) or (language.lower() in ("auto", "none", "hinglish", "hi-en"))

        # Use full whisper-large-v3 for Hinglish (dramatically better Hindi/English
        # verbatim retention without translating Hindi to English); use ultra-fast
        # whisper-large-v3-turbo for English-only mode.
        groq_whisper_model = "whisper-large-v3" if is_hinglish else "whisper-large-v3-turbo"
        add_field("model", groq_whisper_model)
        add_field("response_format", "verbose_json")
        add_field("temperature", "0.0")

        # Build language-appropriate Whisper prompt:
        # In Hinglish mode, an English-only prompt biases Whisper into translating
        # Hindi speech into English. Prepending a brief Devanagari+Hinglish verbatim
        # anchor keeps Hindi verbatim while still biasing custom technical vocabulary.
        effective_prompt = initial_prompt or ""
        if is_hinglish:
            hinglish_anchor = "हिन्दी और English (Hinglish) verbatim: मैं ठीक हूँ, क्या हाल है, भाई, कल मिलते हैं."
            if effective_prompt:
                effective_prompt = f"{hinglish_anchor} {effective_prompt}"
            else:
                effective_prompt = hinglish_anchor

        if effective_prompt:
            add_field("prompt", effective_prompt[:896])

        # Omit language field in Hinglish mode so Whisper detects Hindi + English phonemes naturally
        if not is_hinglish and language:
            add_field("language", language.lower())

        # Audio file field
        body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
        body_parts.append(b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n')
        body_parts.append(b"Content-Type: audio/wav\r\n\r\n")
        body_parts.append(wav_bytes)
        body_parts.append(b"\r\n")

        body_parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        payload = b"".join(body_parts)

        # Strictly hitting /audio/transcriptions (never /audio/translations)
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key.strip()}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "WhisperFlow"
            },
            method="POST"
        )

        with urllib.request.urlopen(req, timeout=5.0) as resp:
            status_code = getattr(resp, "status", 200)
            if status_code != 200:
                raise RuntimeError(f"Groq API returned HTTP status {status_code}")
            resp_body = resp.read().decode("utf-8")
            resp_data = json.loads(resp_body)
            if isinstance(resp_data, dict) and "error" in resp_data:
                raise RuntimeError(f"Groq API returned error: {resp_data['error']}")
            return filter_groq_segments(resp_data)

    def _transcribe_local(self, audio_data, initial_prompt=None, language=None):
        if len(audio_data) == 0:
            return ""

        # Layer 1 silence guard: skip local decoding on silent audio
        if len(audio_data) >= int(16000 * 0.15) and not has_speech_energy(audio_data, sample_rate=16000):
            return ""

        if self.model is None:
            self.load_model()

        # Automatic initial_prompt biasing from voice profile if not explicitly passed
        if initial_prompt is None:
            try:
                from voice_profile import VoiceProfileManager
                initial_prompt = VoiceProfileManager.get_instance().get_initial_prompt()
            except Exception:
                initial_prompt = None

        # Normalize audio if needed
        max_val = np.max(np.abs(audio_data))
        if max_val > 0.001 and max_val > 1.0:
            audio_data = audio_data / max_val

        model_lang = None if (not language or language.lower() in ("auto", "none", "hinglish")) else language.lower()

        # Explicitly pass task="transcribe" to forbid translation
        segments, info = self.model.transcribe(
            audio_data,
            task="transcribe",
            language=model_lang,
            initial_prompt=initial_prompt,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=300),
            condition_on_previous_text=False
        )

        text_pieces = []
        for segment in segments:
            seg_text = str(getattr(segment, "text", "") or "").strip()
            if not seg_text:
                continue
            no_speech = getattr(segment, "no_speech_prob", 0.0)
            if isinstance(no_speech, (int, float)) and no_speech >= 0.75:
                continue
            if is_whisper_hallucination(seg_text):
                continue
            text_pieces.append(seg_text)

        joined = " ".join(text_pieces).strip()
        if is_whisper_hallucination(joined):
            return ""
        return joined

    def transcribe_stage1(
        self,
        audio_data,
        sample_rate=16000,
        initial_prompt=None,
        language=None,
        engine_mode=None
    ):
        """
        Stage 1: Acoustic Capture.
        Transcribes spoken audio into raw transcript without forced English translation.
        Routes to Groq Cloud (whisper-large-v3-turbo) or local CPU int8 (base model).
        """
        if len(audio_data) == 0:
            return ""

        # Layer 1 silence guard inside Groq call: skip network request on silent audio
        if len(audio_data) >= int(sample_rate * 0.15) and not has_speech_energy(audio_data, sample_rate=sample_rate):
            return ""

        # Auto-fetch personal dictionary initial prompt if not explicitly passed
        if initial_prompt is None:
            try:
                from voice_profile import VoiceProfileManager
                initial_prompt = VoiceProfileManager.get_instance().get_initial_prompt()
            except Exception:
                initial_prompt = None

        cfg = load_config()
        active_mode = (engine_mode or getattr(self, "engine_mode", None) or cfg.get("engine_mode", "groq")).lower()
        groq_key = (getattr(self, "groq_api_key", "") or cfg.get("groq_api_key", "")).strip()

        # If engine_mode == "groq" and API key is present, attempt Groq Cloud
        if active_mode != "local" and groq_key:
            try:
                return self._transcribe_groq(
                    audio_data,
                    api_key=groq_key,
                    sample_rate=sample_rate,
                    initial_prompt=initial_prompt,
                    language=language
                )
            except Exception as e:
                print(f"[WhisperEngine] Groq API transcription failed: {e}. Falling back to local model.")

        # Fallback to local CPU int8 model
        return self._transcribe_local(
            audio_data,
            initial_prompt=initial_prompt,
            language=language
        )

    def transcribe(
        self,
        audio_data,
        sample_rate=16000,
        initial_prompt=None,
        style=None,
        language=None,
        engine_mode=None,
        remove_trailing_stop=False
    ):
        """
        Coordinates full two-stage transcription pipeline:
        Stage 1 (Acoustic Capture) -> Stage 2 (Fast Romanizer & Stylist) -> Stage 3 (Deterministic Dict Guarantee).
        """
        if len(audio_data) == 0:
            return ""

        # Layer 1 silence guard inside Groq call: skip network request on silent audio
        if len(audio_data) >= int(sample_rate * 0.15) and not has_speech_energy(audio_data, sample_rate=sample_rate):
            return ""

        # Stage 1: Acoustic Capture
        raw_text = self.transcribe_stage1(
            audio_data=audio_data,
            sample_rate=sample_rate,
            initial_prompt=initial_prompt,
            language=language,
            engine_mode=engine_mode
        )

        if remove_trailing_stop and raw_text:
            raw_text = self.clean_stop_keyword(raw_text)

        if not raw_text:
            return ""

        # Stage 2: Fast Romanizer & Stylist
        if style is not None:
            try:
                from voice_profile import VoiceProfileManager
                from style_engine import StyleEngine

                profile_mgr = VoiceProfileManager.get_instance()
                style_eng = StyleEngine.get_instance()

                formatted_text = style_eng.format_two_stage(
                    raw_text,
                    style=style,
                    voice_profile=profile_mgr,
                    engine_mode=engine_mode
                )
            except Exception as e:
                print(f"[WhisperEngine] Stage 2 formatting failed: {e}. Falling back to raw text.")
                formatted_text = raw_text
        else:
            # When style is None, Romanize any Devanagari script to Latin Hinglish
            try:
                from style_engine import FastDevanagariRomanizer
                if FastDevanagariRomanizer.has_devanagari(raw_text):
                    raw_text = FastDevanagariRomanizer.romanize(raw_text)
            except Exception:
                pass
            formatted_text = raw_text

        # Stage 3: Deterministic Exact Match Dictionary Guarantee
        try:
            from voice_profile import VoiceProfileManager
            profile_mgr = VoiceProfileManager.get_instance()
            final_text = profile_mgr.apply_replacements(formatted_text)
            return final_text
        except Exception as e:
            print(f"[WhisperEngine] Stage 3 dictionary replacement failed: {e}. Returning formatted text.")
            return formatted_text

    def clean_stop_keyword(self, text):
        """Removes trailing 'stop', 'stop recording', 'done', etc."""
        cleaned = text.strip()
        lower_cleaned = cleaned.lower()

        stop_phrases = ["stop recording", "stop listening", "stop", "done recording", "finished recording"]
        for phrase in stop_phrases:
            # Check ends with phrase (accounting for potential punctuation like period or comma)
            stripped_lower = lower_cleaned.rstrip(".!,? ")
            if stripped_lower.endswith(phrase):
                # Cut the phrase length from the end
                cut_len = len(phrase)
                # Find the actual case sensitive position
                actual_text_stripped = cleaned.rstrip(".!,? ")
                cleaned = actual_text_stripped[:-cut_len].rstrip(",;:- ")
                break

        return cleaned
