# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Zabawne, zmieniające się teksty i animowana kropkowana 'kręcąca się' ikonka dla każdej akcji w aplikacji."""
import random
import time

PHRASES = {
    "studio": ["Kurczak rozgrzewa studio", "Rozwalam system... w dobrym sensie", "Budzę karty graficzne z drzemki",
               "Kurczak dosypuje ziarna do silnika", "Podłączam kable, których nie ma", "Odpalam turbosilnik grzebienia",
               "Karta graficzna robi rozgrzewkę", "Ładuję tony pikseli do wiaderka"],
    "prompt": ["Gemini pisze prompt", "Tłumaczę z ludzkiego na obrazkowy", "Gemini szuka właściwych słów",
               "Kurczak dyktuje, Gemini zapisuje", "Dodaję szczyptę magii do opisu", "Wyciskam z opisu sam sok",
               "Pytam muzę o najlepsze przymiotniki"],
    "draw": ["Z szumu wyłania się obraz", "Kurczak macza pędzel w pikselach", "Piksele ustawiają się w kolejce",
             "Liczę każdy włosek i piórko", "Szum zamienia się w sztukę", "Rozwalam chaos, składam obraz",
             "Karta graficzna się poci, ale rysuje"],
    "paint": ["AI poprawia zamalowane", "Kurczak maże po Twoim dziele", "Zamalowane znika, pojawia się nowe",
              "Maluję tam, gdzie pokazałeś", "Czarna magia na zamalowanym kawałku"],
    "film": ["Kurczak kręci klatki", "Reżyser kurczak woła: akcja!", "Rozwalam rzeczywistość na klatki",
             "Skręcam taśmę filmową", "Statyści dostali kawę", "Montażysta pije już trzecią kawę",
             "Kręcę jeszcze jedno ujęcie, na pewno ostatnie", "Pędzę z 24 klatkami na sekundę"],
    "music": ["Kurczak stroi instrumenty", "Rozwalam ciszę na nuty", "Perkusista kurczak łapie rytm",
              "Basista szuka właściwej struny", "Układam nuty w kolejce", "Orkiestra ćwiczy na zapleczu",
              "Mieszam dźwięki w kotle"],
    "voice": ["Kurczak ćwiczy dykcję", "Lektor pije wodę z miodem", "Przecinam gardło szumom i czkawce",
              "Głoski ustawiają się w szeregu", "Nagrywam na żywo z kurnika", "Rozgrzewam struny głosowe"],
    "song": ["Kurczak pisze hit", "Wokalista szuka najwyższego C", "Rozwalam listy przebojów od środka",
             "Gitarzysta strzela solówką", "Chórek kur ćwiczy refren", "Wokal łapie oddech przed refrenem",
             "Mastering w toku, mikrofon na 11"],
    "install": ["Kurczak pakuje walizki z modelami", "Pobieram gigabajty ziarna", "Instaluję, a kurczak pilnuje",
                "Rozpakowuję sprzęt z kartonów", "Kable, cegiełki, magiczne pliki"],
    "generic": ["Kurczak pracuje", "Chwileczkę, kurczak myśli", "Rozwalam system... w dobrym sensie",
                "Ziarna liczone, zaraz będzie"],
}
SPIN = "◐◓◑◒"


class Fun:
    """Obiekt na jedną akcję: text() zwraca animowany tekst ('◐ Kurczak kręci klatki...')."""

    def __init__(self, kind="generic", every=3.0):
        self.kind = kind if kind in PHRASES else "generic"
        self.every = every
        self.t0 = time.time()
        self._pool = []

    def phrase(self):
        k = int((time.time() - self.t0) / self.every)
        if not self._pool or k != getattr(self, "_k", -1):
            if not self._pool:
                self._pool = random.sample(PHRASES[self.kind], len(PHRASES[self.kind]))
            self._k = k
            self._cur = self._pool[k % len(self._pool)]
        return self._cur

    def text(self):
        t = time.time() - self.t0
        return f"{SPIN[int(t * 6) % 4]} {self.phrase()}{'.' * (int(t * 2.5) % 4)}"


def kind_for(status):
    """Rodzaj animacji wynikający z tekstu stanu (np. 'Uruchamiam studio...' -> studio)."""
    s = (status or "").lower()
    if s.startswith("uruchamiam") or "studio" in s[:25]:
        return "studio"
    if "prompt" in s or s.startswith("✍") or "tłumaczę" in s:
        return "prompt"
    if "maluje klatkę" in s or "przer" in s:
        return "paint"
    if "rysuje" in s or "szum" in s:
        return "draw"
    if "pobieram" in s or "instaluj" in s:
        return "install"
    return None
