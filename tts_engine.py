import os
import re
import sys
import time
import asyncio
import threading
import subprocess
import concurrent.futures
from pathlib import Path
from typing import Optional, Dict, List, Tuple

import edge_tts
from video_engine import get_ffmpeg_path

# Global threading lock to prevent concurrent WebSocket collisions
# on Streamlit Cloud / datacenter IPs (prevents 403 Forbidden rate limits)
_tts_lock = threading.Lock()

VOICE_CATALOG = {
    # 🚩 Marathi Voices (Ultra-Realistic Human Narrators)
    "mr-IN-ManoharNeural": "🚩 Manohar (Marathi Male - Deep & Realistic Storyteller)",
    "mr-IN-AarohiNeural": "🚩 Aarohi (Marathi Female - Natural & Clear Narration)",

    # 🇮🇳 Hindi & Hinglish Voices (Ultra-Realistic Human Narrators)
    "hi-IN-MadhurNeural": "🇮🇳 Madhur (Hindi Male - Deep & Cinematic Storyteller)",
    "hi-IN-SwaraNeural": "🇮🇳 Swara (Hindi Female - Expressive & Clear Narration)",
    "en-IN-PrabhatNeural": "🇮🇳 Prabhat (Hinglish Male - Modern YouTube Creator)",
    "en-IN-NeerjaExpressiveNeural": "🇮🇳 Neerja (Hinglish Female - Ultra Expressive)",

    # 🇺🇸 & 🇬🇧 English Global Voices (Verified Natural Storytelling Models)
    "en-US-SteffanNeural": "🇺🇸 Steffan (Warm Human Documentary Narrator)",
    "en-US-RogerNeural": "🇺🇸 Roger (Deep Resonant Storyteller Male)",
    "en-US-ChristopherNeural": "🇺🇸 Christopher (Mystery & Suspense Male)",
    "en-US-EricNeural": "🇺🇸 Eric (Calm Authoritative Documentary Male)",
    "en-GB-RyanNeural": "🇬🇧 Ryan (BBC-Style British Documentary Male)",
    "en-US-JennyNeural": "🇺🇸 Jenny (Natural Crisp Female - Clean Narration)",
    "en-US-AriaNeural": "🇺🇸 Aria (Studio Female - Expressive)",
    "en-US-GuyNeural": "🇺🇸 Guy (Conversational Male - Modern Creator)",

    # 💎 Ultra-Realistic Human AI Studio (Optional Paid API Key Required)
    "elevenlabs_adam": "💎 ElevenLabs Adam (Requires ElevenLabs Key)",
    "elevenlabs_rachel": "💎 ElevenLabs Rachel (Requires ElevenLabs Key)",
    "openai_onyx": "💎 OpenAI Onyx (Requires OpenAI Key)",
    "openai_echo": "💎 OpenAI Echo (Requires OpenAI Key)",
    "openai_nova": "💎 OpenAI Nova (Requires OpenAI Key)"
}

DEFAULT_VOICE = "mr-IN-ManoharNeural"

DEFAULT_ELEVENLABS_KEY = os.environ.get("ELEVENLABS_API_KEY", "")
DEFAULT_OPENAI_KEY = os.environ.get("OPENAI_API_KEY", "")

def format_speech_cadence(text: str) -> str:
    """
    Cleans text and adds natural punctuation breath pauses so speech has human rhythm
    and conversational intervals, avoiding flat breathless AI delivery.
    """
    if not text:
        return ""
    t = text.strip()
    # Normalize dashes, semicolons, and colons to natural pause commas
    t = re.sub(r'[\s]*[–—:;][\s]*', ', ', t)
    # Add natural micro-breath pause before turning clauses when missing punctuation
    t = re.sub(r'(?<![,.;!?])\s+\b(however|meanwhile|suddenly|eventually|instead|although)\b', r', \1', t, flags=re.IGNORECASE)
    # Ensure commas have space after
    t = re.sub(r',([^\s])', r', \1', t)
    # Ensure ellipsis doesn't get jammed
    t = re.sub(r'\.{3,}', '... ', t)
    # Clean multiple spaces
    t = re.sub(r'\s+', ' ', t)
    return t.strip()


def _shift_rate(base_rate: str, delta_pct: int) -> str:
    """Safely shifts an Edge-TTS rate string like '+0%' or '+15%' by delta_pct."""
    try:
        cur = int(str(base_rate or "+0%").replace("%", "").strip())
    except Exception:
        cur = 0
    nxt = max(-35, min(60, cur + delta_pct))
    return f"+{nxt}%" if nxt >= 0 else f"{nxt}%"


def compute_beat_prosody(
    retention_beat: str = "",
    epistemic_tag: str = "",
    base_rate: str = "+0%",
) -> Tuple[str, str]:
    """
    Returns (rate_str, pitch_str) tuned to documentary narrative emotion so consecutive scenes
    carry human vocal variety instead of flat identical pitch/tempo.
    """
    beat = (retention_beat or "").lower()
    if beat == "hook":
        return _shift_rate(base_rate, 2), "+1Hz"
    if beat in ("twist", "escalation"):
        return _shift_rate(base_rate, -4), "-3Hz"
    if beat == "payoff":
        return _shift_rate(base_rate, -3), "-2Hz"
    if beat == "evidence" or epistemic_tag == "fact":
        return _shift_rate(base_rate, -2), "-2Hz"
    return _shift_rate(base_rate, -1), "-1Hz"

def estimate_speech_duration(text: str, speed: float = 1.0) -> float:
    """Estimates natural human speech duration based on word count with natural pacing (1.0x)."""
    if not text or not text.strip():
        return 2.5
    words = len(text.strip().split())
    eff_wps = 2.1 * max(0.5, speed)
    return round(max(1.8, (words / eff_wps) + (0.30 / speed)), 2)

def get_audio_duration(audio_path: Path) -> float:
    """Accurately calculates audio duration in seconds using FFmpeg probe."""
    try:
        ffmpeg = get_ffmpeg_path()
        r = subprocess.run(
            [ffmpeg, "-i", str(audio_path)],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            timeout=15
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:[.,]\d+)?)", r.stderr)
        if m:
            h = float(m.group(1))
            mn = float(m.group(2))
            s = float(m.group(3).replace(",", "."))
            return round(h * 3600 + mn * 60 + s, 2)
    except Exception as e:
        print(f"Error measuring audio duration: {e}")
    return 4.0

async def _synthesize_edge_tts(text: str, voice: str, output_path: Path, rate: str = "+0%", pitch: str = "+0Hz"):
    clean_pacing_text = format_speech_cadence(text)
    communicate = edge_tts.Communicate(text=clean_pacing_text, voice=voice, rate=rate, pitch=pitch)
    await communicate.save(str(output_path))


async def _synthesize_edge_tts_with_boundaries(
    text: str,
    voice: str,
    output_path: Path,
    rate: str = "+0%",
    pitch: str = "-1Hz",
) -> List[Tuple[float, float, str]]:
    """Streams combined paragraph narration and collects exact millisecond SentenceBoundary cues."""
    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        pitch=pitch,
        boundary="SentenceBoundary",
    )
    boundaries: List[Tuple[float, float, str]] = []
    audio_bytes = bytearray()
    async for chunk in communicate.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            audio_bytes.extend(chunk.get("data", b""))
        elif ctype == "SentenceBoundary":
            st_sec = float(chunk.get("offset", 0)) / 10_000_000.0
            dur_sec = float(chunk.get("duration", 0)) / 10_000_000.0
            boundaries.append((st_sec, dur_sec, str(chunk.get("text", ""))))
    if audio_bytes:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(audio_bytes)
    return boundaries

def _synthesize_elevenlabs(text: str, voice_key: str, output_path: Path, api_key: str = "") -> bool:
    """
    Synthesizes ultra-realistic human voiceover via ElevenLabs API.
    Zero robotic artifacts, realistic breathing, dynamic emotional inflections.
    """
    key = api_key.strip() or DEFAULT_ELEVENLABS_KEY
    if not key:
        return False
    try:
        import requests
        # Map preset keys to popular ElevenLabs voice IDs
        voice_id_map = {
            "elevenlabs_adam": "pNInz6obpgDQGcFmaJgB",     # Adam
            "elevenlabs_rachel": "21m00Tcm4TlvDq8ikWAM",   # Rachel
            "elevenlabs_antoni": "ErXwobaYiN019PkySvjV",   # Antoni
        }
        vid = voice_id_map.get(voice_key, "pNInz6obpgDQGcFmaJgB")
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"
        headers = {
            "xi-api-key": key,
            "Content-Type": "application/json"
        }
        body = {
            "text": format_speech_cadence(text),
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.50,
                "similarity_boost": 0.85,
                "style": 0.25,
                "use_speaker_boost": True
            }
        }
        r = requests.post(url, json=body, headers=headers, timeout=30)
        if r.status_code == 200 and len(r.content) > 1000:
            with open(output_path, "wb") as f:
                f.write(r.content)
            return True
        else:
            print(f"ElevenLabs TTS returned code {r.status_code}: {r.text[:150]}")
    except Exception as e:
        print(f"ElevenLabs synthesis error: {e}")
    return False

def _synthesize_openai_tts(text: str, voice_key: str, output_path: Path, api_key: str = "") -> bool:
    """
    Synthesizes studio-quality speech using OpenAI TTS HD engine.
    """
    key = api_key.strip() or DEFAULT_OPENAI_KEY
    if not key or not key.startswith("sk-"):
        return False
    try:
        import requests
        v_name = voice_key.replace("openai_", "").strip() or "onyx"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        }
        body = {
            "model": "tts-1-hd",
            "input": format_speech_cadence(text),
            "voice": v_name
        }
        r = requests.post("https://api.openai.com/v1/audio/speech", json=body, headers=headers, timeout=30)
        if r.status_code == 200 and len(r.content) > 1000:
            with open(output_path, "wb") as f:
                f.write(r.content)
            return True
        else:
            print(f"OpenAI TTS returned code {r.status_code}: {r.text[:150]}")
    except Exception as e:
        print(f"OpenAI TTS synthesis error: {e}")
    return False

def _run_in_worker_thread(async_func, *args, timeout: float = 25.0):
    """Executes an async function inside a fresh worker thread with its own isolated event loop and timeout."""
    def _worker():
        return asyncio.run(async_func(*args))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(_worker).result(timeout=timeout)

def _parse_rate_to_speed(rate: str) -> float:
    """Parses rate string like '+0%' to numeric speed multiplier 1.0."""
    try:
        if rate.startswith("+") and rate.endswith("%"):
            pct = float(rate.strip("+%"))
            return round(1.0 + (pct / 100.0), 2)
        elif rate.startswith("-") and rate.endswith("%"):
            pct = float(rate.strip("-%"))
            return round(max(0.5, 1.0 - (pct / 100.0)), 2)
    except Exception:
        pass
    return 1.0

def _synthesize_gtts_fallback(text: str, voice: str, output_path: Path, rate: str = "+0%") -> bool:
    """
    Bulletproof Google TTS (gTTS) fallback:
    - Never rate-limited on Streamlit Cloud or datacenter IPs.
    - Accurately switches between Marathi ('mr'), Hindi ('hi'), and English ('en').
    - Uses natural storytelling pace.
    """
    try:
        from gtts import gTTS
        clean_text = text.strip()
        if not clean_text:
            return False

        # Detect Marathi vs Hindi vs English
        has_devanagari = any('\u0900' <= ch <= '\u097f' for ch in clean_text)
        if "mr-IN" in voice:
            lang_code = "mr"
        elif "hi-IN" in voice or has_devanagari:
            lang_code = "hi"
        else:
            lang_code = "en"

        temp_raw = output_path.parent / f"_raw_gtts_{int(time.time()*1000)}.mp3"
        tts = gTTS(text=clean_text, lang=lang_code, slow=False)
        tts.save(str(temp_raw))

        if not temp_raw.exists() or temp_raw.stat().st_size < 200:
            return False

        # Apply speed adjustment if requested
        speed = _parse_rate_to_speed(rate)
        ffmpeg = get_ffmpeg_path()
        if abs(speed - 1.0) > 0.05:
            cmd = [
                ffmpeg, "-y",
                "-i", str(temp_raw),
                "-filter:a", f"atempo={speed}",
                "-c:a", "libmp3lame", "-q:a", "2",
                str(output_path)
            ]
            subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if temp_raw.exists():
                try:
                    temp_raw.unlink()
                except Exception:
                    pass
        else:
            if output_path.exists():
                output_path.unlink()
            temp_raw.rename(output_path)

        return output_path.exists() and output_path.stat().st_size > 500
    except Exception as e:
        print(f"gTTS fallback error: {e}")
        return False

def humanize_vocal_audio(audio_path: Path) -> bool:
    """
    Studio-Grade Vocal Humanizer & Broadcast Booth Mastering Chain:
    Transforms dry synthetic TTS into warm, natural microphone-recorded human storytelling:
    - Highpass at 85Hz: eliminates synthetic sub-rumble
    - Warm chest resonance at 180Hz (+2.0dB): natural human vocal body without boxiness
    - Gentle sibilance/buzz dip at 4200Hz (-1.6dB) & airy roll-off at 7200Hz (-1.2dB)
    - Smooth broadcast vocal compressor (attack 12ms, release 90ms) + anti-clipping limiter
    - Subtle studio-booth micro-room reflection (aecho 12ms @ 0.06): removes dry "AI vacuum" feel
    """
    if not audio_path.exists() or audio_path.stat().st_size < 500:
        return False
    try:
        ffmpeg = get_ffmpeg_path()
        temp_human = audio_path.parent / f"_human_{audio_path.name}"
        filter_chain = (
            "highpass=f=85,"
            "bass=g=2.0:f=180,"
            "equalizer=f=4200:t=q:w=1.5:g=-1.6,"
            "treble=g=-1.2:f=7200,"
            "acompressor=threshold=-20dB:ratio=2.2:attack=12:release=90:makeup=1.4,"
            "aecho=0.9:0.92:12:0.06,"
            "alimiter=limit=0.92"
        )
        cmd = [
            ffmpeg, "-y",
            "-i", str(audio_path),
            "-filter:a", filter_chain,
            "-c:a", "libmp3lame", "-q:a", "2",
            str(temp_human)
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        if r.returncode == 0 and temp_human.exists() and temp_human.stat().st_size > 500:
            temp_human.replace(audio_path)
            return True
    except Exception as e:
        print(f"Humanize audio error: {e}")
    return False

def _resolve_free_edge_fallback(clean_text: str, requested_voice: str) -> str:
    has_dev = any('\u0900' <= ch <= '\u097f' for ch in clean_text)
    if has_dev:
        return "mr-IN-ManoharNeural" if "mr-IN" in DEFAULT_VOICE else "hi-IN-MadhurNeural"
    return "en-US-SteffanNeural"


def synthesize_paragraph_story_voices(
    scenes: List[Dict],
    output_dir: Path,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    elevenlabs_key: str = "",
    openai_key: str = "",
    pronunciation_glossary: Optional[Dict[str, str]] = None,
    group_size: int = 3,
) -> Dict[str, Tuple[Path, float]]:
    """
    Paragraph-Context Human Storytelling Synthesizer:
    Groups 3 consecutive scenes into one connected paragraph stream so Edge-TTS uses
    natural cross-sentence rising/falling intonation, then slices cleanly via SentenceBoundary
    timestamps. Returns {scene_no: (mp3_path, duration_sec)} for scenes cleanly sliced.
    """
    if not scenes:
        return {}

    # Paid studio APIs or custom keys stay per-scene for full fidelity
    if (voice.startswith("elevenlabs_") and (elevenlabs_key.strip() or DEFAULT_ELEVENLABS_KEY)):
        return {}
    if (voice.startswith("openai_") and (openai_key.strip() or DEFAULT_OPENAI_KEY).startswith("sk-")):
        return {}

    eff_voice = voice
    if voice.startswith(("elevenlabs_", "openai_")):
        sample_blob = " ".join(str(s.get("text", "")) for s in scenes[:3])
        eff_voice = _resolve_free_edge_fallback(sample_blob, voice)

    try:
        from audio_qc import apply_pronunciation_guide, trim_edge_silence
    except Exception:
        apply_pronunciation_guide = None
        trim_edge_silence = None

    ffmpeg = get_ffmpeg_path()
    output_dir.mkdir(parents=True, exist_ok=True)
    synthesized: Dict[str, Tuple[Path, float]] = {}

    for start_idx in range(0, len(scenes), max(1, group_size)):
        group = scenes[start_idx : start_idx + group_size]
        if len(group) < 2:
            continue

        cleaned_items: List[Tuple[str, str]] = []
        valid_group = True
        for sc in group:
            raw_t = re.sub(r'[*#_~`>]', '', str(sc.get("text", ""))).strip()
            raw_t = re.sub(r'\s+', ' ', raw_t)
            if not raw_t:
                valid_group = False
                break
            if apply_pronunciation_guide is not None:
                raw_t = apply_pronunciation_guide(raw_t, use_default_historical=True, custom_glossary=pronunciation_glossary)
            # Ensure exactly one terminal sentence punctuation mark so SentenceBoundary stays 1:1
            raw_t = format_speech_cadence(raw_t)
            inner = raw_t.rstrip(".!?।॥ ")
            # Replace internal sentence-ending punctuation inside a single scene so SentenceBoundary stays 1:1
            inner = re.sub(r"[.!?]+", ",", inner)
            term = "." if not raw_t.endswith(("?", "!")) else raw_t[-1]
            cleaned_items.append((str(sc.get("no", "")), f"{inner}{term}"))

        if not valid_group or len(cleaned_items) != len(group):
            continue

        combined_text = " ".join(txt for _, txt in cleaned_items)
        lead_sc = group[0]
        eff_rate, eff_pitch = compute_beat_prosody(
            lead_sc.get("retention_beat", ""),
            lead_sc.get("epistemic_tag", ""),
            base_rate=rate,
        )

        group_mp3 = output_dir / f"_para_grp_{start_idx}.mp3"
        try:
            with _tts_lock:
                boundaries = _run_in_worker_thread(
                    _synthesize_edge_tts_with_boundaries,
                    combined_text,
                    eff_voice,
                    group_mp3,
                    eff_rate,
                    eff_pitch,
                    timeout=35.0,
                )
        except Exception:
            boundaries = []

        if (
            not group_mp3.exists()
            or group_mp3.stat().st_size < 1000
            or len(boundaries) != len(cleaned_items)
        ):
            group_mp3.unlink(missing_ok=True)
            continue

        # Slice exact sentence audio cleanly via FFmpeg and apply studio mastering
        for b_idx, ((sc_no, _), (st_s, dur_s, _)) in enumerate(zip(cleaned_items, boundaries)):
            if dur_s <= 0.2:
                continue
            out_scene_mp3 = output_dir / f"voice_{sc_no}.mp3"
            slice_st = max(0.0, st_s - 0.04)
            next_st = boundaries[b_idx + 1][0] if (b_idx + 1 < len(boundaries)) else (st_s + dur_s + 0.25)
            slice_dur = max(0.4, min(dur_s + 0.14, (next_st - slice_st) + 0.04))
            try:
                cmd_sl = [
                    ffmpeg, "-y",
                    "-ss", f"{slice_st:.3f}",
                    "-t", f"{slice_dur:.3f}",
                    "-i", str(group_mp3),
                    "-c:a", "libmp3lame", "-q:a", "2",
                    str(out_scene_mp3),
                ]
                r_sl = subprocess.run(cmd_sl, capture_output=True, text=True, timeout=20)
                if r_sl.returncode == 0 and out_scene_mp3.exists() and out_scene_mp3.stat().st_size > 400:
                    humanize_vocal_audio(out_scene_mp3)
                    if trim_edge_silence is not None:
                        trim_edge_silence(out_scene_mp3)
                    final_dur = get_audio_duration(out_scene_mp3)
                    if final_dur > 0.3:
                        synthesized[sc_no] = (out_scene_mp3, final_dur)
            except Exception:
                continue

        group_mp3.unlink(missing_ok=True)

    return synthesized


def generate_human_voiceover(
    text: str,
    output_path: Path,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    elevenlabs_key: str = "",
    openai_key: str = "",
    pronunciation_glossary: Optional[Dict[str, str]] = None,
    trim_silence: bool = True,
    pitch: str = "",
    retention_beat: str = "",
    epistemic_tag: str = "",
    **kwargs
) -> Optional[float]:
    """
    Generates studio-grade natural human speech voiceover:
    1. Ultra-Human Pro: ElevenLabs (Optional paid key)
    2. Ultra-Human Pro: OpenAI TTS HD (Optional paid key)
    3. 100% Free Primary: Edge-TTS Neural Voice with beat-aware pitch/cadence
    4. Free Secondary: Edge-TTS CLI fallback
    5. Bulletproof Fallback: Google TTS (gTTS) with natural tempo
    6. Studio Vocal Humanizer & Booth Mastering Chain
    """
    if not text or not text.strip():
        return None

    # Clean text of markdown formatting (asterisks, hashtags, extra whitespace)
    clean_text = re.sub(r'[*#_~`>]', '', text).strip()
    clean_text = re.sub(r'\s+', ' ', clean_text)
    if not clean_text:
        return None

    try:
        from audio_qc import apply_pronunciation_guide, trim_edge_silence
        clean_text = apply_pronunciation_guide(clean_text, use_default_historical=True, custom_glossary=pronunciation_glossary)
    except Exception:
        trim_edge_silence = None

    eff_rate = rate
    eff_pitch = pitch
    if not eff_pitch:
        if retention_beat or epistemic_tag:
            eff_rate, eff_pitch = compute_beat_prosody(retention_beat, epistemic_tag, base_rate=rate)
        else:
            eff_pitch = "-1Hz"

    def _finalize_audio(path_obj: Path) -> float:
        humanize_vocal_audio(path_obj)
        if trim_silence and trim_edge_silence is not None:
            trim_edge_silence(path_obj)
        return get_audio_duration(path_obj)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Check ElevenLabs Studio Voice if requested
    if voice.startswith("elevenlabs_"):
        ok_el = _synthesize_elevenlabs(clean_text, voice, output_path, api_key=elevenlabs_key)
        if ok_el and output_path.exists() and output_path.stat().st_size > 500:
            return _finalize_audio(output_path)
        voice = _resolve_free_edge_fallback(clean_text, voice)

    # 2. Check OpenAI TTS HD if requested
    if voice.startswith("openai_"):
        ok_oa = _synthesize_openai_tts(clean_text, voice, output_path, api_key=openai_key)
        if ok_oa and output_path.exists() and output_path.stat().st_size > 500:
            return _finalize_audio(output_path)
        voice = _resolve_free_edge_fallback(clean_text, voice)

    # Use lock to guarantee zero WebSocket collision across parallel threads
    with _tts_lock:
        # 3. Edge-TTS Async (with 2 retries)
        for attempt in range(2):
            try:
                _run_in_worker_thread(_synthesize_edge_tts, clean_text, voice, output_path, eff_rate, eff_pitch)
                if output_path.exists() and output_path.stat().st_size > 500:
                    return _finalize_audio(output_path)
            except Exception as e:
                print(f"[Attempt {attempt+1}] Edge-TTS worker error for '{voice}': {e}")
                if output_path.exists() and output_path.stat().st_size < 500:
                    try:
                        output_path.unlink()
                    except Exception:
                        pass
                time.sleep(0.4)

        # 4. Edge-TTS CLI Fallback
        try:
            cmd = [
                sys.executable, "-m", "edge_tts",
                "--text", format_speech_cadence(clean_text),
                "--write-media", str(output_path),
                "--voice", voice,
                "--rate", eff_rate,
                "--pitch", eff_pitch,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
            if res.returncode == 0 and output_path.exists() and output_path.stat().st_size > 500:
                return _finalize_audio(output_path)
            else:
                print(f"Edge-TTS CLI returned code {res.returncode}: {res.stderr[-200:]}")
        except Exception as e2:
            print(f"CLI voiceover error: {e2}")

        # 5. Bulletproof Google TTS (gTTS) Fallback
        print(f"Activating bulletproof gTTS fallback for voiceover...")
        ok_gtts = _synthesize_gtts_fallback(clean_text, voice, output_path, rate)
        if ok_gtts and output_path.exists() and output_path.stat().st_size > 500:
            dur = _finalize_audio(output_path)
            print(f"gTTS fallback generated successfully ({dur:.2f}s, {output_path.stat().st_size} bytes)")
            return dur

    return None
