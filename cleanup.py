# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Sprzatanie dysku: zawsze bezpieczne smieci (cache, duplikaty) + opcjonalnie wlasne wyniki
(zdjecia/filmy/modele 3D/robocze dzwieki). Kasuje NA STALE (bez kosza) - uzywac tylko po
potwierdzeniu uzytkownika."""
import os
import shutil

import local_ai


def _dir_size(path):
    total = 0
    if not os.path.isdir(path):
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _temp_paths(studio):
    """Foldery/pliki zawsze bezpieczne do skasowania: cache pip (odbudowuje sie sam przy
    kolejnej instalacji) i pobrane instalatory (juz uzyte, nie sa do niczego potrzebne).
    Celowo NIE ruszamy cache modeli AI (HuggingFace itp.) - nawet jesli sa tam zdublowane
    wersje, automatyczne zgadywanie ktora kasowac grozi zepsuciem dzialajacej muzyki/glosu."""
    paths = []
    pipcache = os.path.join(studio.dir, "pipcache")
    if os.path.isdir(pipcache):
        paths.append(pipcache)
    dl = os.path.join(studio.dir, "dl")
    if os.path.isdir(dl):
        for name in os.listdir(dl):
            if name.lower().endswith((".exe", ".msi", ".zip")):
                paths.append(os.path.join(dl, name))
    return paths


def scan(studio):
    """Zwraca {klucz: (etykieta, bajty, [sciezki do skasowania])}. 'temp' jest zawsze
    dolaczane przy czyszczeniu niezaleznie od wyboru checkboxow; reszta jest opcjonalna."""
    temp_paths = _temp_paths(studio)
    temp_bytes = sum(_dir_size(p) if os.path.isdir(p) else os.path.getsize(p) for p in temp_paths
                     if os.path.exists(p))
    out = {
        "temp": ("Pliki tymczasowe (cache pip, pobrane instalatory) - zawsze bezpieczne",
                temp_bytes, temp_paths),
        "obrazki": ("Zdjecia wygenerowane w Chicken AI", _dir_size(local_ai.media_dir("obrazki")),
                   [local_ai.media_dir("obrazki")]),
        "filmy": ("Filmy wygenerowane w Chicken AI", _dir_size(local_ai.media_dir("filmy")),
                 [local_ai.media_dir("filmy")]),
        "modele_3d": ("Modele 3D wygenerowane w Chicken AI", _dir_size(local_ai.media_dir("modele_3d")),
                     [local_ai.media_dir("modele_3d")]),
        "muzyka": ("Muzyka/piosenki/glos - pliki robocze (to, co NIE zostalo zapisane przyciskiem "
                  "'Zapisz' gdzie indziej, znika bezpowrotnie)",
                  _dir_size(os.path.join(local_ai.media_dir("studio"))),
                  [local_ai.media_dir("studio")]),
    }
    return out


def clean(studio, selected_keys):
    """Kasuje NA STALE (nie do kosza) 'temp' + kazda wybrana kategorie. Zwraca zwolnione bajty."""
    info = scan(studio)
    freed = 0
    keys = set(selected_keys) | {"temp"}
    for key in keys:
        if key not in info:
            continue
        _label, size, paths = info[key]
        for p in paths:
            if not os.path.exists(p):
                continue
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)
            except OSError:
                continue
        freed += size
    return freed
