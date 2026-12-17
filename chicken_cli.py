# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""
Chicken AI CLI - generowanie obrazow, filmow, modeli 3D, muzyki, piosenek i glosu BEZ otwierania
okna aplikacji. Mysli dla agentow/skryptow (np. Claude Code), ktore chca zlecic Chicken AI
konkretne zadanie z linii polecen, jednym wywolaniem, i dostac z powrotem sciezke pliku.

Uzywa tego samego studia (ComfyUI) i tych samych silnikow co aplikacja z oknem - wlacza je
w razie potrzeby (pierwsze uruchomienie moze chwile potrwac) i gasi po skonczonej pracy, jesli
samo je wlaczylo.

Przyklady:
  python chicken_cli.py image "kurczak w zlotej zbroi na tle zamku"
  python chicken_cli.py image "a brave white rooster in golden armor, castle background" --no-translate
  python chicken_cli.py edit-image zamek.png "dodaj zlote kopuly i nocne niebo z gwiazdami" --strength 0.5
  python chicken_cli.py image-film zamek.png "chmury plyna po niebie, kamera powoli jedzie w przod" --seconds 2
  python chicken_cli.py mesh "kurczak w zbroi, figurka" --resolution 1536
  python chicken_cli.py mesh --image figurka.png
  python chicken_cli.py film "trzy kurczaki wyruszaja z wioski by pokonac smoka" --seconds 30 --music --voice
  python chicken_cli.py film "scena 1 | scena 2 | scena 3" --no-translate
  python chicken_cli.py music "wesola, chwytliwa muzyka 8-bit" --seconds 20
  python chicken_cli.py song "piosenka o kurczakach budujacych zamek" --seconds 60
  python chicken_cli.py voice "Czesc, tu kurczak!" --voice gosia

Model 3D (polecenie 'mesh') potrzebuje Hunyuan3D 2.0 (4,6 GB), pobierz go raz w aplikacji
(Studio -> Model 3D -> Pobierz model) - CLI sam go nie pobiera.

Kazda komenda na koncu drukuje JEDNA linie JSON w stdout, np.:
  {"ok": true, "file": "D:\\...\\chicken_local_20261211_120000.png"}
  {"ok": false, "error": "..."}
Wszystko inne (postep) idzie do stderr, zeby JSON na stdout latwo wyciagnac skryptem.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_ai  # noqa: E402
import audio_ai  # noqa: E402


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def status(x):
    # callbacki aplikacji wolaja status(str) albo status((tekst, procent)) zaleznie od miejsca
    t = x[0] if isinstance(x, tuple) else x
    log(str(t))


def tick(*_a, **_k):
    pass  # szczegolowy postep (klatka po klatce) pomijamy w CLI - liczy sie wynik koncowy


def english_scenes(text, n, translate):
    """Opis (polski albo gotowe angielskie sceny oddzielone |) -> lista promptow do SD."""
    parts = local_ai.split_parts(text)
    if len(parts) > 1 and all(local_ai.is_english_prompt(p) for p in parts):
        return [local_ai.fix_prompt(p) for p in parts][:n] if n else [local_ai.fix_prompt(p) for p in parts]
    if not translate:
        # bez tlumaczenia: traktuj kazdy fragment (albo caly tekst, jesli jeden) jako gotowy prompt
        return (parts if len(parts) > 1 else [text])[:n] if n else (parts if len(parts) > 1 else [text])
    import ollama_ai
    if not ollama_ai.available():
        raise SystemExit("Potrzebny tlumacz opisu: uruchom Ollama (ollama serve) albo podaj gotowe angielskie "
                         "sceny oddzielone '|' z flaga --no-translate.")
    model = ollama_ai.DEFAULT_MODEL
    prompt = local_ai.SCENE_PROMPT.format(text=" | ".join(parts) if len(parts) > 1 else text, n=n or len(parts) or 1)
    raw = ollama_ai.ask(model, prompt, status=status)
    lines = local_ai.clean_lines(raw)
    if not lines:
        raise SystemExit("Model nie zwrocil scen - sprobuj ponownie albo podaj gotowy prompt z --no-translate.")
    lines = local_ai.fit_scenes(lines, n) if n else lines
    return [local_ai.fix_prompt(x) for x in lines]


def english_image_prompt(text, translate):
    if not translate or local_ai.is_english_prompt(text):
        return local_ai.fix_prompt(text)
    import ollama_ai
    if not ollama_ai.available():
        raise SystemExit("Potrzebny tlumacz opisu: uruchom Ollama (ollama serve) albo podaj gotowy angielski "
                         "prompt z flaga --no-translate.")
    raw = ollama_ai.ask(ollama_ai.DEFAULT_MODEL, local_ai.IMAGE_PROMPT.format(text=text), status=status)
    lines = local_ai.clean_lines(raw)
    return local_ai.fix_prompt(lines[0] if lines else text)


def get_studio(args):
    studio = local_ai.Studio(local_ai.find_studio(getattr(args, "studio_dir", None)))
    log("Sprawdzam studio (ComfyUI)...")
    studio.ensure_running(status=status)
    return studio


def maybe_stop(studio, keep):
    # studio.stop() gasi TYLKO proces, ktory ten CLI sam wlaczyl (studio.proc) - jesli aplikacja z oknem
    # juz je uruchomila wczesniej, stop() nic nie robi, wiec nie przerwie cudzej pracy.
    if not keep:
        log("Gasze studio (jesli to ten CLI je wlaczyl)...")
        studio.stop()


def cmd_image(args):
    studio = get_studio(args)
    try:
        prompt = english_image_prompt(args.text, not args.no_translate)
        log(f"Prompt: {prompt}")
        path = local_ai.make_local_image(studio, prompt, status=status)
        return {"ok": True, "file": path, "prompt": prompt}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_edit_image(args):
    studio = get_studio(args)
    try:
        if not os.path.exists(args.image):
            raise SystemExit(f"Nie znaleziono pliku: {args.image}")
        prompt = english_image_prompt(args.text, not args.no_translate)
        log(f"Prompt: {prompt}")
        path = local_ai.make_local_image_edit(studio, args.image, prompt, denoise=args.strength, status=status)
        return {"ok": True, "file": path, "prompt": prompt}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_image_film(args):
    studio = get_studio(args)
    try:
        if not os.path.exists(args.image):
            raise SystemExit(f"Nie znaleziono pliku: {args.image}")
        prompt = english_image_prompt(args.text, not args.no_translate) if args.text else "slow gentle motion"
        log(f"Prompt ruchu: {prompt}")
        path, thumb = local_ai.make_local_video_from_image(studio, args.image, prompt, seconds=args.seconds,
                                                            denoise=args.strength, status=status)
        return {"ok": True, "file": path, "thumb": thumb, "prompt": prompt}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_mesh(args):
    studio = get_studio(args)
    try:
        if not local_ai.hunyuan3d_ready(studio):
            raise SystemExit("Model Hunyuan3D 2.0 (4,6 GB) nie jest pobrany. Pobierz go raz w aplikacji "
                             "(Studio -> Model 3D -> Pobierz model) albo recznie pod models/checkpoints/"
                             f"{local_ai.HUNYUAN3D_CKPT} z {local_ai.HUNYUAN3D_URL}")
        src_image = args.image
        prompt_used = None
        if not src_image:
            if not args.text:
                raise SystemExit("Podaj --image (gotowy obraz) albo opis tekstowy (najpierw wygeneruje z niego "
                                 "obraz, potem model 3D).")
            prompt_used = english_image_prompt(args.text, not args.no_translate)
            log(f"Prompt obrazu bazowego: {prompt_used}")
            src_image = local_ai.make_local_image(studio, prompt_used, status=status)
            log(f"Obraz bazowy: {src_image}")
        elif not os.path.exists(src_image):
            raise SystemExit(f"Nie znaleziono pliku: {src_image}")
        path = local_ai.make_local_mesh(studio, src_image, status=status, resolution=args.resolution)
        return {"ok": True, "file": path, "source_image": src_image, "prompt": prompt_used}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_film(args):
    studio = get_studio(args)
    try:
        n = args.scenes or max(1, round(args.seconds / local_ai.SCENE_SECONDS))
        scenes = english_scenes(args.text, n, not args.no_translate)
        log(f"{len(scenes)} scen:")
        for i, s in enumerate(scenes, 1):
            log(f"  {i}. {s}")
        path, thumb = local_ai.make_local_film(studio, scenes, status=status,
                                               backend=args.engine if args.engine != "auto" else None)
        out = {"ok": True, "file": path, "thumb": thumb, "scenes": scenes}
        if args.music or args.voice:
            out["note"] = ("Dzwiek (muzyka/lektor) na razie dograj recznie w aplikacji (Studio -> Film), "
                           "CLI generuje sam obraz.")
        return out
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_music(args):
    studio = get_studio(args)
    try:
        prompt = args.text if args.no_translate or local_ai.is_english_prompt(args.text) else None
        if prompt is None:
            import ollama_ai
            if not ollama_ai.available():
                raise SystemExit("Potrzebny tlumacz opisu muzyki: uruchom Ollama albo podaj angielski opis "
                                 "z --no-translate.")
            raw = ollama_ai.ask(ollama_ai.DEFAULT_MODEL,
                                "Przetlumacz na angielski, jedno zdanie, styl muzyczny do MusicGen (gatunek, "
                                f"nastroj, instrumenty, tempo): {args.text}", status=status)
            prompt = (local_ai.clean_lines(raw) or [args.text])[0]
        log(f"Prompt muzyki: {prompt}")
        out_wav = os.path.join(local_ai.media_dir("studio"), "audio", f"cli_music_{local_ai.stamp()}.wav")
        os.makedirs(os.path.dirname(out_wav), exist_ok=True)
        audio_ai.music(studio, prompt, args.seconds, out_wav, status=status, hyper=args.hyper)
        return {"ok": True, "file": out_wav, "prompt": prompt}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_song(args):
    studio = get_studio(args)
    try:
        if not audio_ai.song_ready(studio) and not args.hyper:
            raise SystemExit("Model ACE-Step nie jest pobrany. Pobierz go raz w aplikacji (Studio -> Piosenka) "
                             "albo uzyj --hyper (ACE-Step 1.5, pobiera sie automatycznie).")
        lang = "polskim" if args.lang == "pl" else "angielskim"
        if args.lyrics:
            tags, lyrics = args.tags or "pop, catchy, upbeat, drums, piano, female vocal, 115 bpm", args.lyrics
        else:
            import ollama_ai
            if not ollama_ai.available():
                raise SystemExit("Potrzebne AI do napisania tekstu: uruchom Ollama albo podaj wlasny tekst "
                                 "przez --lyrics i styl przez --tags.")
            raw = ollama_ai.ask(ollama_ai.DEFAULT_MODEL, audio_ai.song_text_prompt(args.text, args.seconds, lang),
                                status=status)
            tags, lyrics = audio_ai.parse_song(raw)
            if args.tags:
                tags = args.tags
        log(f"Styl: {tags}")
        log(f"Tekst:\n{lyrics}")
        out_mp3 = os.path.join(local_ai.media_dir("studio"), "audio", f"cli_song_{local_ai.stamp()}.mp3")
        os.makedirs(os.path.dirname(out_mp3), exist_ok=True)
        audio_ai.song(studio, tags, lyrics, args.seconds, out_mp3, status=status, tick=tick, hyper=args.hyper,
                      lang=args.lang)
        return {"ok": True, "file": out_mp3, "tags": tags, "lyrics": lyrics}
    finally:
        maybe_stop(studio, args.keep_studio)


def cmd_voice(args):
    studio = get_studio(args)
    try:
        out_wav = os.path.join(local_ai.media_dir("studio"), "audio", f"cli_voice_{local_ai.stamp()}.wav")
        os.makedirs(os.path.dirname(out_wav), exist_ok=True)
        audio_ai.tts(studio, args.text, out_wav, voice=args.voice, status=status, speed=args.speed, hyper=args.hyper)
        return {"ok": True, "file": out_wav}
    finally:
        maybe_stop(studio, args.keep_studio)


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--studio-dir", help="Folder studia (domyslnie: wykryty automatycznie, jak w aplikacji)")
    common.add_argument("--keep-studio", action="store_true",
                        help="Nie gasz studia po zadaniu, nawet jesli ten CLI je wlaczyl (przyda sie przy kilku "
                             "wywolaniach pod rzad)")
    # --studio-dir/--keep-studio dzialaja i przed, i po nazwie podkomendy (np. 'image ... --keep-studio')
    p = argparse.ArgumentParser(description="Chicken AI - generowanie z linii polecen, bez okna aplikacji.",
                                parents=[common])
    sub = p.add_subparsers(dest="cmd", required=True)

    im = sub.add_parser("image", help="Jeden obrazek", parents=[common])
    im.add_argument("text", help="Opis po polsku (domyslnie tlumaczony) albo gotowy angielski prompt")
    im.add_argument("--no-translate", action="store_true", help="Opis jest juz gotowym angielskim promptem")
    im.set_defaults(fn=cmd_image)

    ei = sub.add_parser("edit-image", help="Obraz -> obraz (zmiana istniejacego obrazka wg opisu)",
                        parents=[common])
    ei.add_argument("image", help="Sciezka do obrazu wejsciowego")
    ei.add_argument("text", help="Co zmienic/dodac, po polsku albo angielsku")
    ei.add_argument("--strength", type=float, default=0.5,
                    help="0.15-0.35 = drobna korekta, 0.5-0.7 = spora przerobka, ~1.0 = prawie nowy obraz "
                         "(domyslnie 0.5)")
    ei.add_argument("--no-translate", action="store_true")
    ei.set_defaults(fn=cmd_edit_image)

    ifm = sub.add_parser("image-film", help="Obraz -> krotki film (AnimateDiff, bez dodatkowych modeli)",
                         parents=[common])
    ifm.add_argument("image", help="Sciezka do obrazu wejsciowego (pierwsza klatka)")
    ifm.add_argument("text", nargs="?", default="",
                     help="Opis ruchu/kamery (opcjonalny, po polsku albo angielsku)")
    ifm.add_argument("--seconds", type=float, default=2, help="Dlugosc w sekundach (domyslnie 2)")
    ifm.add_argument("--strength", type=float, default=0.75,
                     help="Jak bardzo AI odchodzi od obrazu przy animowaniu (domyslnie 0.75; nizej = wierniej "
                          "trzyma sie obrazu, mniej ruchu)")
    ifm.add_argument("--no-translate", action="store_true")
    ifm.set_defaults(fn=cmd_image_film)

    me = sub.add_parser("mesh", help="Model 3D (.glb) z tekstu albo obrazu (Hunyuan3D 2.0)", parents=[common])
    me.add_argument("text", nargs="?", default="",
                    help="Opis obiektu (najpierw wygeneruje obraz, potem model 3D); pomin, jesli dajesz --image")
    me.add_argument("--image", help="Gotowy obraz jako podstawa modelu 3D (zamiast opisu)")
    me.add_argument("--resolution", type=int, default=1536,
                    help="Gestosc siatki 3D: wyzej = dokladniej, ale wiecej VRAM i czasu (domyslnie 1536; "
                         "producent zaleca 3072 na mocniejszych kartach)")
    me.add_argument("--no-translate", action="store_true")
    me.set_defaults(fn=cmd_mesh)

    fi = sub.add_parser("film", help="Krotki film (AnimateDiff/LTX/Wan)", parents=[common])
    fi.add_argument("text", help="Opis po polsku, albo sceny po angielsku oddzielone '|'")
    fi.add_argument("--seconds", type=float, default=10, help="Dlugosc w sekundach (domyslnie 10)")
    fi.add_argument("--scenes", type=int, help="Liczba scen wprost (nadpisuje --seconds)")
    fi.add_argument("--engine", choices=["auto", "animatediff", "ltx", "wan"], default="auto",
                    help="Silnik filmu (domyslnie: najlepszy dostepny)")
    fi.add_argument("--no-translate", action="store_true", help="Tekst to juz gotowe angielskie sceny")
    fi.add_argument("--music", action="store_true", help="(obecnie informacyjne - patrz note w wyniku)")
    fi.add_argument("--voice", action="store_true", help="(obecnie informacyjne - patrz note w wyniku)")
    fi.set_defaults(fn=cmd_film)

    mu = sub.add_parser("music", help="Instrumentalna muzyka (MusicGen)", parents=[common])
    mu.add_argument("text", help="Opis muzyki, po polsku albo angielsku")
    mu.add_argument("--seconds", type=float, default=15, help="Dlugosc w sekundach (max 30, bez --hyper)")
    mu.add_argument("--no-translate", action="store_true")
    mu.add_argument("--hyper", action="store_true", help="Najwiekszy model, jaki udzwignie karta")
    mu.set_defaults(fn=cmd_music)

    so = sub.add_parser("song", help="Piosenka ze spiewem (ACE-Step)", parents=[common])
    so.add_argument("text", help="O czym ma byc piosenka (jesli bez --lyrics - AI napisze tekst)")
    so.add_argument("--seconds", type=float, default=60, help="Dlugosc w sekundach")
    so.add_argument("--lang", choices=["pl", "en"], default="pl", help="Jezyk tekstu")
    so.add_argument("--lyrics", help="Wlasny tekst (z [verse]/[chorus]) zamiast pisania przez AI")
    so.add_argument("--tags", help="Wlasny styl (np. 'pop, upbeat, female vocal, 120 bpm')")
    so.add_argument("--hyper", action="store_true", help="ACE-Step 1.5 (lepsza jakosc, pobiera sie przy pierwszym "
                                                          "uzyciu)")
    so.set_defaults(fn=cmd_song)

    vo = sub.add_parser("voice", help="Lektor (Piper / XTTS)", parents=[common])
    vo.add_argument("text", help="Tekst do przeczytania (po polsku)")
    vo.add_argument("--voice", default="gosia", help="Glos (domyslnie gosia)")
    vo.add_argument("--speed", type=float, default=1.0, help="Tempo (0.6-1.6, domyslnie 1.0)")
    vo.add_argument("--hyper", action="store_true", help="XTTS v2 (bardziej naturalny glos)")
    vo.set_defaults(fn=cmd_voice)

    args = p.parse_args()
    t0 = time.time()
    try:
        result = args.fn(args)
        result["seconds_taken"] = round(time.time() - t0, 1)
        print(json.dumps(result, ensure_ascii=False))
    except SystemExit as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
