# Kartodrom Gostyń – tor do Assetto Corsa

Generator moda toru [Kartodrom Gostyń](https://kartodrom-gostyn.pl/) do Assetto Corsa (2014). Geometria powstaje
z danych, a nie z ręcznie modelowanej siatki. Oś i szerokość toru są zmierzone na ortofotomapie GUGiK, wysokości
pochodzą z NMT GUGiK, a bandy z opon, tarki, linię startu, padok i otoczenie toru odrysowano ze zdjęcia. Python liczy
siatki, Blender uruchamiany z wiersza poleceń robi tekstury, materiały i FBX, a plik toru KN5 zapisuje sam Python
(`kn5.py`) – ksEditor nie jest potrzebny.

**Status:** kompletny tor z otoczeniem (trybuny, budynki, drzewa, padok), jeżdżony w grze od 4.11.2026 – patrz
[Pierwszy przejazd](#5-pierwszy-przejazd-w-ac). Fizyka nawierzchni ma wartości jak na torach Kunos, do dalszego strojenia.

| | |
|---|---|
| Długość | 778 m po osi (oficjalnie 800 m) |
| Szerokość | 6,6–10,4 m, prosta startowa ok. 10 m |
| Wysokość | 90,3–91,2 m n.p.m. |
| Kierunek | zgodnie z ruchem wskazówek zegara |
| Pola startowe / boksy | 10 / 10 |
| Rekord toru (gokarty z wypożyczalni) | 50,434 s; tempo wyścigowe ok. 54 s – punkty odniesienia przy strojeniu fizyki |

---

## Szybki start

```
git clone https://github.com/Emenowicz/ac-gostyn.git
cd ac-gostyn
python3 build.py fetch-ortho     # jednorazowo: ortofotomapy (~80 MB, ok. 2,5 min) do tekstury terenu
python3 build.py fetch-trees     # jednorazowo: modele drzew CC0 z Poly Haven (~420 MB) do tekstury drzew
python3 build.py all             # walidacja + FBX + KN5 + pliki moda -> build/
py build.py install              # (Windows) kopiuje tor do gry
```
Potem [pierwszy przejazd w AC](#5-pierwszy-przejazd-w-ac).

---

## 1. Wymagania

| Do czego | Co | Uwagi |
|---|---|---|
| budowanie toru (Mac lub Windows) | [Python](https://www.python.org/downloads/) 3.9+ | tylko biblioteka standardowa, bez `pip install` |
| eksport FBX | [Blender](https://www.blender.org/download/) 4.x lub 5.x | testowane na 5.2.2 |
| gra (tylko Windows) | Assetto Corsa ze Steam | najlepiej z Content Managerem i Custom Shaders Patch; ksEditor (`assettocorsa\sdk\editor\ksEditor.exe`) tylko do podglądu modelu |

Generator szuka Blendera kolejno: w zmiennej `BLENDER`, jako `blender` w `PATH`, w `/Applications/Blender.app` (macOS).
Na Windowsie najprościej ustawić zmienną (ścieżka zależy od wersji):
```
$env:BLENDER = "C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"   # PowerShell
```
Na Windowsie zamiast `python3` zwykle używa się `py` albo `python`.

## 2. Budowanie

```
python3 test_trackgen.py         # szybki test geometrii (bez Blendera, kilka sekund)
python3 build.py validate        # tylko geometria + walidacja + podglądy
python3 build.py all             # walidacja + FBX (Blender w tle) + KN5 + pliki moda
py build.py install              # kopiuje folder toru do gry (gra musi być zamknięta)
```
Bez `fetch-ortho` tor też się zbuduje, ale teren dostanie jednolity kolor zamiast zdjęcia. Bez `fetch-trees` drzewa
dostaną proste, proceduralne sprite'y (`textures.tree_atlas`) zamiast wyrenderowanych z modeli.

Wynik w `build/`:
```
build/fbx/kartodrom_gostyn.fbx            model (do podglądu w ksEditor)
build/fbx/kartodrom_gostyn.materials.json materiały (shadery, wartości, tekstury) – z nich kn5.py zapisuje KN5
build/fbx/texture/*.png                   tekstury (ortho.png / ortho_near.png = ortofotomapy 4096², po ok. 20 MB)
build/fbx/kartodrom_gostyn.blend          ten sam model do obejrzenia w Blenderze
build/content/tracks/kartodrom_gostyn/    folder moda: kartodrom_gostyn.kn5, models.ini, data/surfaces.ini,
                                          ui/ui_track.json, ui/preview.png (widok z lotu ptaka, render Blendera),
                                          ui/outline.png (zarys)
build/preview.svg                         podgląd z góry
build/ortho_overlay.svg                   model na ortofotomapie – otwórz w przeglądarce, żeby sprawdzić dane
```

## 3. Walidacja

`build.py` przerywa budowanie, gdy tor jest niegrywalny, i ostrzega, gdy coś wymaga spojrzenia człowieka.

- **Błąd:** długość poza 800 m ±5%, szerokość poza 5–13 m, dziura w asfalcie, przecinające się krawędzie,
  zawinięte pobocze, banda na asfalcie, odwrócona ściana, ponad 65 534 wierzchołków na obiekt (limit KN5).
- **Ostrzeżenie:** szerokość poza oficjalnymi 7–10 m, banda na tarce (chyba że oznaczona `on_kerb`), nachylenie
  powyżej 8%, promień krawędzi asfaltu poniżej 2,5 m, lista wartości tymczasowych.

## 4. KN5

`build.py all` zapisuje KN5 sam (`kn5.py`, czysty Python): `build/content/tracks/kartodrom_gostyn/kartodrom_gostyn.kn5`,
z tymi samymi materiałami, które dostałby w ksEditorze (`build/fbx/kartodrom_gostyn.materials.json`). Układ pliku
i konwencje (osie AC, odwrócone v, kierunek tangentu, macierze `AC_*`) są odczytane z KN5 zapisanego przez ksEditor
i sprawdzone na nim: tekstury i materiały wychodzą identyczne, normalne i UV co do setnych stopnia. Potem:

```
py build.py install        # kopiuje folder toru do gry ($AC_ROOT, domyślnie Steam: ...\steamapps\common\assettocorsa)
```
Gra musi być wtedy zamknięta.

### Ręcznie w ksEditor (opcjonalnie, tylko Windows)

Do obejrzenia modelu albo gdyby gra nie przyjęła KN5 z `kn5.py`:

1. Skopiuj na PC z Windowsem cały folder `build/fbx/` (FBX razem z `texture/` i `kartodrom_gostyn.fbx.ini`) oraz
   `build/content/`. ksEditor jest w grze: `assettocorsa\sdk\editor\ksEditor.exe` (uruchamiaj z tego folderu).
2. File → Import → `kartodrom_gostyn.fbx`.
3. W zakładce Scene zaznacz węzeł **MODEL: kartodrom_gostyn.fbx**, potem File → **Load Persistence** →
   `kartodrom_gostyn.fbx.ini`. Ten plik (format „Save Persistence” ksEditora, generuje go `persistence.py`) ustawia
   wszystkie materiały naraz – shadery, wartości i tekstury – oraz flagi obiektów (bez cieni dla płaskich powierzchni).
   Ręcznie nie trzeba niczego klikać; dla porządku, co w nim jest:

   | Materiał | Shader | Tekstury | Gdzie |
   |---|---|---|---|
   | `road` | `ksMultilayer_fresnel_nm` | `road_macro`, `mask_r`, detal `road`, `road_nm` – niżej | asfalt, płyty dodatkowego asfaltu |
   | `kerb` | `ksPerPixelNM` | `kerb`, `kerb_nm` | tarki (paski czerwono-żółte) |
   | `kerb_apron` | `ksPerPixelNM` | `kerb_apron`, `kerb_apron_nm` | wylewki z czerwonego betonu (`1APRON`) |
   | `kerb_concrete` | `ksPerPixelNM` | `kerb_concrete`, `kerb_concrete_nm` | szare betonowe wylewki (`2APRON`) |
   | `kerb_apron_red` | `ksPerPixelNM` | `kerb_apron_red`, `kerb_apron_red_nm` | czerwona wylewka bez niebieskiego przed metą (`3APRON`) |
   | `concrete` | `ksPerPixelNM` | `concrete`, `concrete_nm` | schody z padoku i przy wieży sędziowskiej |
   | `tyre_red`, `tyre_yellow`, `tyre_black` | `ksPerPixelNM` | `tyre_red`, `tyre_red_nm` itd. | opony band (`TYRES_*`, bez fizyki); tekstura w pasach `trackgen.TYRE_V`: bok dolnej opony (błoto, smugi gumy), boki pozostałych, górny bok z napisami, wnętrze otworu, jego dno |
   | `paint_white` | `ksPerPixelNM` | `paint_white`, `paint_white_nm` | linie krawędzi i korytarzy (`LINES_WHITE`, `LINES_LANES`) |
   | `paint_mint` | `ksPerPixelNM` | `paint_mint`, `paint_mint_nm` | pola startowe (`LINES_GRID`) |
   | `chequer` | `ksPerPixelNM` | `chequer`, `chequer_nm` | linia startu i mety (`LINES_START`) |
   | `ortho_near` | `ksMultilayer_fresnel_nm` | `ortho_near`, `ortho_near_mask`, detale – niżej | pobocze i teren w okolicy toru (ortofotomapa 5 cm, `1GRASS`, `2GRASS`) |
   | `ortho` | `ksMultilayer_fresnel_nm` | `ortho`, `ortho_mask`, detale – niżej | dalszy teren (`3GRASS`) |
   | `collider` | `ksPerPixelAT` | `collider` (w pełni przezroczysta) | kolizja band `1WALL`: niewidoczna, tylko fizyka |

   **Jak liczy `ksMultilayer_fresnel_nm`** (z CSP jest to jego odtworzony shader, `recreated/ksMultilayer_fresnel_nm_ps.fx`
   w repozytorium acc-shaders): `txDiffuse` × (detale R…A ważone kanałami `txMask`) × `magicMult`. Detale próbkuje
   po **pozycji w świecie** × `multR…multA`, czyli to liczba powtórzeń na metr (kafel 1,5 m → 0,667), a jedną mapę
   normalnych detalu `txDetailNM` po UV siatki × `detailNMMult`. `ksAlphaRef` = −193 włącza w CSP losową wariację
   kafli detalu (mniej widać powtórzenia); `ksSpecular` ten shader pomija, połysk daje tylko fresnel.
   Oświetlenie (`ksAmbient` / `ksDiffuse` 0,4 / 0,4 dla asfaltu i trawy, 0,35 / 0,35 dla reszty) i wypadkowa
   jasność powierzchni (diffuse × detal × `magicMult`: trawa ok. 0,3, asfalt ok. 0,31) są jak na torach Kunos
   (Magione, Drift); domyślne ksEditora (0 / 0,8) dają czarny cień i prześwietlone słońce. Jasne tekstury (białe
   i kolorowe malowanie, namioty, żółte budynki, domy w tle, beton, siatka, żółte opony) mają niższe oświetlenie
   (`blender_build.LIGHT_LEVEL`, 0,2–0,3), tak żeby tekstura × (`ksAmbient` + `ksDiffuse`) była jak na podobnych
   materiałach Magione (linia startu 0,48, budynki 0,25–0,37, otoczenie 0,21) – przy 0,35 raziły w grze.

   **Ortofotomapy z detalem.** Z bliska piksel 5 cm jest rozmyty, więc na zdjęcie nakłada się powtarzalny detal:
   trawa (`grass_detail`, kafel 1,5 m) albo goła ziemia – wytarte pobocza, piach, żwir (`soil_detail`, kafel 2 m).
   Który detal gdzie, mówi maska `<zdjęcie>_mask.png` liczona ze zdjęcia: R = trawa, G = bez trawy, B = A = 0.
   Kolor zostaje ze zdjęcia, detal (szarawy mnożnik o średniej 0,8, stąd `magicMult` = 1,25) dodaje źdźbła, grudy
   i kamyki. Zdjęcie lotnicze przez zamglenie ma bladą, niebieskawą trawę – w ostrym słońcu gry wyglądała jak
   prześwietlona – więc build podbija mu nasycenie (×1,8) i lekko przyciemnia (×0,92, `textures.grade_photo`).
   Trawa i ziemia są matowe (fresnel 0). Podgląd w `.blend` pokazuje zdjęcie już z detalem (FBX niesie samo zdjęcie).

   **Asfalt** działa tak samo: bazą jest `road_macro` – jasność asfaltu ze zdjęcia 5 cm (zjeżdżona linia jazdy,
   jaśniejsze i ciemniejsze odcinki; bez białych linii, opon i trawy, kontrast × 1,5 (`textures.MACRO_GAIN`), żeby smugi gumy i piasku było widać z kokpitu, przycięte do −18…+30 %, bo głębsze ciemne plamy
   to cień drzew, który AC rysuje sam), detalem kafel `road` 8 × 8 m (2048 px, bez wyróżniających się plam, żeby
   nie było widać powtórzeń). Maska `mask_r` = sam kanał R, `magicMult` = 1,5 (baza jest szara, 0,5 = mediana asfaltu
   toru). Połysk pod niskim kątem jest słabszy niż u Kunos (`fresnelMaxLevel` 0,5 zamiast 1,8): ich asfalt ma maskę
   odbić w kanale alfa tekstury, nasz `road_macro` nie. Bez zdjęcia (`build.py` bez ortofotomapy) asfalt ma zwykłe
   UV kafla i wystarczy `ksPerPixelNM` z `road` / `road_nm`.

   Mapy normalnych są w konwencji OpenGL (zielony = +v). Gdyby faktura wyglądała jak wklęsła zamiast wypukłej,
   odwróć kanał zielony (albo ustaw mnożnik normalnych na ujemny).

4. Zapisz jako tor: File → Save as KN5, pod nazwą `kartodrom_gostyn.kn5`, do folderu
   `content\tracks\kartodrom_gostyn\` (tego z `build/content/`, albo od razu do gry).

Nazwy menu mogą się nieco różnić między wersjami ksEditor.

## 5. Pierwszy przejazd w AC

1. `py build.py install` (albo skopiuj `build\content\tracks\kartodrom_gostyn` z plikiem `.kn5` do
   `assettocorsa\content\tracks\`).
2. Uruchom AC (najwygodniej przez Content Manager) → Practice → tor „Kartodrom Gostyń”; gokart: darmowy mod
   Sodikart Sodi RT10 w wariancie **GX270** (`ad_sodi_rt10`) – ten sam silnik Honda GX270 (~10 KM) co gokarty
   wypożyczalni (Caroli Stinger i in.); GX390 ma 13 KM i jest o ok. 2 s szybszy od rekordu.
3. Sprawdź:
   - [ ] tor ma prawdziwy rozmiar (nie 100× za duży lub za mały);
   - [ ] auto pojawia się na prostej startowej, przodem w kierunku nawrotu;
   - [ ] czas okrążenia liczy się na linii z szachownicą;
   - [ ] trawa zwalnia, bandy z opon i granica terenu zatrzymują;
   - [ ] czas okrążenia gokartem jest w okolicy 50–52 s.

### Rozwiązywanie problemów

| Objaw | Poprawka |
|---|---|
| auto stoi tyłem do kierunku jazdy | `"spawn_flip": true` w `data/track.json` |
| auto spada przez tor | nawierzchnię daje nazwa obiektu (`1ROAD`, `1GRASS` itd.) – sprawdź, czy jej klucz jest w `SURFACES` w `build.py` |
| przejeżdża się przez bandy albo wybija w powietrze | `WALL` nie może być w `SURFACES` w `build.py` – to wbudowana nawierzchnia AC dla ścian (`1WALL`, `2WALL`); zdefiniowana jako zwykła, robi ze ścian podłoże |
| za mała lub za duża przyczepność | `FRICTION` w `SURFACES` w `build.py` (z tego powstaje `data/surfaces.ini` w folderze moda) |
| tor z ksEditora 100× za duży lub za mały | zmień `apply_scale_options` w `blender_build.py` (`FBX_SCALE_ALL` → `FBX_SCALE_UNITS`); KN5 z `kn5.py` tego nie dotyczy |
| tor z ksEditora leży na boku | dodaj `bake_space_transform=True` do eksportu w `blender_build.py` |

Po każdej zmianie: `python3 build.py all` i `py build.py install` (przy zamkniętej grze).

## 6. Poprawianie toru

Geometrię poprawia się wyłącznie w `data/`. Generator tylko czyta te pliki, więc nie trzeba niczego edytować ręcznie
w modelu. Po zmianie uruchom `python3 build.py validate` i obejrzyj `build/ortho_overlay.svg`.

| Plik | Zawartość |
|---|---|
| `data/centerline.csv` | oś toru `x,y,z,width` co 2 m; x – wschód, y – północ [m], z – m n.p.m.; pętla zamknięta niejawnie |
| `data/features.json` | `start_finish` (linia startu), `grid` (środki namalowanych pól startowych), `painted_lines` (linie korytarzy), `barriers` (bandy z opon), `kerbs` (tarki), `extra_asphalt` (skróty, wjazdy) |
| `data/elevation.csv` | siatka wysokości terenu co 2 m (GUGiK NMT; 4 m rozmywało np. nasyp pod trybunami) |
| `data/surroundings.json` | otoczenie poza terenem do ok. 700 m (`fetch-surroundings`): grunt co 10 m, drzewa, budynki |
| `data/track.json` | parametry; lista `placeholder` to wartości tymczasowe, `sources` to źródła danych |

Współrzędne są w metrach względem punktu `origin_lat_lon` z `track.json`. Tarka powstaje tam, gdzie krawędź asfaltu
leży bliżej niż `kerb_snap_m` od linii z `kerbs`; jej szerokość to `width` tej tarki (zmierzona przez `fit-kerbs`). Tarka zaczyna się
na krawędzi asfaltu, a krawędź asfaltu to malowana biała linia. `"style"` tarki: `stripes` (domyślnie, paski czerwono-żółte),
`apron` (wylewka: pas czerwony, pas niebieski i biały brzeg), `apron_red` (sama czerwona z białym brzegiem – przed
metą), `concrete` (szara betonowa wylewka). Trawa przy torze leży
trochę wyżej niż asfalt (`GRASS_LIFT_M` = 4 cm w `trackgen.py`), a tarki i wylewki są przejściem z jednego na drugie:
tarka w paski wznosi się od asfaltu, ma garb 5 cm przy trawie (tam ciągły czerwony brzeg) i schodzi na poziom trawy,
wylewki to równa pochylnia 0 → 4 cm (`KERB_PROFILE`). Gdzie tarki nie ma, trawa wznosi się tak samo od krawędzi
asfaltu, a na końcach tarki garb płynnie przechodzi w tę pochylnię. Wylewki mają własną nawierzchnię `APRON` ze
słabszą wibracją niż `KERB`.
Tarka zwęża się do szpica na końcach na długości `"taper_m": [początek, koniec]` (w metrach, w kierunku jazdy;
domyślnie `kerb_taper_m` z `track.json`), bez zwężenia tam, gdzie styka się z inną tarką. `"behind": {"style", "width"}`
dodaje drugi pas między tarką a trawą, płasko na poziomie trawy i zwężający się razem z tarką (przy `s2_apex`
czerwono-niebieski beton za paskami).
Banda z `"on_kerb": true` może stać na tarce, a `"height"` nadpisuje jej wysokość (np. 0,25 m dla pojedynczej opony
leżącej przy wierzchołku). `"rows": 2` – dwa rzędy opon obok siebie (0,58 m, symetrycznie wokół odrysowanej linii: przegroda między
prostymi, ścieżka przy skrócie zachodnim), z `"row2": {"side", "tyres"}` drugi rząd z boku w innym kolorze
(czarny pierścień wokół `tyre_ring`); drugi rząd urywa się przy innej bandzie. `"tyres": "black"` – banda z samych czarnych, niemalowanych opon (`TYRES_BLACK`: rząd
wzdłuż skarpy na południu, skrót zachodni, przegroda w nawrocie C), inaczej bloki czerwone / żółte.
`"stands"`: linie trybun wzdłuż prostej startowej – rząd ławek (czerwone deski na ciemnych nogach) i za nimi, od strony
z dala od toru, siatkowe ogrodzenie 1,8 m ze słupkami (`STANDS`, `FENCE` z teksturą siatki z przezroczystością; siatka
dostaje też kolizję w `1WALL`); obrys ławek z ortofotomapy 5 cm, wygląd ze zdjęć toru.
`"road_lines"`: linie na asfalcie toru (`colour`, `width`, opcjonalnie `"dash": [kreska, przerwa]` po `solid_m`
metrach ciągłej) – żółte linie zjazdu do pitu ułożone porządnie, nie jak na zdjęciu: osobny pas 2,3 m przy lewej krawędzi – przy zjeździe 20 m
przerywanej, 22 m ciągłej i łuk do alei padoku, przy wyjeździe łuk z alei na linię korytarza, ciągła 12 m za wylotem,
potem przerywana; `"arrows"`: malowane strzałki (`at`, `dir`, `length`) – `LINES_YELLOW_ROAD`, materiał `paint_yellow`.
`ideal_line` w `road_lines` to żółta przerywana linia przejazdu wokół całego toru, odczytana z ortofotomapy 5 cm.
`"brake_lines"`: miejsca hamowania – biały pas (`bar`), napis HAMUJ (`at`, `dir` jak w `road_text`) i cienka czerwona linia
(`red`), `LINES_BRAKE`. `"cracks"`: pęknięcia asfaltu (`points`, `width`, `kind`: `sealed` – zalane jasną masą i znów
pęknięte w środku, `open` – cienkie, ciemne), tylko wygląd, `LINES_CRACKS` z teksturą `crack`; przebieg z ortofotomapy, wygląd ze
zdjęcia z ziemi. Cienkie jasne i ciemne linie w poprzek toru przy zachodnim nawrocie to przewody i ich cienie, nie pęknięcia.
Kępy nieskoszonej trawy (`LONG_GRASS`, `trackgen._tufts`) powstają same: przy bandach, ogrodzeniach i (niższe) za tarkami, tylko tam,
gdzie na ortofotomapie jest zielono; bez kolizji, bez pobranej ortofotomapy ich nie ma.
`"front_fence"` (w `stands`): niski płotek przed ławkami od strony toru na całej długości, `offset` metrów przed linią trybun (z ortofotomapy ok. 1,2; pierwszy rząd ławek sięga 0,8 m przed linię). `"tents"`: białe
namioty sędziowskie (`at`, `size`, `turn`; przy linii startu i po drugiej stronie toru, przy oponach, gdzie kolorowe przechodzą w czarne) z kolizją.
`"banners"`: banery 3 × 0,9 m z oficjalnym logo toru (`data/logo_kartodrom.png` ze strony kartodrom-gostyn.pl,
przycięte do owalu) na wskazanym ogrodzeniu (`fence`, `at_m` metrów wzdłuż niego), zwrócone do toru.
`"paint"`: malunki na padoku – `kind: "grid"` (czworokąt pocięty na pasy: dwa rzędy po 10 pól, co drugie zielone,
między nimi niebieski pas alei, białe obrysy) i `kind: "line"`; leżą 1 cm nad płytą (`LINES_*_PAINT`). Linie `colour: "worn"` i `"faint"` to stara biała farba,
starta i ledwo widoczna (tekstura `paint_worn` z przezroczystością): `yard_*` na parkingu to pozostałości placu manewrowego
(pasy, łuki i przekreślone pola), odrysowane ze zdjęcia lotniczego.
`"buildings"`: obrys (z dachu na ortofotomapie), wysokość, elewacja, `roof` – materiał dachu (np. `roof_red`),
`sign_edge` – ściana z własną teksturą `<elewacja>_sign` rozciągniętą raz na całą ścianę (krawędź k łączy punkty k i k+1),
`signs` – `{krawędź: materiał}` dla kolejnych takich ścian; kolizja w `1WALL` (`BLDG_*`). Elewacje: `club` – biały główny
budynek z wąskimi oknami u góry; `annex` – dobudówka przed nim (4,7 m wg modelu powierzchni): front narysowany
z prostopadłego zdjęcia autora projektu (szyld „Kartodrom Gostyń”, okna, czerwone pola, baner GOKARTY bez logo
sponsorów), drzwi na północ od banera umowne; `booth` – wieża sędziowska 4,2 × 4,2 m, 5,8 m nad progiem drzwi, front ze zdjęcia
autora; `garage` – grafitowy garaż z dwiema bramami od wschodu; `shed` – blacha z bramą roletową. Dodatkowe klucze
wieży: `base_at` – punkt, od którego liczy się wysokość (próg drzwi u stóp skarpy), `roof_drop` – spadek dachu do tyłu,
`overhang` – cofnięty parter (`height`, `inset`), `awning` – okap (tu: czarna blachodachówka nad oknami),
`floodlights` – lampy LED na dachu.
`"model": "<nazwa>"` (przy `sign_edge`) zastępuje ściany i dach modelem z `assets/<nazwa>.blend`, który można poprawiać
ręcznie w Blenderze; tak zrobione są wieża sędziowska (`race_control`), dobudówka (`club_annex`), garaże (`kart_garage`), klub (`club`) i wiata serwisowa gokartów (`kart_service`). Osie modelu: metry, z w górę, początek na ziemi
pośrodku frontu, x w prawo patrząc na front, y w głąb budynku. Materiały dowolne: `model_bake.py` łączy widoczne obiekty
i wypala kolor z cieniami zakamarków oraz relief do jednej tekstury 2048 px (ok. 20 s, tylko po zmianie pliku;
wynik w `build/cache/models/`; większy budynek może mieć w scenie własną właściwość `texture_px`, np. 4096). Bez Blendera zostaje bryła z obrysu; kolizja zawsze idzie z obrysu. `"boards"`: tablica wyników na dwóch słupach za ostatnimi oponami po lewej na
prostej startowej. `"lamps"`: `[x, y, wysokość]` – latarnie (klosze widać na ortofotomapie). `"stairs"`: schody
z czerwono-żółtą barierką po obu stronach (padok–trybuny, po obu bokach wieży); `"open": true` – stalowe, ażurowe (do
drzwi wieży; ich dokładny przebieg jest przybliżony). `"cones"`: pachołki `[x, y]` (0,5 m) bez kolizji, na tarce albo na trawie; przy wierzchołkach stoją tam,
gdzie ortofotomapa z 2026 r. pokazuje ich cienie, obok pojedynczych opon (`tyre_groups` `apex_*` z `"on_kerb": true`).
`"cars"`: zaparkowane auta – `model` (`assets/car_hatch`, `car_sedan`,
`car_estate`, `car_mpv`, `car_suv`, a także gokarty wypożyczalni `kart_rental` przy wiacie serwisowej), lakier `paint` (`"#rrggbb"`, przemalowuje węzeł RGB o nazwie `paint`), środek `at` i `heading` (kierunek maski w stopniach od wschodu, przeciwnie do zegara); z kolizją, bez Blendera ich nie ma.
`"photo_clean"`: plamy
na zdjęciu terenu (opony i klosze latarni, które mają własne modele) zaklejane trawą z miejsca przesuniętego o `from` metrów.
`"photo_shadows"`: obrysy miejsc, gdzie na zdjęciu na asfalt toru pada cień drzew – mapa jasności `road_macro` bierze
tam jasność asfaltu obok (cienie rysuje gra). `"road_text"`: napis
„KARTODROM GOSTYŃ” na lewym pasie za linią startu (`LINES_TEXT`, materiał `road_text`); na zdjęciu lotniczym z kwietnia
2026 jeszcze go nie ma, położenie (ok. ±1 m) ze zdjęcia z września 2026.
`"landmarks"`: to, co widać na horyzoncie (`FAR_MARK_*`): wieża i nawa kościoła św. Małgorzaty (`tower`, `gable`; obrys z OSM,
wysokości 41 / 24 m z modelu powierzchni), schody (`steps`) i pomnik z krzyżem (`monument`) na górce za padokiem,
kopuła silosu 700 m na północ (`silo`), na górce latarnie (`lamp_posts`), maszt (`mast`) i słupki z łańcuchem dookoła szczytu
(`chain`; `gaps` – przerwy w stopniach od wschodu) – miejsca przybliżone, ze zdjęć z toru. `fetch-buildings` pomija budynek, na którym stoi taki obiekt.
`"trees"`: `[x, y, promień korony, wysokość]` – drzewa 3D (`TREES`, bez fizyki): po cztery skrzyżowane pionowe
płaszczyzny z teksturą z przezroczystością (`ksPerPixelAT`), oświetlone jak grunt. Atlas `tree.png`: osiem rodzajów
obok siebie (0 klon, 1 dąb, 2 wierzba, 3 iglak, 4 brzoza, 5 jesion, 6 ciemny grab do ziemi, 7 krzew), dobieranych do proporcji
drzewa (`trackgen.tree_kind`), żeby sprite nie był rozciągany; piąta liczba w wierszu wymusza rodzaj (iglak tylko tak). Każdy w dwóch widokach (drugi obrócony
o 90°), sąsiednie płaszczyzny pokazują różne widoki. Renderuje go `tree_bake.py` w Blenderze (Cycles) z modeli CC0 Poly
Haven pobranych przez `fetch-trees` (`build.py: TREE_MODELS`); drzewa liściaste są składane z pnia, gałęzi i kęp (całych koron
modeli) w obrysie danego gatunku (`tree_bake.KINDS`), bo modele są śródziemnomorskie i rzadkie. Render trwa ok. minuty, wynik leży w `build/cache/tree_atlas.png` i jest liczony od
nowa dopiero po zmianie `tree_bake.py` lub modeli. Korony z liśćmi wykryte na zdjęciu po kolorze i fakturze, drzewa bez liści na zdjęciu z kwietnia (szpaler przy
drodze na wschodzie, skarpa na południu) i iglaki przy zachodnim parkingu rozstawione ręcznie – do poprawiania w pliku.
Drzewa bliżej niż 27 m od osi toru (`trackgen.CLUMP_TREE_M`) nie są sprite'ami: `_clump_trees` buduje pień, gałęzie i kępy liści
(`TREES_TREE_CLUMP`, tekstura `tree_clump.png` też z `tree_bake.py`, `TREES_BARK*`). `"tarps"`: plandeki na wale za południową bandą
(linia, `width`, `material`: `tarp_green` / `tarp_foil`), bez kolizji, odrysowane ze zdjęcia 5 cm; opony na nich to `tyre_groups` `tarp`
(`lift` – ile nad gruntem, `tilt` – pochylone razem ze skarpą).
`"far_trees"`: jak `trees`, ale poza zdjęciem terenu (`FAR_TREES`): ciemne drzewa u stóp górki, wielkość ze zdjęć z toru;
zastępują drzewa z `surroundings.json` w promieniu 2,5 m. Za krańcem okolicy (700 m) `trackgen._horizon` dokłada zmyślone pola
(`FAR_FIELDS`) i pasy lasu (`FAR_WOODS`) do ok. 2,8 km, żeby świat nie kończył się krawędzią.
Płyta z `extra_asphalt` może być dowolnym wielokątem bez samoprzecięć; z `"surface": "pit"` trafia do `1PIT` (aleja
serwisowa w AC, `IS_PITLANE`: padok z wjazdem od zachodu i wyjazdem na wschodzie), a z `"surface": "yard"` do `2PIT`:
duży plac (parking) wycięty z siatki terenu, z czystym asfaltem zamiast zdjęcia z jego cieniami i autami. Linia w `"paint"`
może mieć `"dash": [kreska, przerwa]` w metrach (miasteczko ruchu drogowego na parkingu, `town_*`). `"hoses"`:
pomarańczowe węże leżące na asfalcie przy torze dla dzieci (gładka krzywa przez punkty, bez kolizji). `"pits"`: `{"paint": <siatka z "paint">,
"exit": [x, y]}` – stanowiska `AC_PIT_*` na środkach namalowanych pól padoku, kolejno od najbliższego
wyjazdu, ustawione wzdłuż rzędów przodem do wyjazdu (bez `pits` stoją na polach startowych).
`"fences"`: ogrodzenia z siatki ze słupkami (kolizja w `1WALL`); `kind: "panel"` to przenośne panele 3,5 × 2 m w ramie z rur, na
ciemnych stopach (`yard_north`, `yard_south` między placem a parkingiem i północny bok padoku; miejsca stóp ze zdjęcia
lotniczego, wygląd ze zdjęcia z ziemi): cały tor – siatka 2 m (`perimeter`): na północy na
skarpie nad nawrotem (słupki widać na zdjęciu 5 cm), na zachodzie grzbietem skarpy między parkingiem a torem
(najwyższa linia terenu w poprzek niej, w poprzek rampy z parkingu), na południu tuż za bandami z opon, przy
pierwszym zakręcie prostopadle od drogi, od słupka bramy, narożnik za trybunami i padok, ogrodzony ze wszystkich
stron (od minitoru i od wschodu słupki widać na zdjęciu 5 cm, od zachodu i południa wzdłuż band), z przerwą na wjazd
(południowy zachód) i wyjazd (południowy wschód). `"tyre_groups"`: luźne opony, jeden słupek na punkt (`tyres` – kolor,
`height`) z kolizją (pojedyncza leżąca opona, poniżej 0,3 m, bez); `minitrack` to czarne opony minitoru dla gokartów na północ od padoku, odrysowane ręcznie po jednej na
zdjęciu 5 cm (bez cieni, czerwone węże to `hoses`). Pola startowe `AC_START_*` stoją na punktach z `grid`
(kolejno od linii mety); gdy `grid_slots` w `track.json` jest większe, kolejne pola przedłużają obie kolumny o zmierzony
rozstaw rzędów. Bandy rysowane są jako słupki opon (`TYRES_*`, co 0,6 m, opony po ok. 0,2 m), a zderzenia liczy
niewidoczna bryła `1WALL`. Każda opona to osobny pierścień o profilu leżącej opony samochodowej (`TYRE_SIDE`: bieżnik
wypukły między barkami, rowek tam, gdzie stykają się boki dwóch opon), 12 segmentów, gładko cieniowany; na górze bok
opony do stopki, otwór (`TYRE_BEAD`) i jego ciemne dno 8 cm niżej. Każda opona jest obrócona o inny kawałek tekstury,
żeby sąsiednie się nie powtarzały.

`"cameras"`: kamery TV do powtórek (`data/cameras.ini`), po kolei wzdłuż okrążenia: `at` – miejsce, `height` – wysokość
nad gruntem, `from_m` – od ilu metrów za linią startu (wzdłuż linii AI) kamera przejmuje karta; oddaje go następnej,
a pierwsza musi mieć 0. Kamera sama śledzi karta, zoom wynika z odległości (`build.py: CAMERA_FRAME_M`: wysokość kadru
przy karcie 6 m z bliska, 8 m z daleka). Miejsca wybrane na trawie tak, żeby opony, drzewa, budynki ani siatka nie
zasłaniały żadnego punktu linii AI. Bez `data/ai_line.csv` kamer nie ma.
Mapa toru do gry (`map.png` + `data/map.ini`, `build.py: write_map`) powstaje z osi toru: 0,5 m na piksel.

Plik `extension/ext_config.ini` w folderze toru (`build.py: EXT_CONFIG`) czyta tylko Custom Shaders Patch: GrassFX
sadzi trójwymiarową trawę na zdjęciu terenu (`ortho_near`, `ortho`), domyślną maską CSP tylko tam, gdzie zdjęcie jest
zielone, i nie pod asfaltem, tarkami, wylewkami, malowaniem i oponami; trawa krótka i przystrzyżona jak w configu CSP dla
magione. Klucze: [dokumentacja Grass FX](https://cup.acstuff.club/docs/csp/tracks/grass-fx).

Ponowne pobranie danych źródłowych (zwykle niepotrzebne, wynik jest w repo):
```
python3 build.py import-osm --force       # oś początkowa z OpenStreetMap
python3 build.py fetch-ortho              # ortofotomapy GUGiK -> build/cache/ (poza repo): ortho = cały teren
                                          # (12 px/m), ortho_near = okolica toru (~19 px/m, nalot 2026 ma 5 cm);
                                          # w EPSG:2180, kaflami po 2000 px (w EPSG:4326 serwer dawał tylko ~62 %
                                          # rozdzielczości północ-południe); obrót siatki 2180 względem lokalnej
                                          # północy (~1,6°) przechodzi do UV terenu (`uv` w ortho*.json)
python3 build.py fit --force              # oś + szerokość dopasowane do asfaltu na ortofotomapie
                                          # (krawędź nie wychodzi za odrysowane bandy ani na płyty extra_asphalt)
python3 build.py fetch-elevation          # wysokości NMT GUGiK
python3 build.py fit-kerbs                # szerokość każdej tarki zmierzona na ortofotomapie -> features.json
python3 build.py ai-line REPLAY.acreplay  # linia AI z najszybszego okrążenia powtórki -> data/ai_line.csv
                                          # (+ data/ai_pit_lane.csv); `mod` zapisuje ai/fast_lane.ai i ai/pit_lane.ai
python3 build.py fetch-surroundings       # otoczenie: NMT + NMPT GUGiK 2 m (WCS) i szerokie zdjęcie ortho_far
                                          # -> data/surroundings.json (grunt, drzewa, budynki; ok. 2 min)
python3 build.py fetch-buildings          # same budynki otoczenia: obrysy z OSM, wysokości i dachy z NMPT (krok
                                          # wykonywany też na końcu fetch-surroundings)
```
**Linia AI** (`data/ai_line.csv`): najszybsze pełne okrążenie z powtórki AC (`ai_line.py` czyta pozycje gokarta
z pliku `.acreplay`, okrążenie bez resetu do boksów), co 1 m od linii mety; `data/ai_pit_lane.csv` to linia alei
serwisowej: pas zjazdu, zachodnia aleja padoku, przejazd między boksami i wyjazd tak, jak przejechał go gokart w
powtórce. Bez nich AC nie zna pozycji na okrążeniu ani boksów (pierwsze „okrążenie” z boksu liczyło się jako
najlepsze). Obecna linia: okrążenie 48,465 s z 5.11.2026.

**Trawa przy krawędzi** (`textures.heal_verge`): z ostrego zdjęcia terenu znikają białe linie, asfalt i farba tarek w pasie
0,4 m od modelowanych nawierzchni (przejście do 0,8 m), wypełnione kolorem gruntu z dalej – inaczej obok namalowanej linii
widać było drugą, rozmytą. **Ogrodzenia** (`fence`, `fence_wire`) mają `ksPerPixel` z mieszaniem przezroczystości
(`persistence.BLENDED`, jak `transp_AB` na magione), bez cienia siatki; wzór to panele zgrzewane ze zdjęć toru.

**Budynki otoczenia** (`buildings` w `data/surroundings.json`): obrysy z OpenStreetMap, wysokość to mediana NMPT nad
gruntem, a kształt dachu (`roof`: `gable` dwuspadowy, `hip` czterospadowy, `lean` jednospadowy, z wysokością okapu i
kalenicy) jest dopasowany do NMPT 2 m; budynki o obrysie innym niż prostokąt mają dach płaski. `"src": "dsm"` – budynek
wykryty w samym NMPT, którego nie ma w OSM (np. hala za południowo-zachodnim łukiem). Dach ma kolor ze zdjęcia, ściany
jeden z sześciu tynków (dobrany z numeru budynku, nie z pomiaru) i całe osie okien oraz piętra
(`textures.house_facade`); hale (ponad 300 m², poniżej 9 m) mają ściany z blachy trapezowej (`FAR_HALLS`, `textures.hall_facade`, wygląd umowny), bramy po stronie dalszej od toru. Drzewa wypadające w obrysie budynku są usuwane: to spadziste dachy wzięte za korony.

**Otoczenie** (`data/surroundings.json`) wypełnia horyzont: tor leży na skraju Gostynia, na zachodzie i północy miasto, na
wschodzie i południu pola. Z różnicy NMPT − NMT (wysokość nad gruntem) komórka ponad 2,5 m jest dachem, gdy powierzchnia
wokół niej jest płaska (dopasowana płaszczyzna, błąd ≤ 0,6 m), a zdjęcie nie jest tam zielone, inaczej koroną drzewa.
Budynki (patrz wyżej) w obrębie terenu są tylko te z dala od toru i od budynków z `features.json`. Drzewa tylko poza terenem (w nim są w `features.json`); dalej niż 300 m od toru po dwie płaszczyzny.
Grunt otoczenia (`FAR_GROUND`, zdjęcie `ortho_far` ok. 2,8 px/m) styka się z terenem na jego krawędzi, a granica terenu
(`2WALL`) jest niewidoczna.
`fit` i `import-osm` nadpisują `data/centerline.csv` – najpierw zacommituj zmiany.

**Uwaga:** GUGiK wymienił zdjęcie w usłudze WMS. Klasyfikator kolorów w `fit.py` był dostrojony do ortofotomapy pobranej
17.10.2026; na wersji z 3.11.2026 zalicza ciemne pobocza do asfaltu i `fit` daje tor szerszy o ok. 0,9 m. Przed ponownym
`fit` lub `fit-kerbs` trzeba przestroić `classify()`. Obecne krawędzie w `centerline.csv` zgadzają się z białymi liniami na
nowym zdjęciu (mediana odchyłki 2–4 cm); w kilku miejscach przesunięto je ręcznie na linię (patrz historia gita).
`fit-kerbs` nadpisuje też szerokości tarek ustawione ręcznie.

## 7. Jak to działa

```
data/*.csv, *.json ──> trackgen.py ──> build/mesh.json ──> blender_build.py ──> tekstury, materials.json
   (dane)              (siatki, UV,           │            (Blender w tle;       (+ FBX i .blend do podglądu)
                        walidacja)            │                                         │
                                              └───────────> kn5.py <────────────────────┘ ──> KN5
```
- `trackgen.py` – spline przez oś, siatki asfaltu, tarek, pobocza, band i terenu, punkty AC, walidacja (czysty Python).
- `fit.py` – odczyt ortofotomapy i wykrywanie krawędzi asfaltu.
- `build.py` – wiersz poleceń: pobieranie danych, podglądy, pliki moda, uruchomienie Blendera.
- `blender_build.py` – uruchamiany w Blenderze: obiekty, tekstury, materiały (`materials.json`), punkty AC, eksport FBX,
  render `ui/preview.png`.
- `kn5.py` – zapis KN5 z `mesh.json`, `materials.json` i tekstur (czysty Python, bez ksEditora).
- `persistence.py` – definicje shaderów AC i plik `.fbx.ini` dla ksEditora (Load Persistence).
- `textures.py` – proceduralne, bezszwowe tekstury i mapy normalnych (asfalt, beton, tarki, opony, malowanie);
  numpy z Blendera, więc dalej bez `pip install`.
- `tree_bake.py` – uruchamiany w Blenderze przez `blender_build.py`: render modeli drzew (Poly Haven) do atlasu
  `tree.png`, z pamięcią podręczną w `build/cache/`.

Obiekty w AC (pierwsza cyfra + nazwa nawierzchni = fizyka): `1ROAD`, `2ROAD` (płyty), `1PIT` (padok, aleja serwisowa),
`1APRON`, `2APRON` i `3APRON` (wylewki: czerwono-niebieskie, szare, czerwone), `1KERB` (tarki w paski), `1GRASS`, `2GRASS`, `3GRASS` (teren), `1WALL`
(kolizja band, ogrodzeń i budynków, niewidoczna), `2WALL` (niewidoczna granica terenu). Bez fizyki: `TYRES_RED`,
`TYRES_YELLOW`, `TYRES_BLACK` (opony; przy ponad 60 000 wierzchołków dzielone na `_2`, `_3`…), `LINES_*` (malowanie),
`TREES`, `STANDS`, `FENCE*`, `BLDG_*`, `BOARD*`, `LAMPS`, otoczenie `FAR_GROUND`, `FAR_WALLS_0..5`, `FAR_ROOFS`,
`FAR_TREES*`. Punkty: `AC_START_0..9`, `AC_PIT_0..19`, `AC_TIME_0_L/R`, `AC_HOTLAP_START_0`.

## 8. Do zrobienia

- strojenie fizyki po kolejnych przejazdach (cel: 50–52 s);
- przestrojenie `fit.classify()` do zdjęcia z 2026 r. (patrz uwaga w rozdziale 6).

## Źródła danych i licencje

| Dane | Źródło |
|---|---|
| ortofotomapa, numeryczny model terenu | © GUGiK, [Geoportal.gov.pl](https://www.geoportal.gov.pl/) |
| oś początkowa toru, obrysy budynków otoczenia | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, licencja ODbL |
| długość, szerokość, liczba zakrętów, rekord | [kartodrom-gostyn.pl](https://kartodrom-gostyn.pl/tor/) |
| logo na banerach | © Kartodrom Gostyń, [kartodrom-gostyn.pl](https://kartodrom-gostyn.pl/) |
| kolory tarek i band | zdjęcia toru i nagrania z [kanału YouTube toru](https://www.youtube.com/@kartodromgostyn) |
| weryfikacja tarek, pola startowe | zdjęcie z drona (wrzesień 2025), plan toru PZM, wiedza lokalna autora |
