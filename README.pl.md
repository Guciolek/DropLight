<p align="center"><img src="docs/img/logo.svg" width="140" alt="DropLight logo"></p>

# DropLight

[English](README.md) · **Polski**

[![buycoffee.to](https://img.shields.io/badge/buycoffee.to-guciolek-ffbf00?logo=buymeacoffee&logoColor=black)](https://buycoffee.to/guciolek)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-guciolek-ffdd00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/guciolek)
![Licencja: MIT](https://img.shields.io/badge/licencja-MIT-blue)

**Pokaz świateł na diodach WLED, który zna utwór.**

<!-- TODO: zamienić ten zrzut na GIF z prawdziwego pokazu (docs/img/demo.gif) i dodać link do filmu z dźwiękiem. -->
![Podgląd diod w panelu DropLight: ramka diod wokół telewizora](docs/img/live-pl.png)

*Podgląd diod na żywo w panelu.* · ⚠️ Pokaz używa migających świateł.

Zwykłe światła „pod muzykę” reagują *po* dropie. DropLight sprawdza, jaki utwór gra, z wyprzedzeniem analizuje
**cały utwór** i planuje pokaz, więc rozkręcanie kończy się równo z dropem. Gdy nie zna utworu, śledzi rytm na żywo,
a mały model AI wyuczony na muzyce klubowej rozpoznaje części utworu i dropy.

**Potrzebujesz:** sterownika WLED z taśmą adresowalną, Raspberry Pi 4/5 albo innego komputera z Linuksem i wejścia
dźwięku (wystarczy mikrofon USB). Home Assistant nie jest konieczny.

**DropLight ma dwie części:**

1. **Program** to usługa na Linuksie, która prowadzi pokaz. Zainstaluj go najpierw: [Szybki start](#szybki-start).
2. **Integracja z Home Assistantem** (opcjonalna) podaje programowi, co gra, i dodaje sterowanie. Bez programu nie
   działa:

   [![Otwórz to repozytorium w HACS w swoim Home Assistancie.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Guciolek&repository=DropLight&category=integration)

> **Użycie AI:** większość kodu powstała z pomocą asystenta AI. Autor testuje całość w domu na prawdziwych diodach.

## Co potrafi

- **Scenariusze utworów** — analiza całego utworu (bity, takty, spokojnie / rozkręcanie / pauza / drop / rytm),
  zapisywana jako kilka kB liczb na utwór i dopasowywana do dźwięku na żywo.
- **Tryb na żywo** — śledzenie bitów i taktów oraz mały model AI (sześć małych sieci, które głosują razem),
  który wyczuwa dropy także w utworach, których nigdy nie słyszał: w naszym teście trafił ok. 93 % bitów dropu
  i 70 % pozostałych (29 nagrań z jednego pokoju; w innych może być inaczej).
- **33 efekty** na dropy, spokojne fragmenty i rozkręcanie, dobierane do brzmienia (bas, talerze albo wokal)
  i zmieniane co kilka taktów. Każdy można wyłączyć. Pełna lista: [docs/effects.md](docs/effects.md).
- **Dowolny układ diod** — prosta taśma, ramka wokół telewizora albo kilka odcinków / lamp na jednym lub wielu
  sterownikach WLED. Efekty rysowane są na kształcie Twojego układu, więc wszystkie działają wszędzie.
- **Panel w przeglądarce** po polsku i angielsku: podgląd diod na żywo, ustawienia, lista efektów, test układu.
- **Integracja z Home Assistantem** (Marketplace / HACS): przekazuje DropLightowi, co grają Twoje odtwarzacze, i daje encje
  do włączania pokazu, ustawiania jasności i podglądu bieżącej części i utworu.
- Działa też **bez Home Assistanta**: przez połączenie z kontem Spotify albo rozpoznawanie utworu po dźwięku.
- Chodzi na **Raspberry Pi 4/5** albo dowolnym komputerze lub maszynie wirtualnej z Linuksem; skrypt
  instalacyjny i obraz Dockera.

## Skąd wie, co gra

DropLight potrzebuje dwóch rzeczy: informacji, **co** gra, i **dźwięku** tego utworu do analizy.

**Co gra** (wystarczy jedno):

| Źródło | Uwagi |
|---|---|
| Odtwarzacz w Home Assistancie | najlepsza droga: działa ze wszystkim, co widzi HA — Spotify, Music Assistant, Sonos, AirPlay, telewizory… |
| Spotify | własna, darmowa aplikacja deweloperska Spotify, łączona w panelu; bez Home Assistanta |
| Rozpoznawanie po dźwięku | do radia, winyli czy telewizji; AcoustID (oficjalne) albo Shazam (nieoficjalny, domyślnie wyłączony) |
| `POST /api/media` | z dowolnego skryptu lub programu |

**Skąd dźwięk do analizy** (w kolejności, którą ustawisz):

1. Twoje pliki z muzyką albo serwer Jellyfin (najlepsza jakość, bez kłopotów z regulaminami),
2. YouTube Music,
3. YouTube,
4. SoundCloud (wiele klubowych remiksów jest tylko tam).

Dźwięk jest kasowany zaraz po analizie; zostają tylko liczby. Szczegóły, zasady dopasowania oraz
konfiguracja Spotify i rozpoznawania: [docs/sources.pl.md](docs/sources.pl.md).

## Czym się różni od innych?

| Projekt | Zna utwór z wyprzedzeniem | Dowolny utwór bez przygotowania | Sprzęt |
|--|--|--|--|
| **DropLight** | ✅ scenariusz z całego utworu, dopasowany do tego, co słychać | ✅ odtwarzacz w HA, Spotify albo rozpoznawanie po dźwięku | dowolny WLED |
| LedFx, WLED AudioReactive, LedSync, WLED Audio Sync | ❌ tylko reakcja na bieżąco | ✅ | WLED i inne |
| Philips Hue Sync, Govee, Nanoleaf (tryby muzyczne) | ❌ tylko reakcja na bieżąco | ✅ | ich własne lampy |
| HA-liday Show, Lumora, xLights | ✅ | ❌ wgrywasz plik i układasz albo generujesz pokaz pod niego | WLED i inne |
| SpotFX (Spotify + LedFx) | ✅ dopiero po jednym przesłuchaniu | ❌ reguły układane ręcznie | przez LedFx |
| MaestroDMX | ❌ analiza na żywo | ✅ | reflektory DMX, urządzenie ok. 900 € |

## Sprzęt

- **Diody:** dowolny sterownik WLED (polecam ESP32) z taśmą diod adresowalnych. DropLight wysyła klatki
  protokołem DDP (UDP, port 4048), który WLED obsługuje od razu. Można łączyć kilka sterowników.
- **Komputer:** Raspberry Pi 4 lub 5 albo dowolny komputer / maszyna wirtualna z Linuksem (x86-64 lub ARM64)
  i Pythonem 3.11 lub nowszym, w tej samej sieci co sterowniki WLED.
- **Wejście dźwięku** — DropLight musi słyszeć muzykę:

  | Wejście | Zalety | Wady |
  |---|---|---|
  | Mikrofon USB | tani, działa z każdym źródłem | słyszy też pokój (rozmowy, hałas); postaw go blisko głośnika |
  | Wejście liniowe (karta dźwiękowa USB) | czysty sygnał | trzeba mieć skąd go wziąć (wzmacniacz, mikser, przetwornik) |
  | Przechwytywacz dźwięku z HDMI | czysty sygnał z telewizora, konsoli czy przystawki | dodaje trochę opóźnienia; telewizor może spłaszczyć dynamikę |

  Wejście wybierasz w **Ustawienia → Dźwięk**.

## Szybki start

Potrzebujesz komputera z Debianem, Ubuntu albo Raspberry Pi OS (wystarczy Raspberry Pi 4/5) w tej samej sieci co
światła WLED oraz wejścia dźwięku, np. mikrofonu USB.

1. **Otwórz terminal** na tym komputerze, wklej tę linijkę i naciśnij Enter. Instalacja trwa kilka minut:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/Guciolek/DropLight/main/install.sh | sudo bash
   ```

2. **Otwórz adres, który pokaże się na końcu**, w przeglądarce w telefonie lub komputerze, np.
   `http://192.168.1.50:8793/`.
3. **W zakładce Ustawienia** wpisz adres swojego WLED i liczbę diod, wybierz wejście dźwięku i naciśnij **Zapisz
   ustawienia**.
4. **W zakładce Na żywo naciśnij duży przycisk** i puść muzykę.

To wszystko: model AI jest już w środku, niczego nie trzeba pobierać ani kopiować. Żeby później zaktualizować DropLight,
wklej tę samą linijkę jeszcze raz; ustawienia zostają.

**Proxmox:** utwórz kontener z Debianem albo Ubuntu, otwórz jego konsolę i wpisz `apt update && apt install -y curl`,
a potem linijkę z punktu 1 bez słowa `sudo`. Kontener musi też mieć dostęp do wejścia dźwięku hosta (`/dev/snd`).

### Model AI

**Ustawienia → Model AI** pokazuje, czy model działa. Przycisk **Pobierz / zaktualizuj model** sprawdza na GitHubie, czy
jest nowszy, kontroluje pobrany plik (SHA-256) i przełącza się na niego bez restartu; uszkodzony plik jest odrzucany,
a dotychczasowy model zostaje. Gdy żaden model nie działa, światła dalej grają w rytm, a DropLight sam próbuje pobrać
model.

### Szczegóły instalacji

Skrypt instaluje potrzebne pakiety systemowe, umieszcza DropLight w `/opt/droplight`, zakłada użytkownika usługi
`droplight` (w grupie `audio`), plik ustawień `/etc/droplight/config.json` i usługę systemd `droplight`. Z kopii tego
repozytorium: `sudo ./install.sh`.

- Opcje: `--port N`, `--recognition` (dodatki do rozpoznawania po dźwięku), `--layers` (warstwy utworu i model
  zwrotek, niżej), `--no-scenario`, `--no-start`,
  `--source <ścieżka albo adres git>`. Pomoc: `bash install.sh --help`. Przy instalacji jedną linijką dopisz je na
  końcu: `... | sudo bash -s -- --recognition`.
- Usuwanie: `sudo bash install.sh --uninstall` (z `--purge` usuwa też ustawienia i zapisane scenariusze).
- Dziennik: `journalctl -u droplight -f`.

Wymaga Pythona 3.11+: Debian 12, Ubuntu 24.04, Raspberry Pi OS Bookworm lub nowsze.

### Docker

```bash
git clone https://github.com/Guciolek/DropLight && cd DropLight && docker compose up -d
```

Plik compose używa sieci hosta (najprostszy dostęp do WLED), przekazuje `/dev/snd` jako wejście dźwięku
i trzyma ustawienia oraz scenariusze w `./config`. Model AI jest w obrazie. Potem otwórz
`http://<adres-komputera>:8793/`.

### Python (dla programistów)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[scenario,test]"
python -m droplight --config ~/.config/droplight/config.json --port 8793
pytest -q                      # testy używają sztucznego nagrania
```

W systemie potrzebne są `ffmpeg` i biblioteka PortAudio (`portaudio19-dev`). Panel można rozwijać bez
silnika: `python droplight/web/dev/mock_server.py` serwuje go z udawanymi danymi.

## Pierwsze ustawienia w panelu

Otwórz `http://<adres-komputera>:8793/` i przejdź do zakładki **Ustawienia**.

![Ustawienia](docs/img/settings-pl.png)

1. **Sterowniki diod (WLED)** — wpisz adres IP sterownika WLED (np. `192.168.1.60`), zostaw port `4048`
   i podaj **liczbę diod**. Masz kilka sterowników? Dodaj wszystkie; ich diody są liczone po kolei.
   *Pierwsza dioda w sterowniku* pozwala pominąć diody na początku taśmy.
2. **Układ diod** — powiedz DropLightowi, jak leżą diody:
   - **Prosta taśma** — jedna taśma, np. wzdłuż półki. *Środek taśmy* mówi, gdzie jest jej środek
     (0,5 = w połowie).
   - **Ramka wokół TV** — taśma dookoła telewizora albo lustra. Wpisz numery diod w czterech rogach (lewy dół,
     lewa góra, prawa góra, prawy dół) i numer diody na środku dolnej krawędzi. Taśma może zaczynać się
     w dowolnym miejscu i biec w dowolną stronę.
   - **Kilka odcinków / lamp** — osobne kawałki, np. dwie lampy przy kanapie i taśma za telewizorem. Dla każdego
     ustaw sterownik, zakres diod, miejsce (lewo, prawo, góra, dół, środek), czy stoi pionowo i czy biegnie
     w odwrotną stronę.
3. **Zapisz ustawienia**, naciśnij **Sprawdź układ** i patrz na diody: rogi (albo końce taśmy / środki odcinków)
   zapalają się po kolei w powyższej kolejności, a potem światełko biegnie wzdłuż diod. Jeśli kolejność albo
   kierunek się nie zgadza, popraw numery diod.
4. **Dźwięk** — wybierz wejście (mikrofon USB, karta dźwiękowa, przechwytywacz HDMI). Puść muzykę i sprawdź,
   czy pasek **Głośność wejścia** w zakładce **Na żywo** się rusza. Jeśli ledwo drga, zwiększ **Wzmocnienie**.
5. **Jasność** — suwak na górze. Ustaw też ogranicznik prądu w samym WLED (WLED → Config → LED Preferences)
   zgodnie z zasilaczem; chroni sprzęt bez względu na to, co wysyła DropLight.
6. Wróć do zakładki **Na żywo** i naciśnij duży przycisk, żeby włączyć pokaz.

Dodatkowo: **Źródła muzyki** (foldery z muzyką, Jellyfin, Spotify, rozpoznawanie po dźwięku) — zobacz
[docs/sources.pl.md](docs/sources.pl.md). W zakładce **Efekty** obejrzysz każdy efekt na swoich diodach
i wyłączysz te, które Ci się nie podobają.

## Lampy

Lampy jednokolorowe (np. dwie lampy w rogach pokoju) mogą grać razem z diodami. Dodaj je w
**Ustawienia → Lampy**: nazwa, rodzaj, adres i miejsce (lewo, prawo, środek):

| Rodzaj | Do czego | Jak |
|---|---|---|
| `blebox` | BleBox wLightBox / pixelBox | HTTP `POST /api/rgbw/set` (port 80). Zapytania idą w tle, najwyżej `max_fps` (25) na sekundę, niezmieniony kolor nie jest wysyłany ponownie; po wyłączeniu pokazu lampa wraca do koloru sprzed pokazu. |
| `wled` | sterownik WLED jako jedna lampa | DDP (port 4048), wszystkie `leds` diody w jednym kolorze. |
| `udp_rgb` | własny mostek | jeden pakiet UDP na klatkę: 3 bajty (R, G, B) na lampę, dla wszystkich lamp `udp_rgb` o tym samym adresie i porcie, w kolejności z listy. |

Co robią lampy: w spokojnych częściach powolna fala kolorów (lewa i prawa w przeciwfazie, jasność 35–65 %);
w rozkręcaniu migają na zmianę coraz szybciej, jaśniej i bielej; w dropie błysk na każdy bit — 1 i 3 lewa,
2 i 4 prawa, na „raz” obie — w kolorach palety zmienianych co takt, z białym błyskiem na wejściu dropu; w pauzie
są zgaszone. Lampy po HTTP reagują wolniej niż taśma, więc ich błysk trzyma pełną jasność przez 1/3 bitu.
Suwak jasności działa też na lampy. Podgląd na żywo rysuje lampy jako paski obok diod, a **Test układu** zapala
je po kolei po diodach.

Przykład: `"lamps": [{"name": "Lewa", "type": "blebox", "host": "192.168.1.70", "role": "left"},
{"name": "Prawa", "type": "blebox", "host": "192.168.1.71", "role": "right"}]`.

## Warstwy utworu i model zwrotek (opcjonalnie)

Instalacja: `sudo ./install.sh --layers` (PyTorch na procesor + Demucs, ok. 1 GB na dysku, zalecane 2 GB+ RAM).
DropLight rozdziela wtedy każdy utwór na perkusję, bas, wokal i resztę, kawałek po kawałku od miejsca, które
właśnie gra (utwory już zapisane rozdziela, gdy nic nie gra). Warstwy lepiej pokazują części utworu, a mała
nauczona sieć dołączona do DropLight znajduje **śpiewaną zwrotkę w głośnych fragmentach**: te bity grają
spokojniejszym efektem „groove”, a rozkręcenia i dropy zostają tam, gdzie były. Ustawienia:
`"layers": {"enabled": true, "threads": 4}` i `"parts_model": {"enabled": true, "path": "", "verse_threshold": 0.5}`
(pusta `path` = model dołączony do DropLight; podmieniony plik modelu działa bez restartu). Bez PyTorch obie
funkcje są po prostu pomijane.

## Nauka z tego, co gra (opcjonalnie)

Z `"learning": {"enabled": true, "dir": "~/.local/share/droplight/learning", "max_gb": 2}` DropLight zapisuje
cechy utworów, które grały ze zgranym scenariuszem (pewność ≥ 0,5 przez co najmniej 60 s): spektrogram log-mel
z wejścia (nigdy samego dźwięku), bity utworu i część utworu na każdym bicie. Jeden plik na odtworzenie, do tego
cechy oryginalnego nagrania, gdy są dostępne; folder nigdy nie przekracza `max_gb`. Z tych plików można douczyć
model AI na dźwięku z własnego pokoju. Douczony model wczytuje się z `"model_path"` (puste = model dołączony do
DropLight). Szczegóły: [docs/api.md](docs/api.md#learning-files).

**Podziel się (opcjonalnie, dziękuję!):** w panelu **Ustawienia → Pomóż ulepszyć model** widać, co zostało zebrane,
i można pobrać anonimową paczkę (bez dźwięku, tytułów, wykonawców i dokładnych dat). Dołącz ją do
[zgłoszenia na GitHubie](https://github.com/Guciolek/DropLight/issues/new?template=learning-data.yml); modelowi
najbardziej brakuje danych z innych pokoi, mikrofonów i przystawek. Nic nie wysyła się samo.

## Home Assistant

**Home Assistant 2026.11 lub nowszy** (wbudowany Marketplace):

1. **Ustawienia → Marketplace** → wyszukaj **DropLight**.
2. Wybierz **Zainstaluj** — od razu przejdziesz do ustawień (krok 3), bez ponownego uruchamiania.

**Starszy Home Assistant** z [HACS](https://hacs.xyz): HACS → wyszukaj **DropLight** → **Download**, potem uruchom
ponownie Home Assistanta.

Jeśli DropLight nie pojawia się w wyszukiwarce (odświeżenie katalogu może potrwać kilka godzin), dodaj go ręcznie:
Marketplace → **Dodaj z linku** albo HACS → ⋮ (prawy górny róg) → **Custom repositories**, z adresem
`https://github.com/Guciolek/DropLight` (w HACS typ **Integration**).

3. **Ustawienia → Urządzenia oraz usługi → Dodaj integrację → DropLight**. Podaj adres komputera, na którym
   działa DropLight (np. `192.168.1.50`), i port `8793`.
4. Otwórz **Konfiguruj** przy integracji i wybierz **odtwarzacze**, za którymi DropLight ma podążać. Jeśli
   wybierzesz kilka, wygrywa ten, który akurat gra.

Od tej chwili tytuł, wykonawca, długość i pozycja granego utworu trafiają do DropLighta, który sam
przygotowuje scenariusz.

Encje:

| Encja | Do czego służy |
|---|---|
| `switch` Pokaz | włączanie / wyłączanie pokazu |
| `number` Jasność | 0–255 |
| `button` Test układu | uruchamia test układu |
| `sensor` Część | spokojnie / rozkręcanie / pauza / drop / rytm |
| `sensor` Efekt | bieżący efekt (atrybuty: paleta, charakter) |
| `sensor` BPM | tempo |
| `sensor` Tytuł utworu | atrybuty: wykonawca, źródło, pozycja |
| `sensor` Status utworu | bezczynny / wyszukiwanie / pobieranie / analiza / gotowy / nie znaleziono / za długi / błąd |
| `sensor` Pewność synchronizacji | jak dobrze scenariusz pasuje do tego, co słychać |
| `binary_sensor` Utwór zsynchronizowany | włączony, gdy pokaz idzie według scenariusza utworu |

Podpowiedź: automatyzacja, która włącza **Pokaz**, gdy telewizor zaczyna grać, i wyłącza, gdy przestaje.

## Efekty

33 efekty: **22 na dropy** (fale, pościgi, rogi po kolei, komety, błyski, spirale…), **7 na spokojne
fragmenty** (przejazd kolorów, zorza, gwiazdki, oddech…) i **4 na rozkręcanie** (pościg, słupek, wir,
zwężanie), które przyspieszają i kończą się dokładnie na dropie. Pełna tabela z opisami:
[docs/effects.md](docs/effects.md).

![Efekty](docs/img/effects-pl.png)

## API

Wszystko, co robi panel, jest dostępne przez API REST (JSON) na porcie 8793 — opis w [docs/api.md](docs/api.md)
(po angielsku).

## Gdy coś nie działa

**Pasek głośności wejścia stoi w miejscu**
- Sprawdź, czy w **Ustawienia → Dźwięk** wybrane jest właściwe wejście; `arecord -l` pokazuje karty dźwiękowe.
- Użytkownik usługi musi być w grupie `audio` (skrypt instalacyjny to robi; w Dockerze: `--device /dev/snd`
  i `--group-add audio`).
- Kartę dźwiękową może trzymać inny program. Przy cichym wejściu liniowym zwiększ **Wzmocnienie**.

**Diody nie świecą**
- Czy sterownik WLED odpowiada? Otwórz jego adres w przeglądarce w tej samej sieci.
- Czy pokaz jest włączony (zakładka Na żywo), a jasność większa od zera? Czy sam WLED jest włączony?
- Pakiety DDP muszą dojść do portu UDP 4048 sterownika — bez zapory po drodze; w Dockerze używaj sieci hosta.
- Uruchom **Sprawdź układ**: jeśli nic się nie zapala, zły jest adres IP albo liczba diod.
- Przygaszone albo migające kolory przy pełnej jasności to ogranicznik prądu w WLED albo za słaby zasilacz.

**Światła się spóźniają**
- Przechwytywacz HDMI albo telewizor z obróbką dźwięku dodają opóźnienie; mikrofon przy głośniku albo wejście
  liniowe są szybsze.
- Jeśli możesz, podłącz komputer z DropLightem kablem, a sterownikowi WLED zapewnij dobry zasięg Wi-Fi.
- Efekty albo synchronizacja włączone w samym WLED mogą przeszkadzać DropLightowi; wyłącz je.

**„Nie znaleziono” — utwór nie dostaje scenariusza**
- Sprawdź stan utworu w zakładce Na żywo. *Nie znaleziono*: nie udało się znaleźć pasującego dźwięku — dodaj
  własne pliki albo inne źródło w **Źródłach muzyki**. *Za długi*: ponad limit (domyślnie 20 minut, więc sety
  DJ-skie są pomijane).
- Remiksy, wersje koncertowe i rozszerzone pasują tylko do tej samej wersji; w innym wypadku DropLight zostaje
  przy analizie na żywo.
- YouTube czasem blokuje pobieranie; ponowne uruchomienie skryptu instalacyjnego aktualizuje `yt-dlp`.
- Dziennik: `journalctl -u droplight -n 100` (albo `docker logs droplight`).

## Uwagi prawne

- Pobieranie dźwięku z **YouTube** i **SoundCloud** jest niezgodne z ich regulaminami. Korzystanie z tych źródeł
  to Twój wybór i Twoja odpowiedzialność; możesz je wyłączyć w **Ustawienia → Źródła muzyki**. Twoje pliki
  i Jellyfin nie wymagają pobierania.
- Pobrany dźwięk jest **kasowany zaraz po analizie**. W pamięci podręcznej zostają tylko wyniki analizy (liczby).
- **Spotify** służy wyłącznie do odczytu, co gra, przez Twoją własną aplikację deweloperską. DropLight nie
  sięga po dźwięk ze Spotify.
- Rozpoznawanie przez **Shazam** korzysta z nieoficjalnego dostępu i jest **domyślnie wyłączone**; może w każdej
  chwili przestać działać i może naruszać regulaminy Shazam / Apple.

## Wsparcie

DropLight jest darmowy. Jeśli umila Ci wieczory, możesz postawić mi kawę:

- [buycoffee.to/guciolek](https://buycoffee.to/guciolek)
- [buymeacoffee.com/guciolek](https://buymeacoffee.com/guciolek)

Błędy i pomysły: [zgłoszenia na GitHubie](https://github.com/Guciolek/DropLight/issues).

## Podziękowania

DropLight stoi na świetnych otwartych projektach: [WLED](https://kno.wled.ge), [aubio](https://aubio.org)
(w wydaniu `aubio-ledfx` z projektu [LedFx](https://www.ledfx.app)), [librosa](https://librosa.org),
[NumPy](https://numpy.org), [aiohttp](https://docs.aiohttp.org),
[python-sounddevice](https://python-sounddevice.readthedocs.io) / PortAudio, [FFmpeg](https://ffmpeg.org),
[yt-dlp](https://github.com/yt-dlp/yt-dlp), [ytmusicapi](https://github.com/sigma67/ytmusicapi),
[Mutagen](https://mutagen.readthedocs.io), [AcoustID / Chromaprint](https://acoustid.org)
i [shazamio](https://github.com/shazamio/ShazamIO).

## Licencja

[MIT](LICENSE) © 2026 Guciolek
