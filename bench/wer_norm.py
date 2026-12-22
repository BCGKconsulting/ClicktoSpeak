"""Normalizacja tekstu do porównania WER w skryptach bench/: małe litery, słowa bez interpunkcji i jeden zapis liczb.

Whisper raz pisze liczbę cyframi, raz słownie („24 października” / „dwudziestego czwartego października”,
„the 24th of” / „the twenty-fourth of”), a wzorce ref_*.txt mają jeden z tych zapisów. Bez normalizacji taka różnica
liczyła się jako 1–3 błędy słów, choć treść jest ta sama (w pomiarze en_long: +1,6 p.p. WER tylko przez zapis daty).
Tu liczebniki PL i EN (główne i porządkowe, w zakresie dat, godzin i kwot do milionów) zamieniamy na cyfry, także
w zapisie mieszanym („5 milionów” = „pięć milionów”), godziny pełne i z zerem („15:00” = „piętnasta”, „10:05” =
„dziesiąta zero pięć”), a nazwy walut (zł/złotych, $/dollars) na jeden skrót.

Poza zakresem: rok po angielsku parami („twenty twenty-four” → „20 24”, nie „2024”) i „twelve hundred” (= 1200),
ułamki („półtora”, „1,5”, „2,5 miliona”), cyfry po mnożniku słownym („3 tysiące 500”), znaki „€” i „%” (giną przy podziale na słowa), „5 $” (dolar za liczbą),
„the”/„of” wokół daty („the 24th of October” vs „October 24”). „złoty” jako przymiotnik („złoty medal”) też staje się
„zł” — symetrycznie po obu stronach, więc nie psuje porównania.

Prosta tablica słów, bez zależności. Normalizacja jest symetryczna (wzorzec i wynik przechodzą tę samą drogę),
więc niejednoznaczne słowa („jeden z nich”, „one of”, „a second”) psują porównanie najwyżej tak samo po obu stronach.
"""
from __future__ import annotations

import re

WORD_RE = re.compile(r"\w+", re.UNICODE)
# „24th”, „1st”, „2nd”, „3rd” → „24”: liczebnik porządkowy cyframi po angielsku
ORDINAL_SUFFIX_RE = re.compile(r"^(\d+)(st|nd|rd|th)$")
# „$2,500” → „2,500 dollars”: znak waluty ginie przy podziale na słowa, a słownie zostaje „dollars”
DOLLAR_RE = re.compile(r"\$\s*(\d[\d,.]*)")
GROUP_DIGITS = 3  # „2 500” / „2,500”: grupa tysięcy po separatorze ma dokładnie 3 cyfry

_ADJ_Y = ("y", "a", "e", "ego", "ej", "emu", "ym", "ą", "ych", "ymi")  # odmiana „czwarty”
_ORD_2 = ("drugi", "druga", "drugie", "drugiego", "drugiej", "drugiemu", "drugim", "drugą", "drugich", "drugimi")
_ORD_3 = ("trzeci", "trzecia", "trzecie", "trzeciego", "trzeciej", "trzeciemu", "trzecim", "trzecią", "trzecich",
          "trzecimi")
# Waluta: „2500 zł” i „dwa tysiące pięćset złotych” to ta sama kwota; odmiana i skrót nie mogą być błędem słowa.
CURRENCY = {**dict.fromkeys(("zł", "złoty", "złote", "złotych", "złotego", "złotemu", "złotym", "pln"), "zł"),
            **dict.fromkeys(("dollar", "dollars", "dolar", "dolary", "dolarów", "dolara", "usd"), "usd"),
            **dict.fromkeys(("euro", "eur"), "eur")}


def _table() -> dict[str, int]:
    t: dict[str, int] = {}

    def add(value: int, *forms: str) -> None:
        for f in forms:
            t[f] = value

    # --- polski: liczebniki główne (formy przypadków spotykane w datach, godzinach i kwotach)
    add(0, "zero")
    add(1, "jeden", "jedna", "jedno", "jednego", "jednej", "jednemu", "jednym", "jedną")
    add(2, "dwa", "dwie", "dwóch", "dwu", "dwom", "dwoma", "dwiema")
    add(3, "trzy", "trzech", "trzem", "trzema")
    add(4, "cztery", "czterech", "czterem", "czterema")
    add(5, "pięć", "pięciu", "pięcioma")
    add(6, "sześć", "sześciu", "sześcioma")
    add(7, "siedem", "siedmiu", "siedmioma")
    add(8, "osiem", "ośmiu", "ośmioma")
    add(9, "dziewięć", "dziewięciu", "dziewięcioma")
    for v, nom, gen in ((10, "dziesięć", "dziesięciu"), (11, "jedenaście", "jedenastu"), (12, "dwanaście", "dwunastu"),
                        (13, "trzynaście", "trzynastu"), (14, "czternaście", "czternastu"),
                        (15, "piętnaście", "piętnastu"), (16, "szesnaście", "szesnastu"),
                        (17, "siedemnaście", "siedemnastu"), (18, "osiemnaście", "osiemnastu"),
                        (19, "dziewiętnaście", "dziewiętnastu"), (20, "dwadzieścia", "dwudziestu"),
                        (30, "trzydzieści", "trzydziestu"), (40, "czterdzieści", "czterdziestu"),
                        (50, "pięćdziesiąt", "pięćdziesięciu"), (60, "sześćdziesiąt", "sześćdziesięciu"),
                        (70, "siedemdziesiąt", "siedemdziesięciu"), (80, "osiemdziesiąt", "osiemdziesięciu"),
                        (90, "dziewięćdziesiąt", "dziewięćdziesięciu"), (100, "sto", "stu"),
                        (200, "dwieście", "dwustu"), (300, "trzysta", "trzystu"), (400, "czterysta", "czterystu"),
                        (500, "pięćset", "pięciuset"), (600, "sześćset", "sześciuset"),
                        (700, "siedemset", "siedmiuset"), (800, "osiemset", "ośmiuset"),
                        (900, "dziewięćset", "dziewięciuset")):
        add(v, nom, gen)
    add(1000, "tysiąc", "tysiąca", "tysiące", "tysięcy", "tysiącem", "tysiącach")
    add(1_000_000, "milion", "miliona", "miliony", "milionów", "milionem", "milionach")
    # --- polski: liczebniki porządkowe (daty: „dwudziestego czwartego”, godziny: „o piętnastej”)
    for v, stem in ((1, "pierwsz"), (4, "czwart"), (5, "piąt"), (6, "szóst"), (7, "siódm"), (8, "ósm"),
                    (9, "dziewiąt"), (10, "dziesiąt"), (11, "jedenast"), (12, "dwunast"), (13, "trzynast"),
                    (14, "czternast"), (15, "piętnast"), (16, "szesnast"), (17, "siedemnast"), (18, "osiemnast"),
                    (19, "dziewiętnast"), (20, "dwudziest"), (30, "trzydziest"), (40, "czterdziest"),
                    (50, "pięćdziesiąt"), (60, "sześćdziesiąt"), (70, "siedemdziesiąt"), (80, "osiemdziesiąt"),
                    (90, "dziewięćdziesiąt"), (100, "setn"), (1000, "tysięczn")):
        add(v, *(stem + e for e in _ADJ_Y))
    add(2, *_ORD_2)
    add(3, *_ORD_3)
    # --- angielski: główne i porządkowe
    for v, card, ordn in ((0, "zero", None), (1, "one", "first"), (2, "two", "second"), (3, "three", "third"),
                          (4, "four", "fourth"), (5, "five", "fifth"), (6, "six", "sixth"), (7, "seven", "seventh"),
                          (8, "eight", "eighth"), (9, "nine", "ninth"), (10, "ten", "tenth"),
                          (11, "eleven", "eleventh"), (12, "twelve", "twelfth"), (13, "thirteen", "thirteenth"),
                          (14, "fourteen", "fourteenth"), (15, "fifteen", "fifteenth"), (16, "sixteen", "sixteenth"),
                          (17, "seventeen", "seventeenth"), (18, "eighteen", "eighteenth"),
                          (19, "nineteen", "nineteenth"), (20, "twenty", "twentieth"), (30, "thirty", "thirtieth"),
                          (40, "forty", "fortieth"), (50, "fifty", "fiftieth"), (60, "sixty", "sixtieth"),
                          (70, "seventy", "seventieth"), (80, "eighty", "eightieth"), (90, "ninety", "ninetieth"),
                          (100, "hundred", "hundredth"), (1000, "thousand", "thousandth"),
                          (1_000_000, "million", "millionth")):
        add(v, card, *((ordn,) if ordn else ()))
    add(1000, "thousands")
    add(1_000_000, "millions")
    return t


NUMBER_WORDS = _table()
MULTIPLIERS = {1000, 1_000_000}
EN_HUNDRED = {"hundred", "hundredth"}  # po angielsku „hundred” mnoży poprzednią cyfrę („two hundred”)
JOINERS = {"and"}  # „two hundred and five”: „and” w środku liczby nie jest osobnym słowem


class _Number:
    """Składanie jednej liczby ze słów: setki, dziesiątki, jedności i mnożniki (tysiąc, milion)."""

    def __init__(self):
        self.total = 0      # część już pomnożona przez tysiąc/milion
        self.group = 0      # bieżąca grupa poniżej tysiąca
        self.slots = set()  # zajęte miejsca w grupie: hundreds, tens, units
        self.last_mult = None
        self.used = False

    def accepts(self, v: int, word: str) -> bool:
        if v in MULTIPLIERS:
            return self.last_mult is None or v < self.last_mult
        if word in EN_HUNDRED:
            return "hundreds" not in self.slots and "tens" not in self.slots and self.group < 10
        if not self.used:
            return True
        if v == 0:
            return False
        if v >= 100:
            return not self.slots
        if v >= 10:  # dziesiątki i „naście”: wolne muszą być i dziesiątki, i jedności
            return "tens" not in self.slots and "units" not in self.slots
        return "units" not in self.slots

    def add(self, v: int, word: str) -> None:
        self.used = True
        if v in MULTIPLIERS:
            self.total += (self.group or 1) * v
            self.group, self.slots, self.last_mult = 0, set(), v
        elif word in EN_HUNDRED:
            self.group = (self.group or 1) * 100
            self.slots = {"hundreds"}
        else:
            self.group += v
            self.slots.add("hundreds" if v >= 100 else "tens" if v >= 20 else "units")
            if 10 <= v < 20:
                self.slots.add("tens")  # „piętnaście” zajmuje dziesiątki i jedności naraz

    def value(self) -> str:
        return str(self.total + self.group)


def _numbers_to_digits(tokens: list[str]) -> list[str]:
    out: list[str] = []
    num: _Number | None = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        v = NUMBER_WORDS.get(tok)
        if v is None and num is not None and tok in JOINERS and i + 1 < len(tokens):
            nxt = NUMBER_WORDS.get(tokens[i + 1])
            # „and” łączy tylko setki/tysiące z dalszą częścią („two hundred and five”), gdy dziesiątki i jedności są wolne
            free = "tens" not in num.slots and "units" not in num.slots
            if nxt is not None and nxt < 100 and ("hundreds" in num.slots or num.last_mult) and free:
                i += 1
                continue
        if tok == "zero" and i + 1 < len(tokens) and 1 <= NUMBER_WORDS.get(tokens[i + 1], 0) <= 9 \
                and (num is not None or (out and out[-1].isdigit())):
            i += 1  # „dziesiąta zero pięć” = „10:05”: zero w minutach to zapis, nie osobna liczba
            continue
        if v in MULTIPLIERS and num is None and out and out[-1].isdigit() and len(out[-1]) <= GROUP_DIGITS \
                and not out[-1].startswith("0"):
            num = _Number()  # cyfra + mnożnik słowny: „5 milionów” = „pięć milionów”
            num.add(int(out.pop()), "")
        if v is None:
            if num is not None:
                out.append(num.value())
                num = None
            out.append(tok)
        else:
            if num is not None and not num.accepts(v, tok):
                out.append(num.value())
                num = None
            if num is None:
                num = _Number()
            num.add(v, tok)
        i += 1
    if num is not None:
        out.append(num.value())
    return out


def _join_digit_groups(tokens: list[str]) -> list[str]:
    """„2 500” i „2,500” (po podziale na słowa: „2”, „500”) → „2500”; „15:30” zostaje dwiema liczbami (2 cyfry)."""
    out: list[str] = []
    grouped = False  # czy out[-1] powstał z łączenia grup — wtedy może przyjąć kolejną („2 500 000”)
    for tok in tokens:
        prev = out[-1] if out else ""
        head = prev.isdigit() and not prev.startswith("0") and (len(prev) <= GROUP_DIGITS or grouped)
        if head and tok.isdigit() and len(tok) == GROUP_DIGITS:
            out[-1] += tok
            grouped = True
        else:
            out.append(tok)
            grouped = False
    return out


def words(text: str) -> list[str]:
    """Słowa do WER: małe litery, bez interpunkcji, liczby jako cyfry."""
    text = DOLLAR_RE.sub(lambda m: m.group(1) + " dollars", text.lower())
    raw = WORD_RE.findall(text)
    # „15:00” = „piętnasta”: pełna godzina zapisana cyframi ma minuty „00”, słownie ich nie ma
    raw = [t for k, t in enumerate(raw) if not (t == "00" and k > 0 and raw[k - 1].isdigit())]
    tokens = [CURRENCY.get(t, ORDINAL_SUFFIX_RE.sub(r"\1", t)) for t in raw]
    # zero wiodące po złączeniu grup („8:05” = „ósma pięć”; „2 050” to już „2050”)
    return [t.lstrip("0") or "0" if t.isdigit() else t for t in _join_digit_groups(_numbers_to_digits(tokens))]
