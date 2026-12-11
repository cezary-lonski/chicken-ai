# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Chicken AI - edycja filmów i obrazków (lokalnie, ComfyUI + ffmpeg).

Tryb "Edytuj film" rozpoznaje z opisu, co zrobić z dodanym filmem:
  * przeróbka stylu   - każda klatka rysowana na nowo wg opisu (AnimateDiff vid2vid),
  * dogranie scen     - nowe sceny na początku albo na końcu filmu,
  * podmiana sceny    - wybrana scena (2 s) liczona od nowa.
Obrazki: przeróbka (img2img) albo ożywienie w krótki film.
"""
import os
import re
import glob
import json
import shutil
import random
import subprocess

import local_ai
from local_ai import LocalError, Cancelled

VIDEO_EXT = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".gif", ".m4v", ".wmv")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
TEXT_EXT = (".txt", ".md", ".py", ".js", ".ts", ".json", ".html", ".css", ".csv", ".xml", ".yml", ".yaml", ".ini",
            ".cfg", ".log", ".bat", ".ps1", ".sh", ".java", ".c", ".cpp", ".h", ".cs", ".lua", ".sql", ".toml", ".iss")
MAX_RESTYLE_CHUNKS = 90  # przeróbka stylu: max ok. 3 min filmu (ok. 9 h liczenia)

NODE_FILE = "chicken_frames.py"
NODE_SRC = r'''"""Węzeł Chicken AI: wczytuje klatki z folderu (albo jeden obrazek powtórzony) jako paczkę IMAGE."""
import os
import glob
import numpy as np
import torch
from PIL import Image, ImageOps

EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


class ChickenLoadFrames:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "folder": ("STRING", {"default": ""}),
            "width": ("INT", {"default": 512, "min": 64, "max": 2048, "step": 8}),
            "height": ("INT", {"default": 512, "min": 64, "max": 2048, "step": 8}),
            "repeat": ("INT", {"default": 1, "min": 1, "max": 256}),
        }}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "load"
    CATEGORY = "ChickenAI"

    @classmethod
    def IS_CHANGED(cls, folder, **kw):
        files = sorted(f for f in glob.glob(os.path.join(folder, "*")) if f.lower().endswith(EXT))
        return "|".join(f"{f}:{os.path.getmtime(f)}" for f in files)

    def load(self, folder, width, height, repeat):
        files = sorted(f for f in glob.glob(os.path.join(folder, "*")) if f.lower().endswith(EXT))
        if not files:
            raise ValueError("Brak klatek w folderze: " + folder)
        imgs = []
        for f in files:
            im = ImageOps.fit(Image.open(f).convert("RGB"), (width, height), Image.LANCZOS)
            imgs.append(torch.from_numpy(np.asarray(im).astype(np.float32) / 255.0))
        if len(imgs) == 1 and repeat > 1:
            imgs = imgs * repeat
        return (torch.stack(imgs),)


NODE_CLASS_MAPPINGS = {"ChickenLoadFrames": ChickenLoadFrames}
NODE_DISPLAY_NAME_MAPPINGS = {"ChickenLoadFrames": "Chicken AI: wczytaj klatki"}
'''


def kind_of(path):
    e = os.path.splitext(path)[1].lower()
    if e in VIDEO_EXT:
        return "video"
    if e in IMAGE_EXT:
        return "image"
    if e in TEXT_EXT:
        return "text"
    return "other"


def read_text(path, limit=40000):
    with open(path, "rb") as f:
        raw = f.read(limit + 1)
    for enc in ("utf-8", "cp1250", "latin-1"):
        try:
            t = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return t[:limit] + ("\n[... plik ucięty ...]" if len(raw) > limit else "")


# ---------- studio: własny węzeł ----------
def ensure_node(studio, cancel=None):
    """Instaluje węzeł ChickenLoadFrames w ComfyUI (raz) i restartuje studio, jeśli go jeszcze nie zna."""
    dst = os.path.join(studio.comfy, "custom_nodes", NODE_FILE)
    try:
        with open(dst, encoding="utf-8") as f:
            same = f.read() == NODE_SRC
    except OSError:
        same = False
    if not same:
        with open(dst, "w", encoding="utf-8") as f:
            f.write(NODE_SRC)
    studio.ensure_running(cancel)
    if not studio.has_node("ChickenLoadFrames"):
        if studio.proc is None:
            raise LocalError("Studio działa z innego okna i nie zna nowego węzła - zamknij Chicken AI i otwórz ponownie.")
        studio.stop()
        studio.ensure_running(cancel)
        if not studio.has_node("ChickenLoadFrames"):
            raise LocalError("ComfyUI nie wczytało węzła Chicken AI (sprawdź comfy.log).")


# ---------- workflowy ----------
def wf_frames_clip(folder, prompt, seed, rife, denoise, repeat=1, steps=local_ai.CLIP_STEPS, prefix="chicken_edit"):
    """AnimateDiff na istniejących klatkach (vid2vid) albo na powtórzonym obrazku (ożywianie)."""
    wf = local_ai.wf_clip(prompt, seed, rife, steps=steps, prefix=prefix)
    wf["10"] = {"class_type": "ChickenLoadFrames", "inputs": {"folder": folder, "width": 512, "height": 512,
                                                               "repeat": repeat}}
    wf["11"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["1", 2]}}
    del wf["5"]
    wf["6"]["inputs"]["latent_image"] = ["11", 0]
    wf["6"]["inputs"]["denoise"] = denoise
    return wf


def wf_img2img(folder, prompt, seed, denoise, prefix="chicken_edit_img"):
    wf = local_ai.wf_image(prompt, seed, steps=local_ai.IMG_STEPS, prefix=prefix)
    lat = next(k for k, v in wf.items() if v["class_type"] == "EmptyLatentImage")
    ks = next(k for k, v in wf.items() if v["class_type"] == "KSampler")
    ck = next(k for k, v in wf.items() if v["class_type"] == "CheckpointLoaderSimple")
    del wf[lat]
    px = 1024 if local_ai.IMAGE_XL else 512
    wf["20"] = {"class_type": "ChickenLoadFrames", "inputs": {"folder": folder, "width": px, "height": px,
                                                               "repeat": 1}}
    wf["21"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["20", 0], "vae": [ck, 2]}}
    wf[ks]["inputs"]["latent_image"] = ["21", 0]
    wf[ks]["inputs"]["denoise"] = denoise
    return wf


# ---------- rozpoznanie polecenia ----------
_NUM = {"jedn": 1, "dwie": 2, "dwa": 2, "trzy": 3, "cztery": 4, "pięć": 5, "piec": 5, "pięc": 5, "sześć": 6}


def parse_edit(text):
    """('append', 'start'|'end', n) | ('replace', k) | ('restyle', None)."""
    t = text.lower()
    m = re.search(r"(podmie[nń]|zamie[nń]|wymie[nń]|popraw|przer[oó]b|zmie[nń])\w*\s+(?:t[aeą]\s+)?scen\w*\s*(?:nr\.?\s*)?(\d+)", t) \
        or re.search(r"scen\w*\s*(?:nr\.?\s*)?(\d+)\s*(?:-|:)?\s*(?:podmie|zamie|wymie|popraw|przer[oó]b|zmie)", t)
    if m:
        return "replace", int(m.group(m.lastindex))
    if re.search(r"dogra|dodaj|dokr[eę]|doklej|przed[lł]u|dorzu", t):
        where = "start" if re.search(r"na\s+pocz|przed\s+film|na\s+start|z\s+przodu", t) else "end"
        n = None
        m = re.search(r"(\d+)\s*scen", t)
        if m:
            n = int(m.group(1))
        else:
            for k, v in _NUM.items():
                if re.search(rf"\b{k}\w*\s+scen", t):
                    n = v
                    break
        if n is None:
            sec = local_ai.parse_seconds(text)
            n = local_ai.scenes_for_seconds(sec) if sec else 2
        return "append", where, max(1, min(30, n))
    return "restyle", None


def strength(text, base=0.6):
    t = text.lower()
    if re.search(r"mocn|ca[lł]kiem|kompletn|zupe[lł]n|totaln", t):
        return 0.75
    if re.search(r"lekk|delikatn|troch|subteln", t):
        return 0.45
    return base


RESTYLE_PROMPT = (
    "Użytkownik chce przerobić istniejący film albo obrazek na nowy wygląd. Zamień jego prośbę na prompt do "
    "Stable Diffusion 1.5 opisujący, JAK ma wyglądać wynik: jedna linia po angielsku, 15-35 słów, styl, kolory, "
    "światło, materiał. Nie wymyślaj nowej akcji. ZASADY: zwierzęta opisuj jako zwierzęta, np. kurczak = "
    "'a cute white chicken bird' (NIGDY 'chick'). Zwróć tylko prompt.\n\nProśba: {text}"
)


# ---------- ffmpeg ----------
def run_ff(studio, args, what="ffmpeg"):
    r = subprocess.run([studio.ffmpeg(), "-y", "-v", "error"] + args, capture_output=True, text=True,
                       errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise LocalError(f"{what} nie wyszedł: " + r.stderr[-400:])
    return r


def duration(studio, path):
    r = subprocess.run([studio.ffmpeg(), "-i", path], capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        raise LocalError("Nie umiem odczytać długości tego filmu.")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def has_audio(studio, path):
    r = subprocess.run([studio.ffmpeg(), "-i", path], capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return "Audio:" in r.stderr


def scene_len(path):
    """Długość sceny: z pliku .json obok filmu (silnik LTX/Wan ma sceny po ok. 5 s); starsze filmy Chicken AI
    mają sceny po 46 klatek przy 24 kl./s, reszta - po 2 s."""
    try:
        with open(os.path.splitext(path)[0] + ".json", encoding="utf-8") as f:
            return float(json.load(f)["scene_s"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if os.path.basename(path).startswith("chicken_film_"):
        return ((local_ai.FRAMES - 1) * local_ai.RIFE_MULT + 1) / 24
    return local_ai.SCENE_SECONDS


NORM = "scale=512:512:force_original_aspect_ratio=increase,crop=512:512,fps=24,setsar=1,format=yuv420p"


def work_dir(studio, run_id):
    d = os.path.join(studio.dir, "tmp", f"edit_{run_id}")
    os.makedirs(d, exist_ok=True)
    return d


def out_path(run_id, tag):
    return os.path.join(local_ai.videos_dir(), f"chicken_edit_{run_id}_{tag}.mp4")


def thumb_of(studio, video, run_id):
    th = os.path.join(local_ai.videos_dir(), f"chicken_edit_{run_id}.png")
    run_ff(studio, ["-ss", "0.3", "-i", video, "-frames:v", "1", "-vf", "scale=512:512:force_original_aspect_ratio=increase,crop=512:512", th],
           "miniatura")
    return th


def render_scenes(studio, scenes, cancel, job, run_id, seed, rife):
    """Nowe sceny (tekst -> AnimateDiff). Zwraca klatki wszystkich scen."""
    frames = []
    for i, sc in enumerate(scenes, 1):
        job.enter(f"part{i}")
        files = studio.run(local_ai.wf_clip(f"{sc}, {local_ai.STYLE}", seed + i, rife, steps=local_ai.CLIP_STEPS,
                                            prefix=f"chicken_edit_{run_id}_{i}"), cancel, job.tick)
        if not files:
            raise LocalError(f"Scena {i} nie zwróciła klatek.")
        frames += sorted(files)
    return frames


def frames_to_mp4(studio, frames, dst, rife):
    """Klatki -> mp4 (te same zasady co przy zwykłym filmie)."""
    tmp_out, _ = local_ai.join_frames(studio, frames, "edit_tmp_" + local_ai.stamp(), rife)
    shutil.move(tmp_out, dst)
    th = tmp_out[:-4] + ".png"
    if os.path.exists(th):
        os.remove(th)
    return dst


# ---------- operacje ----------
def restyle_video(studio, video, prompt, denoise, cancel=None, status=None):
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    total = duration(studio, video)
    src = os.path.join(wd, "src")
    os.makedirs(src, exist_ok=True)
    run_ff(studio, ["-i", video, "-vf", "fps=8,scale=512:512:force_original_aspect_ratio=increase,crop=512:512",
                    os.path.join(src, "%05d.png")], "wyciąganie klatek")
    allf = sorted(glob.glob(os.path.join(src, "*.png")))
    if not allf:
        raise LocalError("Nie udało się wyciągnąć klatek z filmu.")
    chunks = [allf[i:i + local_ai.FRAMES] for i in range(0, len(allf), local_ai.FRAMES)]
    if len(chunks) > 1 and len(chunks[-1]) < 4:  # resztka krótsza niż pół sekundy - doklejamy do poprzedniej
        chunks[-2] += chunks.pop()
    chunks = chunks[:MAX_RESTYLE_CHUNKS]
    job = local_ai.Job(studio, "film", parts=len(chunks), status=status, with_llm=False)
    job.enter("start")
    ensure_node(studio, cancel)
    rife = studio.has_node("RIFE VFI")
    seed = random.randint(1, 2 ** 31)
    out_frames = []
    for i, ch in enumerate(chunks, 1):
        job.enter(f"part{i}")
        d = os.path.join(wd, f"c{i:03d}")
        os.makedirs(d, exist_ok=True)
        real = len(ch)
        padded = ch + [ch[-1]] * (local_ai.FRAMES - real) if real < local_ai.FRAMES else ch
        for k, f in enumerate(padded):
            shutil.copy(f, os.path.join(d, f"{k:05d}.png"))
        files = studio.run(wf_frames_clip(d, f"{prompt}, {local_ai.STYLE}", seed, rife, denoise,
                                          prefix=f"chicken_edit_{run_id}_{i}"), cancel, job.tick)
        if not files:
            raise LocalError(f"Kawałek {i} nie zwrócił klatek.")
        files = sorted(files)
        keep = (real - 1) * local_ai.RIFE_MULT + 1 if rife else real
        out_frames += files[:keep]
    job.enter("join")
    silent = os.path.join(wd, "silent.mp4")
    frames_to_mp4(studio, out_frames, silent, rife)
    out = out_path(run_id, "styl")
    if has_audio(studio, video):  # zostawiamy dźwięk oryginału
        run_ff(studio, ["-i", silent, "-i", video, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                        "-shortest", out], "dźwięk")
    else:
        shutil.move(silent, out)
    job.finish()
    shutil.rmtree(wd, ignore_errors=True)
    note = "" if len(chunks) * 2 >= total - 1 else f" (przerobiłem pierwsze {len(chunks) * 2} s)"
    return out, thumb_of(studio, out, run_id), note


def append_scenes(studio, video, scenes, where, cancel=None, status=None):
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    job = local_ai.Job(studio, "film", parts=len(scenes), status=status, with_llm=False)
    job.enter("start")
    studio.ensure_running(cancel)
    rife = studio.has_node("RIFE VFI")
    frames = render_scenes(studio, scenes, cancel, job, run_id, random.randint(1, 2 ** 31), rife)
    job.enter("join")
    new = frames_to_mp4(studio, frames, os.path.join(wd, "new.mp4"), rife)
    a, b = (new, video) if where == "start" else (video, new)
    out = out_path(run_id, "dograne")
    run_ff(studio, ["-i", a, "-i", b, "-filter_complex",
                    f"[0:v]{NORM}[a];[1:v]{NORM}[b];[a][b]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], "sklejanie")
    job.finish()
    shutil.rmtree(wd, ignore_errors=True)
    return out, thumb_of(studio, out, run_id)


def replace_scene(studio, video, k, scene, cancel=None, status=None):
    total = duration(studio, video)
    sl = scene_len(video)
    count = max(1, int(round(total / sl)))
    if k < 1 or k > count:
        raise LocalError(f"Ten film ma {count} scen (po ok. {sl:.1f} s) - nie ma sceny {k}.")
    t1, t2 = (k - 1) * sl, min(total, k * sl)
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    job = local_ai.Job(studio, "film", parts=1, status=status, with_llm=False)
    job.enter("start")
    studio.ensure_running(cancel)
    rife = studio.has_node("RIFE VFI")
    frames = render_scenes(studio, [scene], cancel, job, run_id, random.randint(1, 2 ** 31), rife)
    job.enter("join")
    new = frames_to_mp4(studio, frames, os.path.join(wd, "new.mp4"), rife)
    trims = []  # kawałki oryginału: przed sceną i po niej
    if t1 > 0.05:
        trims.append(("before", f"trim=0:{t1:.3f}"))
    if total - t2 > 0.05:
        trims.append(("after", f"trim=start={t2:.3f}"))
    fc = []
    if len(trims) == 2:  # dwa kawałki z jednego wejścia - potrzebne dwie kopie
        fc.append("[0:v]split=2[s0][s1]")
        srcs = {"before": "[s0]", "after": "[s1]"}
    else:
        srcs = {name: "[0:v]" for name, _ in trims}
    for name, tr in trims:
        fc.append(f"{srcs[name]}{tr},setpts=PTS-STARTPTS,{NORM}[{name}]")
    fc.append(f"[1:v]{NORM}[new]")
    order = (["[before]"] if t1 > 0.05 else []) + ["[new]"] + (["[after]"] if total - t2 > 0.05 else [])
    fc.append("".join(order) + f"concat=n={len(order)}:v=1:a=0[v]")
    fc_txt = ";".join(fc)
    out = out_path(run_id, f"scena{k}")
    run_ff(studio, ["-i", video, "-i", new, "-filter_complex", fc_txt, "-map", "[v]", "-c:v", "libx264", "-crf", "18",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], "podmiana sceny")
    job.finish()
    shutil.rmtree(wd, ignore_errors=True)
    return out, thumb_of(studio, out, run_id)


def restyle_image(studio, image, prompt, denoise, cancel=None, status=None):
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    shutil.copy(image, os.path.join(wd, "00000" + os.path.splitext(image)[1].lower()))
    job = local_ai.Job(studio, "image", status=status, with_llm=False)
    job.enter("start")
    ensure_node(studio, cancel)
    job.enter("draw")
    files = studio.run(wf_img2img(wd, f"{prompt}, {local_ai.STYLE}", random.randint(1, 2 ** 31), denoise),
                       cancel, job.tick)
    job.finish()
    if not files:
        raise LocalError("ComfyUI nie zwróciło obrazka.")
    dst = os.path.join(local_ai.images_dir(), f"chicken_edit_{run_id}.png")
    shutil.copy(files[0], dst)
    shutil.rmtree(wd, ignore_errors=True)
    return dst


def animate_image(studio, image, prompt, n=1, denoise=0.72, cancel=None, status=None):
    """Ożywia obrazek: n scen po 2 s, każda zaczyna od tego obrazka."""
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    shutil.copy(image, os.path.join(wd, "00000" + os.path.splitext(image)[1].lower()))
    job = local_ai.Job(studio, "film", parts=n, status=status, with_llm=False)
    job.enter("start")
    ensure_node(studio, cancel)
    rife = studio.has_node("RIFE VFI")
    seed = random.randint(1, 2 ** 31)
    frames = []
    for i in range(1, n + 1):
        job.enter(f"part{i}")
        files = studio.run(wf_frames_clip(wd, f"{prompt}, {local_ai.STYLE}", seed + i, rife, denoise,
                                          repeat=local_ai.FRAMES, prefix=f"chicken_edit_{run_id}_{i}"),
                           cancel, job.tick)
        if not files:
            raise LocalError(f"Scena {i} nie zwróciła klatek.")
        frames += sorted(files)
    job.enter("join")
    out = frames_to_mp4(studio, frames, out_path(run_id, "ozywiony"), rife)
    job.finish()
    shutil.rmtree(wd, ignore_errors=True)
    return out, thumb_of(studio, out, run_id)


# ---------- napisy (ffmpeg drawtext, bez karty graficznej) ----------
COLORS = {"złot": "0xffd54a", "zlot": "0xffd54a", "biał": "white", "bial": "white", "czarn": "black",
          "czerwon": "0xff4d4d", "niebiesk": "0x7fd8ff", "zielon": "0x7dff8a", "żółt": "0xffee58",
          "zolt": "0xffee58", "pomarańcz": "0xffb36b", "pomarancz": "0xffb36b", "różow": "0xff8ad8",
          "rozow": "0xff8ad8", "fiolet": "0xc58aff", "srebrn": "0xdfe6ee", "turkus": "0x5ff2e0"}
BORDERS = {"0xffd54a": "0x5a3500", "white": "0x111111", "black": "white", "0xff4d4d": "0x3a0000",
           "0x7fd8ff": "0x001a33", "0x7dff8a": "0x003a0c", "0xffee58": "0x4a3a00", "0xffb36b": "0x331400",
           "0xff8ad8": "0x3a0028", "0xc58aff": "0x1e0033", "0xdfe6ee": "0x222222", "0x5ff2e0": "0x00332e"}
_QUOTE = re.compile(r"[„\"“”«»']([^„\"“”«»']{1,200})[„\"“”«»']")
_NUMS = r"(\d+(?:[.,]\d+)?)"


def is_title_request(text):
    return bool(re.search(r"napis|tytu[lł]|podpis\w*\s|tekst\w*\s+na|dopisz", text.lower()))


def _num(s):
    return float(s.replace(",", "."))


def parse_titles(text, dur=None):
    """'napis „X” złoty na dole od 2 s do 5 s | napis „Y” na końcu' -> lista napisów."""
    out = []
    segs = [x for x in re.split(r"\s*\|\s*", text) if x.strip()]
    for seg in segs:
        low = seg.lower()
        m = _QUOTE.search(seg)
        if m:
            words = m.group(1).strip()
        else:  # bez cudzysłowu: to, co po dwukropku albo po słowie "napis", bez opcji na końcu
            if ":" in seg:
                words = seg.split(":", 1)[1].strip()
            else:
                m2 = re.search(r"(?:napis\w*|tytu[lł]\w*|podpis\w*|dopisz)\s+(.*)", seg, re.I)
                words = (m2.group(1) if m2 else seg).strip()
            words = re.sub(r"\s+(na\s+(g[oó]r|d[oó][lł]|środ|srod|pocz|ko[nń]c)\w*|od\s+\d.*|przez\s+.*|z\s+(lewej|prawej)"
                           r"|(du[zż]|wielk|ma[lł])\w*|(" + "|".join(COLORS) + r")\w*)(\s|$).*$", "", words, flags=re.I)
        if not words:
            continue
        low = (seg.replace(m.group(0), " ") if m else seg.replace(words, " ")).lower()  # opcje spoza treści napisu
        t = {"text": words.replace(" / ", "\n"), "pos": "bottom", "color": "white", "size": 42, "anim": "fade",
             "start": 0.0, "end": None}
        if re.search(r"g[oó]r[aez]|u\s+g[oó]ry|na\s+g[oó]rze", low):
            t["pos"] = "top"
        elif re.search(r"środ|srod|centr", low):
            t["pos"] = "center"
        for k, v in COLORS.items():
            if re.search(k + r"\w*", low):
                t["color"] = v
                break
        if re.search(r"ogromn|bardzo\s+du[zż]", low):
            t["size"] = 72
        elif re.search(r"du[zż]|wielk", low):
            t["size"] = 58
        elif re.search(r"ma[lł]\w*", low):
            t["size"] = 28
        if re.search(r"z\s+lewej", low):
            t["anim"] = "left"
        elif re.search(r"z\s+prawej", low):
            t["anim"] = "right"
        m = re.search(r"od\s*" + _NUMS + r"\s*s\w*\s*do\s*" + _NUMS, low) or \
            re.search(_NUMS + r"\s*-\s*" + _NUMS + r"\s*s", low)
        if m:
            t["start"], t["end"] = _num(m.group(1)), _num(m.group(2))
        else:
            m = re.search(r"od\s*" + _NUMS + r"\s*s", low)
            if m:
                t["start"] = _num(m.group(1))
            m = re.search(r"przez\s*" + _NUMS + r"\s*s", low)
            if m:
                t["end"] = t["start"] + _num(m.group(1))
            if re.search(r"na\s+pocz", low):
                t["start"], t["end"] = 0.0, 2.0
            elif re.search(r"na\s+ko[nń]c", low) and dur:
                t["start"], t["end"] = max(0.0, dur - 2.0), dur
        out.append(t)
    return out


def video_size(studio, path):
    r = subprocess.run([studio.ffmpeg(), "-i", path], capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", r.stderr)
    return (int(m.group(1)), int(m.group(2))) if m else (512, 512)


def _drawtext(t, i, w, h, dur, still):
    """Jeden napis (jedna linijka) -> filtr drawtext (tekst i czcionka w plikach obok, ścieżki względne)."""
    size = t["size"] * h / 512
    size = int(min(size, w * 0.92 / max(1, t["longest"] * 0.56)))  # długi napis zmniejszamy, żeby się zmieścił
    border = max(2, size // 14)
    lh, k, n = size * 1.12, t["line"], t["lines"]  # kolejne linijki jednego napisu, ciasno pod sobą
    y = {"top": f"h*0.08+{k * lh:.1f}", "center": f"(h-{n * lh:.1f})/2+{k * lh:.1f}",
         "bottom": f"h*0.92-{n * lh:.1f}+{k * lh:.1f}"}[t["pos"]]
    x = "(w-tw)/2"
    parts = [f"fontfile=font.ttf", f"textfile=t{i}.txt", f"fontsize={size}", f"fontcolor={t['color']}",
             f"borderw={border}", f"bordercolor={BORDERS.get(t['color'], '0x111111')}",
             "shadowcolor=black@0.55", f"shadowx={max(1, size // 18)}", f"shadowy={max(1, size // 18)}",
             ]
    if not still:
        s = max(0.0, t["start"])
        e = min(dur, t["end"]) if t["end"] else dur
        e = max(e, s + 0.3)
        fade = min(0.4, (e - s) / 3)
        if t["anim"] in ("left", "right"):
            go = min(1.2, (e - s) / 2)
            if t["anim"] == "left":
                x = f"if(lt(t,{s + go:.2f}), -tw+((w-tw)/2+tw)*(t-{s:.2f})/{go:.2f}, (w-tw)/2)"
            else:
                x = f"if(lt(t,{s + go:.2f}), w-(w-(w-tw)/2)*(t-{s:.2f})/{go:.2f}, (w-tw)/2)"
            alpha = f"if(lt(t,{e - fade:.2f}),1,max(0,({e:.2f}-t)/{fade:.2f}))"
        else:
            alpha = (f"if(lt(t,{s + fade:.2f}),max(0,(t-{s:.2f})/{fade:.2f}),"
                     f"if(lt(t,{e - fade:.2f}),1,max(0,({e:.2f}-t)/{fade:.2f})))")
            if s <= 0.05:  # napis od początku: widać go od razu (ładna miniatura)
                alpha = f"if(lt(t,{e - fade:.2f}),1,max(0,({e:.2f}-t)/{fade:.2f}))" if e < dur - 0.05 else "1"
        parts += [f"enable='between(t,{s:.2f},{e:.2f})'", f"alpha='{alpha}'"]
    parts += [f"x='{x}'", f"y='{y}'"]
    return "drawtext=" + ":".join(parts)


def add_titles(studio, src, text):
    """Dodaje napisy do filmu albo obrazka. Zwraca (plik_wynikowy, miniatura, lista_napisów)."""
    still = kind_of(src) == "image"
    dur = None if still else duration(studio, src)
    titles = parse_titles(text, dur)
    if not titles:
        raise LocalError("Nie widzę treści napisu. Napisz np.: napis „kurczak.lonski.pl” złoty na dole.")
    run_id = local_ai.stamp()
    wd = work_dir(studio, run_id)
    font = next((f for f in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf",
                             r"C:\Windows\Fonts\arial.ttf") if os.path.exists(f)), None)
    if not font:
        raise LocalError("Nie znalazłem czcionki w C:\\Windows\\Fonts.")
    shutil.copy(font, os.path.join(wd, "font.ttf"))
    w, h = video_size(studio, src)
    lines = []  # napis z " / " -> osobne linijki
    for t in titles:
        rows = [x.strip() for x in t["text"].split("\n") if x.strip()]
        for k, row in enumerate(rows):
            lines.append(dict(t, text=row, line=k, lines=len(rows), longest=max(len(x) for x in rows)))
    for i, t in enumerate(lines):
        with open(os.path.join(wd, f"t{i}.txt"), "w", encoding="utf-8") as f:
            f.write(t["text"])
    vf = ",".join(_drawtext(t, i, w, h, dur, still) for i, t in enumerate(lines))
    if still:
        out = os.path.join(local_ai.images_dir(), f"chicken_napis_{run_id}.png")
        cmd = ["-i", os.path.abspath(src), "-vf", vf, "-frames:v", "1", out]
    else:
        out = os.path.join(local_ai.videos_dir(), f"chicken_napis_{run_id}.mp4")
        cmd = ["-i", os.path.abspath(src), "-vf", vf, "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p",
               "-c:a", "copy", "-movflags", "+faststart", out]
    r = subprocess.run([studio.ffmpeg(), "-y", "-v", "error"] + cmd, capture_output=True, text=True,
                       errors="replace", cwd=wd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not os.path.exists(out):
        raise LocalError("ffmpeg nie dodał napisu: " + r.stderr[-400:])
    shutil.rmtree(wd, ignore_errors=True)
    if still:
        return out, out, titles
    th = os.path.join(local_ai.videos_dir(), f"chicken_napis_{run_id}.png")
    t_mid = min(dur - 0.05, max(0.0, (titles[0]["start"] + (titles[0]["end"] or dur)) / 2))
    subprocess.run([studio.ffmpeg(), "-y", "-v", "error", "-ss", f"{t_mid:.2f}", "-i", out, "-frames:v", "1", th],
                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out, (th if os.path.exists(th) else None), titles
