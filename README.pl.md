# ClicktoSpeak

[English](README.md) · Polski

Dyktowanie w Windows, lokalnie na Twoim komputerze: przytrzymaj klawisz, mów, a tekst trafi do aktywnego okna albo
do schowka.

**Wymagania:** Windows 11, Python 3.11 (64-bit), ok. 4 GB miejsca na dysku; zalecana karta NVIDIA, działa też na
samym procesorze (wolniej).

**Szybki start:**

1. Zainstaluj Pythona 3.11: `winget install -e --id Python.Python.3.11`
2. Pobierz repozytorium (*Code → Download ZIP*) i rozpakuj je, np. do `%LOCALAPPDATA%\ClicktoSpeak`.
3. W tym katalogu uruchom `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1` i na każde
   pytanie naciśnij Enter.

Zbudował Mateusz Kaczmarek · [BCGK](https://bcgkconsulting.com) (Business Consulting Mateusz Kaczmarek).
Za darmo, na licencji MIT.

> Potrzebujesz wersji dopasowanej do swojego zespołu? [Napisz](https://bcgkconsulting.com/pl/clicktospeak/#contact).
> [Powiadom mnie o nowościach](https://bcgkconsulting.com/pl/clicktospeak/#updates)

## Spis treści

[Co to jest](#co-to-jest) · [Funkcje](#funkcje) · [Wymagania sprzętowe](#wymagania-sprzętowe) ·
[Instalacja](#instalacja) · [Pierwsze uruchomienie i klawisze](#pierwsze-uruchomienie-i-klawisze) ·
[Słownik nazw](#słownik-nazw) · [Konfiguracja](#konfiguracja) · [Prywatność i zapora](#prywatność-i-zapora) ·
[Korekta AI (opcjonalna)](#korekta-ai-opcjonalna) · [Rozwiązywanie problemów](#rozwiązywanie-problemów) ·
[Odinstalowanie](#odinstalowanie) · [Licencje](#licencje) · [Dla kontrybutorów](#dla-kontrybutorów)

## Co to jest

ClicktoSpeak to dyktowanie push-to-talk, które działa w całości na Twoim komputerze. Nagrywa z mikrofonu do
pamięci, przepisuje mowę modelem Whisper ([faster-whisper](https://github.com/SYSTRAN/faster-whisper) /
CTranslate2) i wstawia tekst do schowka i małego okienka z wynikiem albo wkleja go od razu do aktywnego okna.
Mieszka w zasobniku systemowym (trayu).

Jest dla osób, które dużo dyktują w Windows (e-maile, notatki, dokumenty, czat) i nie chcą, żeby ich głos ani tekst
opuszczały komputer. Jest dostrojony do **polskiego i angielskiego**, także w zdaniach mieszanych; inne języki
Whispera można włączyć w `config.toml`, ale interfejs, wzorce stylu i część filtrów obejmują tylko te dwa języki.

Repozytorium jest udostępnione **„tak jak jest”**: zgłoszenia i sugestie są mile widziane, ale bez gwarancji
wsparcia.

## Funkcje

- **Dyktowanie push-to-talk**: przytrzymaj klawisz i mów; krótkie stuknięcie blokuje nagrywanie do kolejnego
  stuknięcia.
- **Długie nagrania**: domyślnie do 10 minut jedno nagranie. Długie nagrania są cięte na pauzach w mowie
  i przepisywane kawałkami, więc nie giną całe minuty mowy, a żadne słowo nie jest przecinane.
- **Transkrypcja pliku**: *Transkrybuj plik* w menu przy zegarze zamienia plik audio lub wideo (MP3, WAV, M4A,
  OGG, MP4 i inne) na tekst. Wybierasz język w menu, potem plik. Okienko wyniku otwiera się od razu i pokazuje postęp
  w procentach, szacowany czas do końca i tekst roboczy w miarę przepisywania. Tekst końcowy jest też zapisywany
  jako plik `.txt` obok nagrania. Plik jest przetwarzany lokalnie, tak jak dyktowanie. Jeden plik naraz;
  *Przerwij transkrypcję pliku* anuluje pracę. Transkrypcja trwała od jednej trzeciej do połowy długości nagrania na
  karcie graficznej użytej przy tworzeniu programu; na samym procesorze potrwa dłużej.
- **Podgląd na żywo**: w trakcie mówienia małe okienko, które nie zabiera fokusu, pokazuje gotowe kawałki tekstu.
  Kawałki są przepisywane, zanim skończysz mówić, więc tekst końcowy długiego dyktowania pojawia się kilka sekund
  po puszczeniu klawisza.
- **Automatyczny wybór języka** między polskim a angielskim, z kontrolą krzyżową, gdy wykrywanie jest niepewne
  (chroni przed „tłumaczeniem” angielskiej mowy na polski). Język można też wymusić.
- **Słownik nazw**: własna lista nazw (osoby, klienci, narzędzia), które model ma pisać poprawnie.
- **Automatyczny wybór karty lub CPU**: karta NVIDIA (CUDA), gdy jest dostępna, w przeciwnym razie procesor,
  z lżejszym modelem na CPU i automatycznym przejściem, gdy karta zawiedzie.
- **Pilnowanie głośności mikrofonu** (domyślnie wyłączone): przywraca poziom mikrofonu, gdy inny program (np.
  komunikator z automatyczną regulacją wzmocnienia) go ścisza.
- **Wbudowana pauza multimediów** (domyślnie wyłączona): pauzuje muzykę i wideo w przeglądarce albo w Spotify, gdy
  dowolny program używa mikrofonu (rozmowa, dyktowanie), i wznawia tylko to, co sam zapauzował. Osobny przełącznik
  pauzuje też wcześniejszy odtwarzacz, gdy inna aplikacja zaczyna grać, i wznawia go potem (dwie karty jednej
  przeglądarki to dla systemu jedna aplikacja). Domyślnie wcześniejszy odtwarzacz od razu płynnie cichnie (głośność
  aplikacji w mikserze Windows, nie głośność główna), pauza przychodzi po potwierdzeniu nowego dźwięku, a po
  wznowieniu muzyka płynnie wraca; przy fałszywym alarmie wraca tylko głośność. Głośność aplikacji jest zawsze
  przywracana, także po awarii programu (przy następnym starcie). Wyłączenie: panel *Ustawienia…* albo
  `[audio] media_pause_fade = false`.
- **Zwalnianie karty po bezczynności** (opcjonalne): zwalnia model po 10, 20 albo 60 minutach bez dyktowania, żeby
  gry i inne programy odzyskały pamięć karty. „Zwolnij GPU” w trayu robi to samo w dowolnej chwili.
- **Panel ustawień**: najczęstsze opcje, słownik nazw i język interfejsu w jednym oknie.
- **Interfejs po angielsku albo po polsku** (domyślnie angielski).
- **Filtry halucynacji**: usuwają typowe wytwory Whispera na szumie tła („Dziękuję”, powtórzona podpowiedź,
  zapętlenia, tekst w obcym alfabecie).
- **Prywatność**: domyślnie dźwięk i transkrypcje zostają na komputerze; jedyny wyjątek to opcjonalna korekta
  w chmurze, włączana osobnym przełącznikiem, który przy włączaniu pokazuje ostrzeżenie. Logi nie zawierają
  dyktowanego tekstu, brak telemetrii.
- **Opcjonalna korekta AI** interpunkcji i oczywistych przesłyszeń lokalnym modelem językowym (eksperymentalna,
  domyślnie wyłączona).

## Wymagania sprzętowe

Wspierany zestaw: **Windows 11 z kartą graficzną NVIDIA**. Sam procesor działa jako tryb awaryjny (wolniej), bez
obietnic co do wydajności. Karty AMD i Intel nie mają akceleracji: na nich ClicktoSpeak pracuje na procesorze.

Kolumna „Źródło” mówi, skąd jest liczba: „zmierzone” oznacza plik z wynikiem w `bench/` tego repozytorium;
„pomiar nieformalny” to nieformalny pomiar autora na jednym laptopie z kartą NVIDIA 6 GB, bez pliku z wynikiem;
wartości „szacunek” nie były mierzone.

| Pozycja | Minimum | Zalecane | Źródło |
|---|---|---|---|
| System | Windows 11 x64 | Windows 11 x64 | Windows 11: testowany. Windows 10: nietestowany |
| Python | 3.11, 64-bit (instalator szuka dokładnie 3.11; użyj wersji 64-bitowej) | 3.11 | `scripts\install.ps1` |
| Karta NVIDIA, model `large-v3` (domyślny, `int8_float16`) | 4 GB VRAM, generacja Turing lub nowsza, sterownik obsługujący CUDA 12 | 6 GB VRAM | Model zajmuje ok. 1,6 GB VRAM: zmierzone. Karta 6 GB: pomiar nieformalny. 4 GB i generacja: szacunek |
| Karta NVIDIA, `large-v3` z `float16` | 6 GB VRAM | — | Ok. 2,9 GB VRAM: zmierzone |
| Karta NVIDIA, `large-v3-turbo` | ok. 2–3 GB VRAM | 4 GB VRAM | Szacunek (VRAM modelu turbo nie był mierzony) |
| Karta NVIDIA z lokalną korektą AI | 6 GB VRAM (Whisper 1,6 GB + model korekty 2,4 GB) | 8 GB VRAM | +2,4 GB na model korekty i karta 6 GB: pomiar nieformalny. 8 GB: szacunek |
| Sam procesor (tryb awaryjny) | 4 rdzenie z AVX2, 8 GB RAM, model `large-v3-turbo` (instalator pobiera go na takim komputerze) | 8 rdzeni, 16 GB RAM | Wymagania: szacunek. Szybkość: pomiar nieformalny, patrz niżej |
| Karta AMD / Intel | jak „sam procesor” | — | Bez akceleracji |
| Dysk | ok. 0,9 GB na `.venv` (z bibliotekami CUDA) + ok. 1,5 GB (`large-v3-turbo`) albo ok. 3 GB (`large-v3`) | + 2,1–2,5 GB model korekty + ok. 0,5 GB jego biblioteka | `.venv`: pomiar nieformalny. Modele i biblioteka korekty: rozmiary podane przez skrypty pobierające |
| Mikrofon | dowolny działający w Windows | — | — |

Szybkość domyślnego `large-v3` (`int8_float16`), zmierzona: nagranie 10,4 s przepisane w ok. 2,1–2,2 s, ładowanie
modelu ok. 8,4 s, długie nagrania ok. 0,2 s na sekundę mowy. `large-v3-turbo` jest ok. dwa razy szybszy (pomiar
nieformalny: 11 s nagrania w 0,9 s zamiast 1,9 s modelem `large-v3`); jego czasu ładowania nie mierzono. Z podglądem
na żywo tekst końcowy długiego dyktowania pojawia się w ciągu ok. 2,3 s od puszczenia klawisza (95. percentyl;
pomiar nieformalny). Na procesorze jest dużo wolniej: nagranie 49 s przepisane w ok. 70 s modelem `large-v3-turbo`
(pomiar nieformalny na laptopie z procesorem 6-rdzeniowym, przy innych działających programach), a podgląd na żywo
wyłącza się sam.

## Instalacja

Wszystko poniżej działa **bez uprawnień administratora**, poza opcjonalnymi regułami zapory.

1. **Zainstaluj Pythona 3.11 (64-bit)** z launcherem `py`, ze strony [python.org](https://www.python.org/downloads/)
   albo poleceniem:

   ```powershell
   winget install -e --id Python.Python.3.11
   ```

   Jeśli nie masz launchera `py`, podaj interpreter instalatorowi: `-Python <katalog>\python.exe`.

2. **Pobierz kod**: na stronie repozytorium wybierz *Code → Download ZIP* i rozpakuj albo sklonuj repozytorium
   gitem. Umieść go w `%LOCALAPPDATA%\ClicktoSpeak` (zalecane: katalog, do którego możesz pisać bez uprawnień
   administratora).

3. **Uruchom instalator** w PowerShell, w katalogu programu:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1
   ```

   `-ExecutionPolicy Bypass` dotyczy tylko tego jednego polecenia, nie zmienia zasad systemu.

   **Zwykle trzy pytania (cztery, gdy instalator nie może sprawdzić karty graficznej); wystarczy Enter.**
   Instalator pyta o wszystko na początku, a potem pracuje bez pytań. Sam Enter na każde pytanie daje zalecaną
   instalację:

   1. Język: English (albo Polski): język instalatora i, w nowym `config.toml`, interfejsu programu
      (`[ui] language`). To pierwsze pytanie jest dwujęzyczne, bo język nie jest jeszcze wybrany.
   2. Urządzenie: kartę NVIDIA instalator wykrywa sam; pyta tylko, gdy nie może tego sprawdzić.
   3. Start po zalogowaniu: *Tak*.
   4. Reguły zapory blokujące programowi sieć: *Tak*. Wymagają uprawnień administratora: Windows raz prosi o zgodę
      (jedno okno UAC) tylko dla tego kroku. Jeśli odmówisz, instalacja i tak się kończy i podaje jedno polecenie,
      którym dodasz reguły później. Reguły blokują też opcjonalną korektę w chmurze (patrz
      [Korekta AI](#korekta-ai-opcjonalna)).

   Każde pytanie to ponumerowana lista z opcją domyślną na początku, oznaczoną `>`; odpowiada się jednym klawiszem
   (Enter, numer opcji, litera albo strzałki), a z `-LineInput` (dla czytników ekranu) albo gdy nie da się czytać
   pojedynczych klawiszy, wpisujesz odpowiedź i naciskasz Enter. Sesja, w której wybrano Polski, a potem naciskano
   tylko Enter, wygląda tak (wybrana opcja jest dopisywana za każdym pytaniem):

   ```text
   [1/3] Language / Język
     > 1) English   (Enter = default / domyślne)
       2) Polski
   Karta graficzna: NVIDIA GeForce RTX 3060. Program będzie jej używał (NVIDIA CUDA).

   [2/3] Uruchamiać ClicktoSpeak automatycznie po zalogowaniu?
     > 1) Tak   (Enter = domyślne)
       2) Nie

   [3/3] Dodać reguły zapory blokujące programowi dostęp do sieci?
     > 1) Tak   (Enter = domyślne)
       2) Nie
   Model Whisper large-v3 (ok. 3 GB) zostanie pobrany w trakcie instalacji.

   Podsumowanie:
     ...
   Rozpocząć instalację?
     > 1) Tak   (Enter = domyślne)
       2) Nie
   ```

   Instalator nie pyta o model Whisper ani o klawisze dyktowania. Model jest pobierany w trakcie instalacji, przed
   dodaniem reguł zapory (model już pobrany nie jest pobierany ponownie). Nowa instalacja dostaje klawisze domyślne
   (prawy Ctrl, a klawisz menu dla angielskiego), istniejący `config.toml` zachowuje swoje; zmieniasz je
   w programie, *Ustawienia… → Klawisze*.

   Po pytaniach jest podsumowanie i jedno potwierdzenie, *Rozpocząć instalację?* (*Nie* kończy bez żadnych
   zmian). Gdy `config.toml` już istnieje, jego wartości są domyślnymi odpowiedziami, a zapisywane są tylko
   zmienione wartości. Potem instalator tworzy `.venv` z Pythonem 3.11; instaluje zależności z PyPI w wersjach
   przypiętych przez `requirements.lock.txt` (z bibliotekami NVIDIA CUDA, chyba że wybrano procesor); kopiuje
   interpreter Pythona do `.venv\Scripts` jako `ClicktoSpeak.exe` (proces główny) i `clicktospeak-worker.exe`
   (proces modelu); tworzy `config.toml` i `vocabulary.txt` z wzorców (istniejących plików nigdy nie nadpisuje);
   pobiera model (chyba że `-NoModel`); uruchamia program i kończy podpowiedzią *Co dalej*.

   Opcje dla skryptów i ponownych uruchomień; podana opcja zastępuje swoje pytanie:

   | Opcja | Co robi |
   |---|---|
   | `-Language en\|pl` | język instalatora (pytanie o język) |
   | `-CpuOnly` | bez bibliotek CUDA (komputer bez karty NVIDIA); program pracuje na procesorze, a nowa instalacja dostaje lżejszy model `large-v3-turbo`. Przy zmianie istniejącej instalacji z GPU na CPU usuń `.venv` i zainstaluj od nowa |
   | `-Gpu` | z bibliotekami CUDA dla karty NVIDIA, bez wykrywania (pytanie o urządzenie) |
   | `-DownloadModel` | pobierz model Whisper (domyślnie) |
   | `-NoModel` | nie pobieraj modelu; podsumowanie mówi, jak pobrać go samodzielnie przed dodaniem reguł zapory |
   | `-Model <klucz>` | który model pobrać: klucz z `[model.repos]` w `config.toml` (domyślnie `[model] default`, czyli `large-v3`; na komputerze bez karty NVIDIA, w nowej instalacji: `[model] default_cpu`, czyli `large-v3-turbo`) |
   | `-Key <nazwa>` | klawisz dyktowania, np. `right_ctrl` (bez tej opcji: domyślny albo z istniejącego `config.toml`) |
   | `-KeyEn <nazwa>` | drugi klawisz wymuszający angielski; `none` = brak |
   | `-Autostart` | zarejestruj zadanie Harmonogramu „ClicktoSpeak” (start przy logowaniu, restart po awarii, uprawnienia zwykłego użytkownika) (pytanie o autostart) |
   | `-NoAutostart` | nie rejestruj zadania (pytanie o autostart) |
   | `-NoTask` | nie rejestruj zadania nawet z `-Autostart` |
   | `-Firewall` | dodaj reguły zapory blokujące programowi sieć (bez uprawnień administratora: jedno okno zgody UAC) (pytanie o zaporę) |
   | `-NoFirewall` | bez reguł zapory (pytanie o zaporę) |
   | `-Yes` | bez pytań: opcje i wartości domyślne, podsumowanie bez potwierdzenia (to samo: `-NonInteractive`); model jest pobierany, chyba że `-NoModel`; start po zalogowaniu i reguły zapory tylko z `-Autostart` / `-Firewall` |
   | `-DryRun` | pytania i podsumowanie, potem plan kroków; niczego nie zmienia |
   | `-LineInput` | odpowiedzi liniowo (wpisz, potem Enter) zamiast jednego klawisza, np. z czytnikiem ekranu |
   | `-Python <plik>` | użyj tego interpretera Python 3.11 (gdy nie ma launchera `py`) |
   | `-NoStart` | nie uruchamiaj programu na końcu |
   | `-SkipVenv` | nie twórz `.venv` i nie instaluj zależności (`.venv` musi istnieć) |

   **Bez pytań** (skrypty, sesje zdalne): dodaj `-Yes`. Instalator sam przechodzi w ten tryb, gdy wejście nie
   jest interaktywne (przekierowane wejście, sesja bez konsoli). Bez pytań zmiany w systemie są ostrożne:
   zadanie autostartu i reguły zapory powstają tylko z `-Autostart` / `-Firewall` (domyślne *Tak* dotyczy
   dialogu z człowiekiem), a nic nie czeka na okno zgody, chyba że podasz `-Firewall`. Na przykład:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -Yes -Language pl -Key f13 -NoModel
   ```

   Kody wyjścia: `0` gotowe albo anulowane w potwierdzeniu, `1` błąd instalacji (komunikat mówi, co zrobić),
   `2` błędne opcje.

   **Język pozostałych skryptów.** `install-correction.ps1`, `uninstall.ps1`, `firewall-block.ps1`
   i `download-model.py` wypisują komunikaty po angielsku albo po polsku: w języku podanym opcją `-Language en|pl`
   (`--language en|pl` dla `download-model.py`), a bez niej w `[ui] language` z istniejącego `config.toml`, a bez
   niego po angielsku. Instalator przekazuje swój język skryptom, które sam uruchamia (pobranie modelu, reguły
   zapory).

4. **Model Whisper** (ok. 3 GB dla `large-v3`, 1,5 GB dla `large-v3-turbo`) pobiera się raz z huggingface.co do
   lokalnego cache Hugging Face (`%USERPROFILE%\.cache\huggingface\hub`). Sam program niczego nie pobiera. Jeśli
   pominięto to opcją `-NoModel`, pobierz model przed dodaniem reguł zapory (odcinają one Pythona
   programu od sieci):

   ```powershell
   .venv\Scripts\python.exe scripts\download-model.py              # model z [model] default w config.toml
   .venv\Scripts\python.exe scripts\download-model.py large-v3-turbo
   ```

   **Komputer bez karty NVIDIA:** instalator to wykryje (albo użyj `-CpuOnly`) i w nowej instalacji pobierze
   lżejszy `large-v3-turbo` (ok. 1,5 GB, `[model] default_cpu`) zamiast `large-v3` (ok. 3 GB). Ustawi też ten model
   jako `[model] default` w nowym `config.toml`, więc program ruszy z nim bez dodatkowych kroków; podsumowanie przed
   potwierdzeniem pokazuje model i jego rozmiar. Żeby mimo to pobrać `large-v3`, podaj `-Model large-v3`.
   Istniejący `config.toml` zachowuje swój model.

5. **Antywirus.** `ClicktoSpeak.exe` i `clicktospeak-worker.exe` to przemianowane, niepodpisane kopie
   `pythonw.exe` (dzięki temu reguły zapory dotyczą dokładnie tego programu). Niektóre antywirusy mogą je
   zablokować przy pierwszym uruchomieniu. Wtedy dodaj wyjątek dla katalogu `.venv\Scripts` programu (przy
   opcjonalnej korekcie AI: dla całego katalogu `.venv`).

Instalator można bezpiecznie uruchomić ponownie: zostawia `config.toml`, `vocabulary.txt` i pobrane modele. Po
aktualizacji Pythona 3.11 uruchom `scripts\install.ps1 -SkipVenv -NoModel -Yes`, żeby odświeżyć kopie interpretera
w `.venv\Scripts`.

## Pierwsze uruchomienie i klawisze

W trayu pojawia się ikona mikrofonu. Kolor pokazuje stan: **niebieska** ładowanie modelu, **zielona** gotowy,
**czerwona** nagrywa, **żółta i pulsująca** przetwarza, **szara** model zwolniony (GPU wolne), **fioletowa** błąd.
Najechanie myszą pokazuje szczegóły (model, GPU/CPU, język). Po pierwszym uruchomieniu, gdy model jest gotowy,
jedno powiadomienie przypomina, jak dyktować. *Narzędzia → Jak używać…* (także odnośnik w *O programie…*) pokazuje
krótką instrukcję z klawiszami z Twojej konfiguracji.

- **Przytrzymaj prawy Ctrl i mów**, puść: po chwili pojawia się tekst. **Klawisz menu** (obok prawego Ctrl) działa
  tak samo, ale zawsze dyktuje po angielsku.
- **Stuknij** klawisz (krócej niż 0,4 s), żeby zablokować nagrywanie i mówić bez trzymania; kolejne stuknięcie
  kończy.
- Nagranie kończy się samo po 10 minutach (`[hotkey] max_recording_seconds`).

Program **połyka** swoje klawisze, więc inne programy ich nie widzą (do skrótów używaj lewego Ctrl).

**Zmiana klawiszy**: *Ustawienia… → Klawisze* ma trzy wiersze: klawisz główny (język według menu), klawisz polski
i klawisz angielski. *Zmień…* otwiera małe okno „Naciśnij klawisz…”, które bierze następny naciśnięty klawisz (Esc
anuluje); *Wyczyść* wyłącza klawisz polski albo angielski. Zmiana działa od razu, bez restartu, i jest pamiętana
w `state.json`; nadąża za nią wiersz klawiszy w trayu, *Jak używać…* i podpowiedź powitalna. Można wybrać dowolny
klawisz, także literę, cyfrę albo spację: połknięty klawisz przestaje działać w innych programach, dopóki go tu nie
wyczyścisz albo nie zmienisz, o czym panel mówi jednym zdaniem. Shift, Ctrl, Alt i Windows dostają krótkie
ostrzeżenie; prawy Alt osobne, bo na układach z AltGr (np. polskim) wyłącza wpisywanie liter z ogonkami. Panel
odrzuca klawisz przypisany dwa razy, pusty klawisz główny, Esc (zamyka okno „Naciśnij klawisz…” i okna programu),
nieznaną nazwę klawisza oraz klawisz polski albo angielski, którego języka nie ma w `[language] allowed`. Lewy i prawy Ctrl/Shift/Alt to różne klawisze. W trakcie nagrywania klawiszy nie można zmienić. Nowo
wybrany klawisz zaczyna działać po jego puszczeniu, więc wybór klawisza nigdy nie zaczyna nagrania ani nie zostawia
klawisza „wciśniętego” w Windows.

W `config.toml` te same klawisze to `[hotkey] key`, `key_pl` i `key_en` (`right_ctrl`, `left_ctrl`, `right_shift`,
`left_shift`, `right_alt`, `left_alt`, `caps_lock`, `menu`, `scroll_lock`, `pause`, `print_screen`, `insert`,
`f13`..`f24` albo dowolny kod klawisza `"0xNN"`; pusty = wyłączony). Domyślnie: `key = "right_ctrl"`,
`key_en = "menu"`, `key_pl = ""`. Istniejący `config.toml` zachowuje swoje klawisze; po zmianie klawiszy w panelu
wygrywa wybór z panelu.

**Okienko z wynikiem**: tekst (możesz go poprawić) i przyciski *Kopiuj*, *Kopiuj i zamknij*, *Zamknij*. Tekst jest
w schowku już w chwili pojawienia się okienka, więc Ctrl+V działa od razu. Esc zamyka okienko, Ctrl+Enter kopiuje
i zamyka.

**Menu w trayu** (prawy przycisk; lewy klik pokazuje ostatni tekst):

- stan i klawisze;
- *Pokaż ostatni tekst…*, *Ostatnie teksty* (pięć ostatnich transkrypcji, tylko w pamięci; klik kopiuje);
- *Język dyktowania*: Auto (wykrywanie PL/EN), polski, angielski (więcej:
  [Inne języki dyktowania](#inne-języki-dyktowania));
- *Model*: `large-v3` (najlepsza jakość, domyślny) albo `large-v3-turbo` (szybszy, patrz [Wymagania sprzętowe](#wymagania-sprzętowe));
- *Funkcje*: *Szybkie wklejanie* (wklejenie do aktywnego okna bez okienka z wynikiem), *Podgląd na żywo*,
  *Korekta AI (lokalny model)*, *Korekta AI w CHMURZE*, *Pilnowanie głośności mikrofonu*, *Pauza multimediów, gdy
  mikrofon jest w użyciu* z *…także podczas dyktowania tutaj*, *Pauza multimediów, gdy inna aplikacja zaczyna grać*
  oraz *Zwalniaj GPU po bezczynności* (nigdy / 10 / 20 / 60 min);
- *Narzędzia*: *Zwolnij GPU (wyładuj model)* / *Załaduj model*, *Otwórz katalog programu…*, *Otwórz log…*,
  *Jak używać…*;
- *Ustawienia…*, *O programie…*, *Zakończ*.

Przy **szybkim wklejaniu** Ctrl+V trafia tam, gdzie akurat jest kursor, także do terminala czy czatu, więc pilnuj
fokusu. Gdy żadne inne okno nie ma fokusu, pokazuje się okienko z wynikiem.

**Język interfejsu**: domyślnie angielski; polski włączysz w *Settings… → General → Interface language* (po polsku:
*Ustawienia… → Ogólne → Język interfejsu*) albo przez `[ui] language = "pl"` w `config.toml`. Zmiana działa po
ponownym uruchomieniu programu.

**Autostart**: instalator rejestruje zadanie Harmonogramu „ClicktoSpeak” (15 s po zalogowaniu), gdy na pytanie
o start po zalogowaniu odpowiesz *Tak* (domyślnie); bez pytań (`-Yes`) tylko z `-Autostart`. Bez zadania
uruchamiasz program poleceniem `.venv\Scripts\ClicktoSpeak.exe clicktospeak.py` w katalogu programu (albo
`Start-ScheduledTask ClicktoSpeak`, gdy zadanie istnieje). Druga instancja kończy się sama.

## Słownik nazw

`vocabulary.txt` w katalogu programu to lista nazw, które model przekręca: osoby, klienci, produkty, narzędzia.
Jedna nazwa w linii, `#` zaczyna komentarz, pisownia dokładnie taka, jaka ma być. Instalator tworzy ten plik
z `vocabulary.example.txt`.

Edytujesz go w *Ustawienia… → Słownik nazw* („Zapisz i przeładuj model” sprawia, że nowe nazwy działają od
następnego dyktowania) albo w edytorze tekstu (potem *Narzędzia → Zwolnij GPU*, *Załaduj model* albo restart
programu).

Lista jest **podpowiedzią** doklejaną do podpowiedzi dla modelu, a nie zamianą tekstu: poprawna pisownia staje się
dużo bardziej prawdopodobna, ale nie jest gwarantowana, a lista jest wspólna dla wszystkich języków. Trzymaj ją
krótką (najwyżej kilkadziesiąt nazw): panel ostrzega powyżej 60 nazw, bo długa lista wypiera z podpowiedzi wzorzec
interpunkcji. Nazwa nie może zawierać `#`. Treść słownika nigdy nie trafia do logów (tylko liczba nazw).

## Konfiguracja

- **Menu w trayu i panel ustawień**: zmiany działają od razu i są pamiętane w `state.json`; wyjątki to język
  interfejsu (po ponownym uruchomieniu) oraz model i słownik nazw (model się przeładowuje).
- **`config.toml`**: wszystko inne; każda opcja jest opisana w pliku (wzorzec: `config.example.toml`). Zmiany
  wymagają restartu programu (*Zakończ*, potem ponowne uruchomienie). Część kluczy to tylko wartości startowe: gdy
  menu albo panel je zmieni, wygrywa wartość z `state.json`. Skasowanie `state.json` przywraca wartości
  z `config.toml`.

Najczęstsze ustawienia:

| Ustawienie | Co robi |
|---|---|
| `[hotkey] key`, `key_pl`, `key_en` | klawisze push-to-talk (wartości startowe; prościej w *Ustawienia… → Klawisze*) |
| `[audio] device` | `"default"` albo fragment nazwy mikrofonu z Ustawień dźwięku Windows |
| `[model] default`, `default_cpu` | model na karcie i lżejszy model dla trybu awaryjnego na CPU |
| `[model] device` | `auto` (domyślnie: karta NVIDIA, gdy dostępna, inaczej CPU), `cuda` albo `cpu` |
| `[model] compute_type_cuda`, `compute_type_cpu` | `auto` próbuje precyzji po kolei; albo stała wartość, np. `"int8_float16"` |
| `[model] cpu_threads` | `0` = automatycznie |
| `[model.repos]`, `[model.paths]` | inne modele: repozytorium w lokalnym cache Hugging Face albo katalog z `model.bin` |
| `[language] allowed`, `mode`, `cross_check` | języki dla trybu Auto, język startowy, kontrola krzyżowa przy niepewnym wykrywaniu |
| `[language.prompt]` | wzorce stylu ustawiające interpunkcję, osobno dla każdego języka (pusty = bez wzorca) |
| `[live] mode` | `chunks` (domyślnie), `draft` (starszy szybki brudnopis) albo `off` |
| `[ui] language`, `quick_add`, `pulse_processing` | język interfejsu, wartość startowa szybkiego wklejania, pulsująca ikona |
| `[privacy] clipboard_history` | `false` (domyślnie) = tekst poza historią Win+V i schowkiem w chmurze |

### Inne języki dyktowania

Polski i angielski są ustawione od razu. Model Whisper zna więcej języków. Żeby dodać kolejny:

1. W `config.toml`, w sekcji `[language]`, dopisz kod języka do `allowed`. Dla niemieckiego:
   `allowed = ["pl", "en", "de"]`.
2. Opcjonalnie: w `[language.prompt]` dopisz wzorzec stylu w tym języku (kilka krótkich zdań, jak dla `pl`
   i `en`). Wzorzec `config.example.toml` ma gotowy przykład dla niemieckiego.
3. Uruchom program ponownie (*Zakończ*, potem start).

Język pojawia się wtedy w menu w trayu w *Język dyktowania* i *Transkrybuj plik* oraz w *Ustawienia…*. Tryb Auto
wybiera spośród wszystkich języków z `allowed`.

Niemiecki został zmierzony na 20 publicznych nagraniach testowych (FLEURS, 4 minuty mowy, `large-v3` na GPU).
Bez wzorca stylu błędnych było 3,3% słów, ze wzorcem 2,8%. W trybie Auto z `pl`, `en` i `de` program wybrał
właściwy język w 40 z 40 nagrań (20 niemieckich, 10 polskich, 10 angielskich). Innych języków nie mierzono.

Ograniczenia:

- Interfejs zostaje po angielsku albo po polsku.
- Osobne klawisze wymuszające język są tylko dla polskiego i angielskiego. Inny język wybierasz w menu w trayu
  albo zostawiasz Auto.
- Filtr zdań, które model dopisuje po mowie („Dziękuję”), zna tylko frazy polskie i angielskie. W teście
  niemieckiego cisza albo cichy szum na końcu nagrania nie dodały żadnego tekstu.
- Język inny niż polski, angielski i niemiecki widać w menu jako kod.

Diagnostyka z wiersza poleceń (w katalogu programu, z konsolą):

```powershell
.venv\Scripts\python.exe clicktospeak.py --selftest
.venv\Scripts\python.exe clicktospeak.py --transcribe-file nagranie.wav --language pl
.venv\Scripts\python.exe clicktospeak.py --record 5
```

## Prywatność i zapora

- **Dźwięk** zostaje w pamięci: mikrofon → RAM → nazwany potok Windows do procesu modelu → tekst. Bez plików
  tymczasowych. Jedyny wyjątek to opcja diagnostyczna `[privacy] keep_last_recording = true`, która nadpisuje
  jeden plik, `debug\last.wav` (domyślnie wyłączona).
- **Tekst** trafia do schowka, okienka z wynikiem i historii pięciu ostatnich tekstów w pamięci. Nic nie jest
  zapisywane na dysk. Domyślnie wpis w schowku jest oznaczony „nie zapisuj w historii schowka (Win+V), nie
  synchronizuj do chmury”.
- **Logi** w `logs\` zawierają czasy, długości, liczby, nazwy urządzeń i błędy, nigdy dyktowanego tekstu ani treści
  słownika. Komunikaty w logach są po polsku.
- **Brak telemetrii.** Program wyłącza dostęp do sieci i telemetrię bibliotek Hugging Face (`HF_HUB_OFFLINE`,
  `HF_HUB_DISABLE_TELEMETRY`) i ładuje model z dysku.
- **Kiedy używana jest sieć**: tylko przez skrypty instalacyjne (pakiety z PyPI, model Whisper z huggingface.co;
  przy opcjonalnej korekcie AI także indeks kół llama-cpp-python i model korekty) oraz przez opcjonalną korektę
  w chmurze, domyślnie wyłączoną, która wysyła dyktowany tekst do Anthropic. Opcjonalna lokalna korekta przez Ollamę
  łączy się tylko z serwerem na tym samym komputerze (`127.0.0.1`). Szczegóły: [SECURITY.md](SECURITY.md)
  (po angielsku).

**Zapora (opcjonalna, dodatkowa ochrona).** `scripts\firewall-block.ps1` (uruchomiony jako administrator albo przez
`install.ps1 -Firewall`) dodaje reguły Zapory Windows blokujące cały ruch przychodzący i wychodzący dla
`ClicktoSpeak.exe`, `clicktospeak-worker.exe`, `python.exe` i `pythonw.exe` z `.venv\Scripts`. Reguły dotyczą tych
czterech plików według ich ścieżki: nie obejmują innych programów na komputerze ani zapytań o nazwy (DNS), które
wykonuje sam Windows. Dodaj reguły po pobraniu modelu, bo `pip` i `download-model.py` z `.venv` też tracą dostęp do
sieci. Reguły usuwasz w PowerShell otwartym jako administrator w katalogu programu (nowe okno administratora
otwiera się w innym katalogu, więc najpierw przejdź do katalogu programu poleceniem `cd`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\firewall-block.ps1 -Remove
```

`install-correction.ps1` działa mimo reguł: pobiera pliki bazowym Pythonem 3.11, a nie tym z `.venv`. Reguły
**blokują też opcjonalną korektę w chmurze**, bo działa ona w procesie modelu programu: żeby jej używać, usuń reguły
poleceniem powyżej.

## Korekta AI (opcjonalna)

**Eksperymentalna i domyślnie wyłączona.** Po transkrypcji mały lokalny model językowy poprawia interpunkcję,
wielkość liter, oczywiste przesłyszenia i zacięcia („to to”), bez zmiany treści i stylu. Bezpiecznik odrzuca
korektę, która zmienia ponad 15% słów, a z przyjętej korekty program bierze tylko interpunkcję, wielkość liter,
zamiany na podobnie brzmiące słowa i usunięte zacięcia. Oryginał jest dostępny w okienku z wynikiem
(*Pokaż oryginał (bez korekty)*); przy *Szybkim wklejaniu* okienka nie ma, więc oryginał nie jest pokazywany.
Korekta wydłuża czas (nieformalny pomiar autora na jednym laptopie z kartą NVIDIA
6 GB: 0,6–1,4 s dla 15–80 słów, 2–3,5 s dla ok. 130 słów) i zajmuje ok. 2,4 GB VRAM.

Instalacja (bez uprawnień administratora; pobiera bazowym Pythonem 3.11):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-correction.ps1
```

| Opcja | Co robi |
|---|---|
| `-Cpu` | koło llama-cpp-python bez CUDA (brak karty NVIDIA albo instalacja z `-CpuOnly`) |
| `-Gemma` | zamiast przykładowego modelu Qwen pobiera Gemma 3 4B; potem ustaw w `config.toml` `[correction] model_path = "models/google_gemma-3-4b-it-Q4_K_M.gguf"` (jej licencja nie była sprawdzana: sprawdź ją przed użyciem) |
| `-Cloud` | dodatkowo instaluje pakiet `anthropic` do opcjonalnej korekty w chmurze |
| `-LlamaVersion X.Y.Z` | instaluje inną wersję llama-cpp-python bez edycji skryptu (domyślnie `0.3.36`) |
| `-SkipWheels`, `-SkipModel` | pomija dany krok (np. przy własnym modelu) |
| `-Language en\|pl` | język komunikatów skryptu (bez tej opcji: `[ui] language` z `config.toml`, a bez niego angielski) |

Domyślna wersja llama-cpp-python to **0.3.36**, ostatnia z pomiarami. Wersja 0.3.37 na procesorze bez AVX-512
kończy się przy ładowaniu (nieobsługiwana instrukcja procesora). Po instalacji skrypt robi **samokontrolę**
Pythonem z `.venv`: importuje i inicjalizuje bibliotekę tak jak program, a jeśli nie użyto `-SkipModel`, ładuje
model na CPU. Gdy samokontrola nie przejdzie, skrypt podpowiada, co zrobić (`-Cpu` albo inna wersja przez
`-LlamaVersion`), i kończy się kodem różnym od zera.

Skrypt pobiera llama-cpp-python i domyślnie **przykładowy model Qwen2.5-3B-Instruct (Q4_K_M, 2,1 GB)**, sprawdzając
jego rozmiar i SHA-256. **Przykładowy model ma licencję tylko do użytku niekomercyjnego** (Qwen RESEARCH LICENSE
AGREEMENT); użycie komercyjne wymaga osobnej licencji od Alibaba Cloud. Zamiast niego możesz użyć **dowolnego
własnego modelu GGUF**: uruchom skrypt z `-SkipModel`, umieść plik w `models\` i ustaw
`[correction] model_path = "models/twoj-model.gguf"` w `config.toml`. Za zgodność z licencją wybranego modelu
odpowiadasz sam. Pliki GGUF bierz tylko ze źródła, któremu ufasz: plik czyta kod natywny, a spreparowany plik może
zaszkodzić programowi, który go ładuje. Obsługiwany jest też lokalny serwer Ollama (tylko `127.0.0.1`): `[correction] backend = "ollama"`.

Potem zrestartuj program i włącz *Funkcje → Korekta AI (lokalny model)*.

**Korekta w chmurze** (*Funkcje → Korekta AI w CHMURZE*): **dyktowany tekst opuszcza komputer** i trafia do API
Anthropic. Wymaga `install-correction.ps1 -Cloud` i własnego klucza API w `secrets\anthropic.key` (jedna linia).
Jest domyślnie wyłączona, przy włączaniu pokazuje ostrzeżenie, w linii stanu widać „korekta: CHMURA”, a ustawienie
nigdy nie jest pamiętane między uruchomieniami. **Reguły zapory ją blokują** (instalator dodaje je domyślnie): żeby
używać korekty w chmurze, najpierw usuń reguły (patrz [Prywatność i zapora](#prywatność-i-zapora)).

## Rozwiązywanie problemów

- **„Korekta AI jest niedostępna”**: okno mówi jednym zdaniem, co się stało, dyktowanie działa dalej, a przełącznik
  *Korekta AI* zostaje wyłączony. Szczegół techniczny jest w logu (*Narzędzia → Otwórz log…*, `logs\worker.log`).
  Co znaczą komunikaty:
  - *nie jest zainstalowana* / *brakuje pliku modelu*: uruchom `scripts\install-correction.ps1` (polecenie
    w sekcji [Korekta AI](#korekta-ai-opcjonalna)); skrypt pobiera też model;
  - *składnik nie może działać na tym komputerze*: biblioteka nie ładuje się albo nie uruchamia na tym procesorze
    lub systemie. Uruchom skrypt ponownie; jeśli to nie pomoże, z `-Cpu` albo z inną wersją przez
    `-LlamaVersion X.Y.Z`;
  - *za mało pamięci karty graficznej*: zamknij programy, które używają karty, albo wybierz mniejszy model
    dyktowania (*Model* → `large-v3-turbo`);
  - korekta w chmurze: *nie jest zainstalowana* (`-Cloud`), *brak klucza API* (`secrets\anthropic.key`), *usługa
    odrzuciła zapytanie albo wyczerpano limit*, *brak połączenia*. Te komunikaty widać w okienku wyniku; tekst trafia
    do schowka bez korekty. *Brak połączenia* przy dodanych regułach zapory oznacza, że to one blokują połączenie:
    usuń je (`scripts\firewall-block.ps1 -Remove`, patrz [Prywatność i zapora](#prywatność-i-zapora)).
- **Przy starcie błąd o braku modelu** („Modelu … nie ma na tym komputerze”): pobierz go poleceniem
  `.venv\Scripts\python.exe scripts\download-model.py` (jeśli dodałeś reguły zapory, najpierw je zdejmij).
- **Program pracuje na procesorze, choć masz kartę NVIDIA**: dostajesz powiadomienie. Sprawdź, czy `.venv` był
  instalowany bez `-CpuOnly`, czy sterownik NVIDIA obsługuje CUDA 12 i czy inny program nie zajął całej pamięci
  karty; potem *Narzędzia → Zwolnij GPU* i *Załaduj model*. Szczegóły w `logs\worker.log`.
- **Klawisz nie działa w niektórych oknach**: okna programów uruchomionych jako administrator nie przekazują
  klawiszy programowi zwykłego użytkownika. Uruchom tamten program bez podniesionych uprawnień.
- **Antywirus zablokował `clicktospeak-worker.exe`**: patrz [Instalacja](#instalacja), krok 5.
- **Zły język przy bardzo krótkich wypowiedziach**: wybierz język w *Język dyktowania* albo ustaw klawisz polski
  lub angielski w *Ustawienia… → Klawisze*.
- **Angielska mowa wyszła po polsku (albo odwrotnie)**: Whisper potrafi zapisać mowę w wymuszonym języku, co
  wygląda jak tłumaczenie. Użyj trybu Auto albo właściwego języka; `[language] cross_check` jest domyślnie włączone.
- **Tekst bez interpunkcji**: pomagają krótkie pauzy między zdaniami. Powyżej 30 s dalsza część może stracić wielkie
  litery; `[model] context = true` daje ciągłą interpunkcję kosztem ok. trzykrotnie dłuższej transkrypcji.
- **Wygląda na to, że giną słowa**: ustaw `[privacy] keep_last_recording = true`, podyktuj jeszcze raz i odsłuchaj
  `debug\last.wav`, żeby sprawdzić, czy słowa się nagrały. Potem wyłącz opcję i skasuj `debug\`.
- **Pozycje pauzy multimediów są nieaktywne**: podpis pozycji mówi dlaczego. „Brak pakietów PyWinRT”: uruchom
  `scripts\install.ps1` ponownie bez `-SkipVenv` (ta opcja pomija instalację pakietów).
- **Coś innego**: `.venv\Scripts\python.exe clicktospeak.py --selftest` sprawdza konfigurację, mikrofon, hook
  klawiatury, schowek i model. Logi: *Narzędzia → Otwórz log…* i `logs\worker.log`.

## Odinstalowanie

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemoveVenv -RemoveLogs
```

Zatrzymuje program, usuwa zadanie Harmonogramu, próbuje usunąć reguły zapory (bez uprawnień administratora wypisze
ostrzeżenie: wtedy uruchom `scripts\firewall-block.ps1 -Remove` jako administrator) i kasuje `.venv`, `logs\`
i `state.json`. Potem skasuj katalog programu (z `config.toml`, `vocabulary.txt` oraz, jeśli instalowałeś korektę
AI, `models\` i `wheelhouse\`). Modele Whisper zostają w `%USERPROFILE%\.cache\huggingface\hub` (katalogi
`models--Systran--faster-whisper-large-v3` i `models--mobiuslabsgmbh--faster-whisper-large-v3-turbo`), bo inne
programy mogą korzystać z tego samego cache; skasuj je ręcznie, jeśli ich nie potrzebujesz. Usuń też wyjątek
w antywirusie, jeśli go dodałeś.

## Licencje

Własny kod ClicktoSpeak jest udostępniony na licencji MIT: patrz [LICENSE](LICENSE).

Repozytorium nie zawiera bibliotek innych autorów ani wag modeli. Pakiety Pythona instalujesz i modele pobierasz
sam, a każdy z nich ma własną licencję; lista jest w [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (po
angielsku). W skrócie: `pystray` jest na LGPL-3.0, `tqdm` (częściowo) na MPL-2.0, pakiety NVIDIA CUDA
mają licencję własnościową (NVIDIA CUDA EULA, potrzebne tylko do pracy na karcie), a PyAV zawiera FFmpeg. Model mowy
`Systran/faster-whisper-large-v3` i Silero VAD są na MIT; licencji `large-v3-turbo` i Gemma 3 4B nie sprawdzano.
Przykładowy model korekty Qwen2.5-3B-Instruct jest **tylko do użytku niekomercyjnego**.

## Dla kontrybutorów

Testy działają bez Windowsa, karty graficznej, modelu i mikrofonu. Jak uruchomić sprawdzenia, zasady prywatności
i konwencje kodu: [CONTRIBUTING.md](CONTRIBUTING.md) (po angielsku). Architektura:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Zgłaszanie problemów bezpieczeństwa: [SECURITY.md](SECURITY.md).
Zmiany: [CHANGELOG.md](CHANGELOG.md).
