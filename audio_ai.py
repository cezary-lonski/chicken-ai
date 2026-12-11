# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Chicken AI - głos (Piper, polskie głosy) i muzyka (MusicGen) w Pythonie studia + miksowanie z filmem (ffmpeg).

Modele liczą się w osobnym procesie Pythona studia (tam są torch, transformers i piper), więc aplikacja
nie musi ich mieć w sobie. Na słabym komputerze wszystko idzie po kolei: film -> karta zwalnia pamięć ->
muzyka -> głos (głos i tak liczy procesor) -> ffmpeg skleja obraz, muzykę i głos.
"""
import json
import os
import subprocess
import urllib.request

import local_ai
import media_edit

VOICES = {  # polskie głosy Piper (rhasspy/piper-voices na Hugging Face)
    "gosia": ("Gosia (kobiecy)", "pl/pl_PL/gosia/medium/pl_PL-gosia-medium"),
    "darkman": ("Darkman (męski)", "pl/pl_PL/darkman/medium/pl_PL-darkman-medium"),
}
VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{}"
MUSIC_MODELS = {"small": "facebook/musicgen-small", "medium": "facebook/musicgen-medium",
                "large": "facebook/musicgen-large"}
MUSIC_ORDER = ("small", "medium", "large")  # od najsłabszego do najlepszego


# ---------------------------------------------------------------- Hyper quality: najlepszy model na tę kartę
_gpu_cache = {}


def gpu_vram():
    """VRAM karty NVIDIA w GB (0 = brak karty); sprawdzane raz."""
    if "v" not in _gpu_cache:
        try:
            import models
            g = models.detect_gpu()
            _gpu_cache["v"] = g[1] if g else 0
        except Exception:
            _gpu_cache["v"] = 0
    return _gpu_cache["v"]


def best_music_size(vram=None):
    """Największy MusicGen, który zmieści się w karcie (fp16): large od 12 GB, medium od 6 GB, inaczej small."""
    v = gpu_vram() if vram is None else vram
    return "large" if v >= 12 else "medium" if v >= 6 else "small"


def hyper_hint(kind):
    """Opis, co zrobi tryb Hyper quality na tym komputerze."""
    v = gpu_vram()
    card = f"karta {v} GB" if v else "bez karty NVIDIA, tylko procesor"
    if kind == "music":
        return (f"💎 Hyper: MusicGen {best_music_size()} w fp16 i mocniejsze prowadzenie opisem ({card}). "
                f"Najlepsza muzyka, jaką ten komputer udźwignie - liczy się bardzo długo.")
    if kind == "song":
        return ("💎 Hyper: ACE-Step 1.5 (najlepszy otwarty model piosenek, blisko Suno v4.5) z planistą LM. "
                "Pierwszy raz instaluje się ok. 15 GB. Gdy zawiedzie, użyję ACE-Step v1 (100 kroków).")
    return ("💎 Hyper: XTTS v2 - naturalny głos z emocjami, mówi po polsku (pierwszy raz pobiera ok. 1,8 GB i pakiet "
            f"XTTS; {card}). Gdy się nie uda, użyję zwykłego głosu Piper.")


class ConsentError(Exception):
    pass
MUSIC_SIZE = "small"  # ustawiane z okna "Wybierz model"
MAX_MUSIC = 30  # MusicGen robi do 30 s naraz - dłuższe filmy dostają zapętlenie z wyciszeniem na końcu

TTS_SCRIPT = r'''
import sys, wave
from piper import PiperVoice
model, out, text_file, speed = sys.argv[1:5]
text = open(text_file, encoding="utf-8").read()
voice = PiperVoice.load(model)
try:
    from piper import SynthesisConfig
    syn = SynthesisConfig(length_scale=1.0 / max(0.3, float(speed)))
except Exception:
    syn = None
with wave.open(out, "wb") as wf:
    if syn is not None:
        voice.synthesize_wav(text, wf, syn_config=syn)
    else:
        voice.synthesize_wav(text, wf)
'''

MUSIC_SCRIPT = r'''
import sys, os, torch, numpy as np, scipy.io.wavfile as wavfile
from transformers import AutoProcessor, MusicgenForConditionalGeneration
model_id, prompt_file, secs, out = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
half = len(sys.argv) > 5 and sys.argv[5] == "1"   # fp16: duży model mieści się w mniejszej karcie
guide = float(sys.argv[6]) if len(sys.argv) > 6 else 3.0
prompt = open(prompt_file, encoding="utf-8").read().strip()
dev = "cuda" if torch.cuda.is_available() else "cpu"
print("LOAD", flush=True)
proc = AutoProcessor.from_pretrained(model_id)
dt = torch.float16 if (half and dev == "cuda") else torch.float32
model = MusicgenForConditionalGeneration.from_pretrained(model_id, torch_dtype=dt).to(dev)
inputs = proc(text=[prompt], padding=True, return_tensors="pt").to(dev)
print("GEN", flush=True)
with torch.no_grad():
    audio = model.generate(**inputs, do_sample=True, guidance_scale=guide, max_new_tokens=int(secs * 50) + 6)
sr = model.config.audio_encoder.sampling_rate
a = audio[0, 0].float().cpu().numpy()
a = a / max(1e-6, float(np.abs(a).max())) * 0.9
wavfile.write(out, sr, (a * 32767).astype(np.int16))
print("DONE", flush=True)
'''


class AudioError(Exception):
    pass


def _dir(studio, *sub):
    d = os.path.join(studio.dir, "models", *sub)
    os.makedirs(d, exist_ok=True)
    return d


def _py(studio, script, args, status=None, cancel=None, env_extra=None):
    """Uruchamia skrypt w Pythonie studia; linie LOAD/GEN/DONE zamienia na opis postępu."""
    path = os.path.join(_dir(studio, "scripts"), "run_%d.py" % abs(hash(script)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    env = dict(os.environ, HF_HOME=_dir(studio, "hf"), PYTHONIOENCODING="utf-8", **(env_extra or {}))
    p = subprocess.Popen([studio.python, path] + [str(a) for a in args], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for line in p.stdout:
        if cancel and cancel():
            p.kill()
            raise AudioError("Przerwano.")
        if status and line.strip() in ("LOAD", "GEN"):
            status(line.strip())
    err = p.stderr.read()
    if p.wait() != 0:
        raise AudioError(err.strip().splitlines()[-1][:300] if err.strip() else "błąd Pythona studia")


# ---------------------------------------------------------------- głos
def voice_model(studio, voice="gosia", status=None):
    name, rel = VOICES.get(voice, VOICES["gosia"])
    base = os.path.join(_dir(studio, "piper"), os.path.basename(rel))
    for ext in (".onnx", ".onnx.json"):
        if not os.path.exists(base + ext):
            if status:
                status(f"Pobieram głos {name} (raz, ok. 60 MB)...")
            media_edit_download(VOICE_URL.format(rel + ext), base + ext)
    return base + ".onnx"


def media_edit_download(url, dst):
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "ChickenAI"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    os.replace(tmp, dst)


XTTS_SCRIPT = r'''
import sys, os, torch
os.environ["COQUI_TOS_AGREED"] = "1"   # ustawiane dopiero po zgodzie użytkownika na licencję CPML (okno w aplikacji)
from TTS.api import TTS
out, text_file, speaker, speed = sys.argv[1:5]
text = open(text_file, encoding="utf-8").read()
dev = "cuda" if torch.cuda.is_available() else "cpu"
print("LOAD", flush=True)
tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(dev)
print("GEN", flush=True)
tts.tts_to_file(text=text, speaker=speaker, language="pl", file_path=out, speed=float(speed), split_sentences=True)
'''
XTTS_SPEAKERS = {"gosia": "Claribel Dervla", "darkman": "Damien Black"}  # wbudowane głosy XTTS (żeński / męski)


def xtts_consent_file(studio):
    return os.path.join(studio.dir, "xtts_licencja_zaakceptowana.txt")


def xtts_consent(studio):
    return os.path.exists(xtts_consent_file(studio))


def xtts_set_consent(studio):
    with open(xtts_consent_file(studio), "w", encoding="utf-8") as f:
        f.write("Użytkownik zaakceptował licencję Coqui Public Model License (XTTS v2, użytek niekomercyjny).\n")


def _studio_env(studio):
    return dict(os.environ, UV_CACHE_DIR=os.path.join(studio.dir, "uv-cache"),
                UV_PYTHON_INSTALL_DIR=os.path.join(studio.dir, "python"))


def _has_pkg(studio, mod):
    r = subprocess.run([studio.python, "-c", f"import {mod}"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0


def ensure_xtts(studio, status=None):
    """Dokłada pakiet XTTS (coqui-tts) do Pythona studia, jeśli go brak. True = gotowe."""
    if _has_pkg(studio, "TTS"):
        return True
    uv = os.path.join(studio.dir, "tools", "uv.exe")
    if not os.path.exists(uv):
        return False
    if status:
        status("Instaluję pakiet XTTS (raz, ok. 1 GB)...")
    r = subprocess.run([uv, "pip", "install", "--python", studio.python, "coqui-tts"], capture_output=True, text=True,
                       env=_studio_env(studio), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0 and _has_pkg(studio, "TTS")


def _xtts(studio, text, out_wav, voice, status, cancel, speed):
    if not xtts_consent(studio):
        raise ConsentError("Brak zgody na licencję XTTS v2.")
    if not ensure_xtts(studio, status):
        raise AudioError("nie udało się zainstalować pakietu XTTS")
    tf = out_wav + ".txt"
    with open(tf, "w", encoding="utf-8") as f:
        f.write(text)

    def st(stage):
        if status:
            status("Ładuję XTTS v2 (za pierwszym razem pobiera ok. 1,8 GB)..." if stage == "LOAD"
                   else "💎 XTTS v2 nagrywa głos (naturalnie, ale powoli)...")
    try:
        _py(studio, XTTS_SCRIPT, [out_wav, tf, XTTS_SPEAKERS.get(voice, XTTS_SPEAKERS["gosia"]), speed], st, cancel)
    finally:
        if os.path.exists(tf):
            os.remove(tf)
    if not os.path.exists(out_wav):
        raise AudioError("XTTS nie zapisał nagrania")
    return out_wav


def tts(studio, text, out_wav, voice="gosia", status=None, cancel=None, speed=1.0, hyper=False):
    """Tekst po polsku -> wav. Zwykle Piper (procesor, działa wszędzie); hyper = XTTS v2 (naturalny głos),
    a gdy XTTS się nie uda - Piper."""
    if hyper:
        try:
            return _xtts(studio, text, out_wav, voice, status, cancel, speed)
        except ConsentError:
            raise
        except AudioError as e:
            if str(e) == "Przerwano.":
                raise
            if status:
                status(f"XTTS nie wyszedł ({str(e)[:90]}) - nagrywam zwykłym głosem Piper...")
    model = voice_model(studio, voice, status)
    tf = out_wav + ".txt"
    with open(tf, "w", encoding="utf-8") as f:
        f.write(text)
    if status:
        status("Kurczak nagrywa głos...")
    try:
        _py(studio, TTS_SCRIPT, [model, out_wav, tf, speed], cancel=cancel)
    finally:
        if os.path.exists(tf):
            os.remove(tf)
    return out_wav


# ---------------------------------------------------------------- muzyka
def free_gpu():
    """Prosi ComfyUI o zwolnienie karty (na słabszych kartach muzyka liczy się dopiero po filmie)."""
    try:
        req = urllib.request.Request(local_ai.BASE + "/free", method="POST",
                                     data=json.dumps({"unload_models": True, "free_memory": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).close()
    except Exception:
        pass


def music(studio, prompt_en, seconds, out_wav, size=None, status=None, cancel=None, hyper=False):
    """Angielski opis muzyki -> wav (MusicGen). Pierwsze użycie pobiera model (small ok. 1,2 GB).
    hyper: największy model mieszczący się w karcie (fp16); gdy zabraknie pamięci, schodzi o stopień niżej."""
    free_gpu()
    size = best_music_size() if hyper else (size or MUSIC_SIZE)
    secs = max(3, min(MAX_MUSIC, seconds))
    pf = out_wav + ".prompt.txt"
    with open(pf, "w", encoding="utf-8") as f:
        f.write(prompt_en)
    names = {"small": "small, 1,2 GB", "medium": "medium, ok. 3,3 GB", "large": "large, ok. 6,5 GB"}
    tries = [size] + ([s for s in reversed(MUSIC_ORDER[:MUSIC_ORDER.index(size)])] if hyper else [])
    cur = {"s": size}

    def st(stage):
        if status:
            status(f"Ładuję MusicGen {names.get(cur['s'], cur['s'])} (za pierwszym razem pobiera model)..." if stage == "LOAD"
                   else f"Kurczak komponuje muzykę ({secs:.0f} s" + (", 💎 hyper" if hyper else "") + ")...")
    try:
        for i, s in enumerate(tries):
            cur["s"] = s
            try:
                _py(studio, MUSIC_SCRIPT, [MUSIC_MODELS.get(s, MUSIC_MODELS["small"]), pf, secs, out_wav,
                                           "1" if hyper else "0", "4.0" if hyper else "3.0"], st, cancel)
                break
            except AudioError as e:
                oom = "out of memory" in str(e).lower() or "outofmemory" in str(e).lower()
                if not (hyper and oom and i < len(tries) - 1):
                    raise
                free_gpu()
                if status:
                    status(f"MusicGen {s} nie mieści się w karcie - próbuję {tries[i + 1]}...")
    finally:
        if os.path.exists(pf):
            os.remove(pf)
    return out_wav


# ---------------------------------------------------------------- miksowanie
def mix(studio, video, out, music_wav=None, voice_wav=None, music_vol=None):
    """Film + muzyka (zapętlona do długości filmu, wyciszona na końcu) + głos (lekko po starcie)."""
    dur = media_edit.duration(studio, video) or 10.0
    args = ["-i", video]
    parts, n = [], 1
    if music_wav:
        vol = music_vol if music_vol is not None else (0.28 if voice_wav else 0.8)
        args += ["-stream_loop", "-1", "-i", music_wav]
        parts.append(f"[{n}:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,volume={vol},"
                     f"afade=t=in:d=0.6,afade=t=out:st={max(0, dur - 2):.2f}:d=2[m]")
        n += 1
    if voice_wav:
        args += ["-i", voice_wav]
        parts.append(f"[{n}:a]adelay=400|400,volume=1.3,apad[v]")
        n += 1
    if not parts:
        raise AudioError("Brak muzyki i głosu do dodania.")
    labels = "".join(x for x in ("[m]" if music_wav else "", "[v]" if voice_wav else ""))
    if len(parts) == 2:
        fc = ";".join(parts) + f";{labels}amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.9[a]"
    else:
        fc = ";".join(parts).replace("[m]", "[a]").replace("[v]", "[a]")
    media_edit.run_ff(studio, args + ["-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                                      "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.2f}", out], "Miksowanie dźwięku")
    return out


def audio_to_video(studio, wav, image, out):
    """Sam dźwięk jako mp4 z obrazkiem - da się go odtworzyć w czacie jak film."""
    media_edit.run_ff(studio, ["-loop", "1", "-i", image, "-i", wav, "-vf", "scale=512:512,format=yuv420p",
                               "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "192k",
                               "-shortest", out], "Zapisywanie dźwięku")
    return out


def words_for(seconds):
    """Ile słów narrator zdąży powiedzieć (ok. 2,3 słowa na sekundę, z zapasem)."""
    return max(6, int(seconds * 2.1))


# ---------------------------------------------------------------- rozpoznanie próśb w czacie
import re as _re

_MUSIC = _re.compile(r"\b(zr[oó]b|wygeneruj|skomponuj|stw[oó]rz|zagraj|napisz)\b.{0,20}\b(muzyk\w*|piosenk\w*|melodi\w*|"
                     r"utw[oó]r|podk[lł]ad\w*|beat\w*)\b", _re.I)
_VOICE = _re.compile(r"\b(powiedz|przeczytaj|nagraj|wypowiedz|m[oó]w)\b.{0,15}\b(g[lł]osem|na g[lł]os|g[lł]os)\b"
                     r"[\s:,-]*", _re.I)


def detect_audio(text):
    """('music', opis) / ('voice', tekst do przeczytania) / (None, None)."""
    m = _VOICE.search(text)
    if m:
        rest = (text[:m.start()] + " " + text[m.end():]).strip(" :,-\"'„”")
        return ("voice", rest) if rest else (None, None)
    m = _MUSIC.search(text)
    if m:
        return "music", text
    return None, None


def film_wish(text):
    """Czy w prośbie o film padło: z muzyką / z narratorem (lektorem, głosem)."""
    t = text.lower()
    return {"music": bool(_re.search(r"muzyk|podk[lł]ad|soundtrack", t)),
            "voice": bool(_re.search(r"narrator|lektor|z g[lł]osem|g[lł]os(em)? narr|opowiad", t))}



# ---------------------------------------------------------------- piosenki ze śpiewem (ACE-Step w ComfyUI)
SONG_CKPT = "ace_step_v1_3.5b.safetensors"
SONG_URL = ("https://huggingface.co/Comfy-Org/ACE-Step_ComfyUI_repackaged/resolve/main/all_in_one/"
            "ace_step_v1_3.5b.safetensors")
SONG_PROMPT = (
    "Napisz piosenkę do zaśpiewania na podstawie prośby użytkownika. Zwróć DOKŁADNIE w tym formacie:\n"
    "TAGS: <po angielsku, po przecinkach: gatunek, nastrój, instrumenty, typ wokalu (male vocal / female vocal), "
    "tempo w BPM, np. 'pop, upbeat, catchy, piano, drums, female vocal, 120 bpm'>\n"
    "LYRICS:\n[verse]\n<4 krótkie wersy>\n[chorus]\n<4 krótkie, chwytliwe wersy refrenu>\n"
    "{more}"
    "Tekst piosenki w języku: {lang}. Wersy krótkie (4-8 słów), rytmiczne, najlepiej rymowane. "
    "Bez komentarzy.\n\nProśba: {text}"
)


def song_ready(studio):
    return os.path.exists(os.path.join(studio.comfy, "models", "checkpoints", SONG_CKPT))


def song_text_prompt(text, seconds, lang="polskim"):
    more = "[verse]\n<4 wersy>\n[chorus]\n<refren jeszcze raz>\n" if seconds > 50 else ""
    if seconds > 100:
        more += "[bridge]\n<2 wersy>\n[chorus]\n<refren>\n"
    return SONG_PROMPT.format(text=text, lang=lang, more=more)


def parse_song(raw, fallback_tags="pop, catchy, upbeat, drums, piano, female vocal, 115 bpm"):
    tags, lyrics, mode = fallback_tags, [], None
    for line in raw.splitlines():
        t = line.strip().strip("*")
        if t.upper().startswith("TAGS:"):
            tags = t[5:].strip().strip("<>").strip() or tags
        elif t.upper().startswith("LYRICS:"):
            mode = "lyrics"
            rest = t[7:].strip()
            if rest:
                lyrics.append(rest)
        elif mode == "lyrics" or t.startswith("["):
            mode = "lyrics"
            lyrics.append(t)
    return tags, "\n".join(lyrics).strip()


def wf_song(tags, lyrics, seconds, seed, steps=50, prefix="chicken_song"):
    """ACE-Step: piosenka z wokalem - śpiew w rytmie i tonacji, do podanego tekstu."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SONG_CKPT}},
        "2": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 5.0}},
        "3": {"class_type": "TextEncodeAceStepAudio", "inputs": {"clip": ["1", 1], "tags": tags, "lyrics": lyrics,
                                                                 "lyrics_strength": 0.99}},
        "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}},
        "5": {"class_type": "EmptyAceStepLatentAudio", "inputs": {"seconds": float(seconds), "batch_size": 1}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0], "seed": seed,
            "steps": steps, "cfg": 5.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "7": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveAudioMP3", "inputs": {"audio": ["7", 0], "filename_prefix": prefix, "quality": "V0"}},
    }


SONG_STEPS = 50
SONG_STEPS_HYPER = 100  # hyper quality: dwa razy więcej kroków = czystszy śpiew, 2x dłużej


def song(studio, tags, lyrics, seconds, out_mp3, status=None, cancel=None, tick=None, hyper=False, lang="pl"):
    import random
    import shutil
    if hyper:  # najlepszy dostępny model: ACE-Step 1.5 (osobny serwer); gdy zawiedzie, starszy ACE-Step v1
        import ace15
        try:
            if not ace15.installed(studio):
                ace15.install(studio, gpu_vram(), status, cancel)
            studio.stop()  # ComfyUI zwalnia kartę dla ACE-Step 1.5
            if status:
                status("🎤 ACE-Step 1.5 śpiewa w trybie 💎 hyper (SFT + planista LM)...")
            tmp_wav = out_mp3 + ".ace.wav"  # serwer ACE-Step nie ma ffmpeg, więc oddaje wav; mp3 robimy sami
            ace15.generate(studio, tags, lyrics, seconds, tmp_wav, lang=lang, status=status, cancel=cancel,
                           tick=tick)
            ace15.stop_server()
            import media_edit
            media_edit.run_ff(studio, ["-i", tmp_wav, "-codec:a", "libmp3lame", "-q:a", "2", out_mp3], "Zapis piosenki")
            try:
                os.remove(tmp_wav)
            except OSError:
                pass
            return out_mp3
        except ace15.Ace15Error as e:
            ace15.stop_server()
            if str(e) == "Przerwano." or not song_ready(studio):
                raise AudioError(str(e))
            if status:
                status("ACE-Step 1.5 zawiódł (" + str(e)[:120] + ") - używam ACE-Step v1, 100 kroków...")
    if not song_ready(studio):
        raise AudioError("Brak modelu ACE-Step - pobierz go w zakładce Piosenka (7,7 GB, raz).")
    studio.ensure_running(cancel=cancel, status=status)
    if status:
        status("🎤 ACE-Step śpiewa" + (" w trybie 💎 hyper (100 kroków)" if hyper else "") +
               " (pierwszy raz ładuje 7,7 GB do pamięci)...")
    files = studio.run(wf_song(tags, lyrics, seconds, random.randint(1, 2 ** 31),
                               steps=SONG_STEPS_HYPER if hyper else SONG_STEPS,
                               prefix="chicken_song_" + local_ai.stamp()), cancel, tick)
    if not files:
        raise AudioError("ACE-Step nie zwrócił piosenki.")
    shutil.copy(files[-1], out_mp3)
    return out_mp3
