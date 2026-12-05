# Źródła muzyki

DropLight robi „wyreżyserowany” pokaz, gdy zna utwór: z wyprzedzeniem analizuje **cały utwór** (bity, spokojne
części, rozkręcanie, dropy), a potem dopasowuje tę analizę do tego, co słyszy wejście audio. Ta strona opisuje,
skąd DropLight wie, **co** gra, i skąd bierze **dźwięk** tego utworu.

```
co gra?                                  skąd dźwięk?                            dopasowanie na żywo
Home Assistant ─┐                        1. Twoje pliki / Jellyfin ─┐
Spotify ────────┼─> /api/media ─> dobór ─> 2. YouTube Music ────────┼─> analiza ─> cache ─> zgranie z wejściem
rozpoznawanie ──┘                        3. YouTube                 │
                                          4. SoundCloud ─────────────┘
```

## 1. Co gra

| Źródło | Jak | Uwagi |
|---|---|---|
| Home Assistant | integracja DropLight przekazuje wybrany `media_player` | działa ze wszystkim, co widzi HA: Spotify, Music Assistant, Sonos, AirPlay, telewizory… |
| `POST /api/media` | dowolny skrypt lub aplikacja | pola poniżej |
| Spotify | Ustawienia → Źródła muzyki → Spotify | bez Home Assistanta; sprawdza co 3 s |
| Rozpoznawanie po dźwięku | Ustawienia → Źródła muzyki → Rozpoznawanie | gdy nic innego nie podaje utworu; domyślnie wyłączone |

Treść `POST /api/media`:

```json
{"title": "Utwór", "artist": "Wykonawca", "duration": 215.0, "position": 12.5, "position_updated_at": 1733400000.0,
 "state": "playing", "content_id": "", "url": "", "isrc": "", "source": "api"}
```

- `url` / `content_id` mogą wskazywać wprost na dźwięk: ścieżkę lokalną, adres `file://`, strumień http(s)
  (Jellyfin, Plex, Music Assistant), id lub link YouTube / YouTube Music albo link SoundCloud.
- `isrc` (gdy znany) daje prawie pewne dopasowanie.
- `position` jest opcjonalne. Bez niego DropLight sam szuka w całym utworze miejsca zgodnego z wejściem.

`GET /api/state` pokazuje `song.identified_by` (`home_assistant`, `api`, `spotify`, `recognition`) oraz
`song.match = {provider, id, title, artist, duration, score}` — skąd pochodzi analizowany dźwięk.

## 2. Skąd dźwięk

Ustawienia → **Źródła muzyki** (sekcja `scenario` w konfiguracji):

```json
"scenario": {
  "providers": ["local", "ytmusic", "youtube", "soundcloud"],
  "prefer_local": true,
  "library_dirs": ["/muzyka"],
  "jellyfin": {"url": "http://jellyfin.local:8096", "api_key": "..."}
}
```

Źródła są sprawdzane w kolejności `providers`; wygrywa pierwsze z zaakceptowanym wynikiem. Gdy pobieranie się nie
uda (zablokowany film, wymagane logowanie), próbowane jest następne źródło.

**Dopasowanie.** Każdy wynik wyszukiwania dostaje ocenę 0..1:
- długość: ±3 s to mocne dopasowanie, do ±6 s słabe, więcej = odrzucony,
- słowa tytułu i wykonawcy (bez polskich znaków, interpunkcji, „official video” itp.),
- wersja: radio edit nigdy nie zastąpi extended mixu, remix / live / cover / slowed są odrzucane, chyba że
  odtwarzacz o nie prosił,
- ISRC: ten sam ISRC to (prawie) pewne trafienie.

### Twoje pliki (`local`)
- `library_dirs`: foldery z MP3, FLAC, M4A, OGG, OPUS, WAV…; tytuł / wykonawca / ISRC / długość z tagów
  (mutagen). Pliki bez tagów nazwij `Wykonawca - Tytuł.ext`. Indeks jest zapisywany obok scenariuszy
  i odświeżany najwyżej co 5 minut (czytane są tylko nowe lub zmienione pliki).
- `prefer_local`: Twoje pliki są sprawdzane najpierw, nawet gdy odtwarzacz podał id z YouTube.
- **Jellyfin**: adres serwera + klucz API (Panel Jellyfin → Klucze API). DropLight szuka po tytule i pobiera
  oryginalny plik z Twojego serwera.
- **Plex / Music Assistant**: nie ma wyszukiwania w Pleksie; wyślij adres strumienia w `url` (albo niech
  odtwarzacz poda go w `content_id`) — DropLight przeanalizuje go bezpośrednio.

Najlepsza jakość, bez usług firm trzecich.

### YouTube Music, YouTube (`ytmusic`, `youtube`)
Wyszukiwanie utworów w YouTube Music (`ytmusicapi`, w razie problemu yt-dlp) daje wersje studyjne z dokładną
długością; zwykłe YouTube (yt-dlp) znajduje resztę. Instalacja: `pip install "droplight[scenario]"` (+ `ffmpeg`).

### SoundCloud (`soundcloud`)
yt-dlp `scsearch`. Wiele klubowych remiksów i bootlegów jest tylko tam. Link SoundCloud w `url` / `content_id`
jest używany wprost.

## 3. Spotify (co gra, bez Home Assistanta)

DropLight czyta tylko informację, co gra (tytuł, wykonawcy, długość, pozycja, ISRC) przez Spotify Web API — nigdy
nie sięga po dźwięk ze Spotify; dźwięk do analizy pochodzi ze źródeł powyżej.

1. Wejdź na <https://developer.spotify.com/dashboard> i zaloguj się (zaakceptuj regulamin dla deweloperów).
2. **Create app**: nazwa i opis dowolne, np. „DropLight”.
3. **Redirect URI**: dokładnie `http://127.0.0.1:8899/callback` (Spotify nie przyjmuje `localhost`).
4. Zaznacz **Web API**, zapisz.
5. Skopiuj **Client ID** (client secret nie jest potrzebny — DropLight używa Authorization Code + PKCE)
   do Ustawienia → Źródła muzyki → Spotify.
6. Kliknij **Połącz ze Spotify**, zaloguj się i zezwól na dostęp. Przeglądarka pokaże „nie można połączyć
   z 127.0.0.1” — to normalne. Skopiuj cały adres z paska adresu, wklej w panelu → **Zakończ łączenie**.
7. Słuchasz na innym koncie niż właściciel aplikacji? Dodaj je w zakładce **User Management** aplikacji.

Token odświeżania jest zapisany w `spotify_token.json` obok pliku konfiguracji (uprawnienia 600). **Odłącz**
go usuwa. API: `POST /api/spotify/auth_url {client_id}`, `POST /api/spotify/callback {url}`,
`GET /api/spotify/status`, `POST /api/spotify/disconnect`.

## 4. Rozpoznawanie po dźwięku

Gdy przez 15 s żaden odtwarzacz nie podał utworu i nie działa scenariusz, DropLight nagrywa ~10 s z wejścia audio
i pyta usługę rozpoznawania. Sprawdza ponownie co 60 s (utwór mógł się zmienić) i po utracie synchronizacji;
najwyżej jedno zapytanie na 20 s i 40 na godzinę, rzadziej, gdy nic nie znajduje.

```json
"recognition": {"enabled": false, "acoustid_key": "", "shazam": false, "interval_s": 60, "clip_s": 10, "idle_s": 15}
```

- **AcoustID** (oficjalne): darmowy klucz aplikacji z <https://acoustid.org/new-application>, wymaga `fpcalc`
  (pakiet `chromaprint` / `libchromaprint-tools`) i `pip install "droplight[recognition]"`. Chromaprint jest
  zrobiony do całych plików, więc rozpoznaje głównie początek utworu.
- **Shazam przez shazamio** (nieoficjalne, domyślnie wyłączone): rozpoznaje dowolny fragment i podaje pozycję
  w utworze, ale to odtworzone (nieoficjalne) API — może przestać działać w każdej chwili, a korzystanie z niego
  może naruszać regulamin Shazam / Apple. Włącz tylko, jeśli to akceptujesz.

Bez pozycji od usługi DropLight szuka w całym przeanalizowanym utworze; gdy 16-sekundowe okno pasuje w kilku
miejscach (powtarzany refren), pamięta kandydatów i wybiera ten, który dalej się zgadza.

## Uwagi prawne

- Pobieranie dźwięku z **YouTube** i **SoundCloud** jest niezgodne z ich regulaminami. DropLight zachowuje tylko
  analizę (kilka kB liczb na utwór), nigdy dźwięku, ale za samo pobieranie odpowiadasz Ty. Gdzie się da, używaj
  własnych plików / serwera multimediów — to także lepsza jakość.
- **Spotify**: używany jest tylko endpoint Web API „currently playing”, z Twoją własną aplikacją deweloperską,
  zgodnie z regulaminem Spotify Developer. Dźwięk ze Spotify nie jest pobierany.
- **Shazam**: nieoficjalne API (patrz wyżej).
- **AcoustID** to otwarta usługa; obowiązują jej zasady (najwyżej jedno zapytanie na sekundę — DropLight jest
  daleko poniżej).
