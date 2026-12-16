# JMR · Java Microservices Runner

Runner mikroserwisów Spring Boot: w terminalu (TUI) albo jako natywna aplikacja na macOS. Wskazujesz katalog, w którym leżą projekty, a JMR:

- sam znajduje JDK i Mavena (JAVA_HOME, PATH, SDKMAN, `~/.jdks` z IntelliJ, `/Library/Java/JavaVirtualMachines`, Homebrew, `/usr/lib/jvm`, Maven wbudowany w IntelliJ, `mvnw` w projekcie…),
- czyta z `pom.xml` każdego projektu, której Javy użyć (`maven.compiler.release`, `java.version`, konfiguracja `maven-compiler-plugin`, także z lokalnego parenta) i dobiera do niego właściwe JDK,
- odróżnia serwisy (moduły z `@SpringBootApplication` albo `spring-boot-maven-plugin`) od bibliotek,
- buduje i uruchamia serwis (`mvn package` + `java -jar`), pokazuje port, na którym wstał,
- **pomija build, gdy nic się nie zmieniło** od ostatniego udanego buildu (suma kontrolna kodu, wersji lokalnych bibliotek z `~/.m2` i ustawień buildu), więc ponowny start trwa tyle, co samo `java -jar`,
- jednym przyciskiem uruchamia **same testy** serwisu (`mvn test`, bez startowania aplikacji) i pokazuje wynik: ile zaliczonych, nieudanych i pominiętych,
- **gdy brakuje jara biblioteki** (np. `commons` w wersji, której nie ma w `~/.m2`), znajduje ten projekt w katalogu, szuka w gicie wersji z `pom.xml` (tag → aktualny stan → gałęzie → historia commitów), robi z niej tymczasowy `git worktree`, wykonuje `mvn install` i ponawia build serwisu. Twój katalog roboczy biblioteki nie jest ruszany,
- **widzi serwisy uruchomione poza JMR** (z IntelliJ, z terminala, przez agenta) i pozwala je ubić ikoną czaszki 💀,
- robi **`git fetch` i `git pull` we wszystkich repozytoriach z katalogu** naraz (równolegle albo po kolei) i pokazuje przy każdym serwisie gałąź oraz ile commitów czeka do pobrania,
- **grupuje serwisy** w nazwane paczki (np. „e2e zamówień”: `gateway`, `orders`, `billing`) i uruchamia całą grupę jednym przyciskiem. Serwis może być w wielu grupach,
- **pokazuje każdą konfigurację uruchomieniową IntelliJ z `.run/` osobno**: serwis z kilkoma konfiguracjami rozwija się w bocznym menu w listę, a każdą z nich uruchamiasz, ustawiasz i dodajesz do grup niezależnie.

![widok](docs/screenshot.png)

## Uruchomienie

Wymagany Python 3.10+.

```bash
git clone https://github.com/meksula/java-microservices-runner.git ~/tools/jmr
~/tools/jmr/jmr.sh ~/work/moje-mikroserwisy
```

Przy pierwszym starcie `jmr.sh` tworzy `.venv` i instaluje zależności. Wygodnie jest dodać alias albo link:

```bash
ln -s ~/tools/jmr/jmr.sh /usr/local/bin/jmr
jmr ~/work/moje-mikroserwisy
```

Alternatywnie: `pipx install git+https://github.com/meksula/java-microservices-runner`.

## Aplikacja na macOS (natywne GUI)

W katalogu [`macos/`](macos) jest natywna aplikacja w SwiftUI z tym samym układem co TUI: po lewej serwisy z portami i biblioteki, po prawej logi. Pod spodem używa tego samego silnika (`jmr.sh serve`), więc wykrywanie Javy i Mavena oraz dobudowywanie bibliotek z gita działa identycznie.

### Czego potrzeba

- macOS 13 (Ventura) lub nowszy,
- Xcode albo same Command Line Tools (`xcode-select --install`), żeby skompilować aplikację,
- Python 3.10+ dla silnika (`brew install python`; systemowy `/usr/bin/python3` to 3.9 i jest za stary),
- JDK i Maven jak dotąd (aplikacja sama je wykrywa i pokazuje).

### Zbudowanie i uruchomienie

```bash
git clone https://github.com/meksula/java-microservices-runner.git ~/tools/jmr
cd ~/tools/jmr/macos
./build-app.sh --install      # buduje JMR.app i kopiuje do ~/Applications
open ~/Applications/JMR.app
```

Ikona aplikacji leży w `macos/Resources/AppIcon.png` (1024×1024); `build-app.sh` sam robi z niej `AppIcon.icns`. Jeśli Dock dalej pokazuje starą ikonę, usuń stary `JMR.app`, zainstaluj ponownie i zrestartuj Docka (`killall Dock`).

Bez `--install` aplikacja ląduje w `macos/dist/JMR.app`. Skrypt zapisuje w aplikacji ścieżkę do `jmr.sh` z tego repozytorium, więc nie przenoś potem katalogu repo (albo przebuduj aplikację, albo wskaż `jmr.sh` w Ustawieniach, `⌘,`). Po `git pull` wystarczy ponownie uruchomić `./build-app.sh --install`.

Do pracy nad samą aplikacją: `cd macos && swift run` albo `open macos/Package.swift` (otwiera projekt w Xcode, potem `⌘R`).

Pierwsze otwarcie katalogu trwa dłużej, bo `jmr.sh` tworzy `.venv` i instaluje zależności Pythona.

### Jak się z niej korzysta

- **Okno startowe:** przycisk „Wybierz katalog z projektami…” (`⌘O`), lista ostatnich katalogów albo przeciągnięcie folderu na okno. Po prawej panel **Środowisko**: wszystkie wykryte JDK (wersja, ścieżka, skąd wykryte), Maven, lokalne repozytorium Mavena i wersja silnika.
- **Okno katalogu:** po lewej serwisy (status, port, przycisk ▶/■) i biblioteki, po prawej log wybranej pozycji. Serwis z kilkoma konfiguracjami z `.run/` ma strzałkę: kliknięcie rozwija listę jego konfiguracji, a każda ma własny wiersz z przyciskiem ▶/■, logiem, ustawieniami i grupami (patrz „Kilka konfiguracji jednego serwisu”). Nad logiem: stan, port (klikalny `localhost:PORT`), Java z `pom.xml` i JDK, którego JMR użyje, katalog i plik logu.
- **Przycisk „Środowisko”** na pasku narzędzi pokazuje JDK, Mavena i tabelę „projekt → wersja Javy z pom.xml → wybrane JDK”, z ostrzeżeniem, gdy brakuje właściwego JDK.
- **Logi** to zwykłe pole tekstowe: zaznaczasz myszką i `⌘C`, `⌘A` zaznacza wszystko, `⌘F` szuka. „Kopiuj log” (`⇧⌘C`) kopiuje cały log. Bez zawijania wierszy.
- **Ustawienia serwisu** (przycisk „Ustawienia” nad logiem): profile Springa (z podpowiedzią profili wykrytych z `application-*.yml/properties`), pamięć `-Xms`/`-Xmx` (np. 512M / 2048M), dodatkowe opcje JVM, argumenty programu przełącznik „Pomijaj testy przy buildzie” (`-DskipTests`) i „Tylko localhost” (`-Dserver.address=127.0.0.1`, domyślnie włączony). Na dole jest podgląd komend `mvn` i `java`. Ustawienia zapisują się w `KATALOG/.jmr/settings.json`, działają od następnego startu (dla działającego serwisu jest „Zapisz i zrestartuj”) i nadpisują to, co jest w `jmr.toml` oraz w konfiguracjach IntelliJ z katalogu `.run` (patrz niżej). Wersja terminalowa też z nich korzysta.
- **Testy** (przycisk „Testy” nad logiem, `⌘U`): uruchamia `mvn test` dla wybranego serwisu, z tym samym dobudowaniem brakujących bibliotek co przy buildzie. Serwis jest wtedy w stanie „testuje”, log Mavena leci po prawej, a po zakończeniu nad logiem pojawia się wiersz „Testy” z podsumowaniem (np. „41/42 zaliczonych, 1 nieudanych”). Testy uruchamiają się zawsze, nawet gdy w ustawieniach jest „Pomijaj testy przy buildzie” albo `-DskipTests` w `jmr.toml`. Działający serwis trzeba najpierw zatrzymać.
- **Git:** przy serwisie i bibliotece `↓N` oznacza N nowych commitów w gałęzi zdalnej. Nad logiem jest gałąź, stan (`↑` do wypchnięcia, `✎` zmienione pliki) i przyciski Fetch / Pull dla tego repozytorium. Przycisk „Git” na pasku narzędzi robi pull we wszystkich repozytoriach, a jego strzałka otwiera menu z fetch, odświeżeniem stanu i przełącznikiem „Równolegle” (wyłączony = po kolei).
- **Serwis uruchomiony poza JMR** (np. z IntelliJ) ma różową kropkę, podpis „poza JMR · IntelliJ IDEA · PID 4321”, port, na którym słucha, i przycisk 💀. Czaszka (w wierszu albo „💀 Ubij” nad logiem) po potwierdzeniu ubija ten proces. Szczegóły w sekcji „Serwisy uruchomione poza JMR”.
- **Grupy** (sekcja „Grupy” nad serwisami, przycisk `+` albo `⇧⌘G`): nazwa i lista serwisów do zaznaczenia. Przycisk ▶/■ w wierszu grupy uruchamia albo zatrzymuje całą grupę, menu „Grupy” na pasku narzędzi robi to samo dla dowolnej grupy. Po wybraniu grupy po prawej widać jej serwisy (podwójne kliknięcie otwiera log serwisu) i przyciski „Uruchom grupę”, „Tylko ta grupa” (zatrzymuje serwisy spoza grupy) i „Edytuj”. Prawy klik na serwisie → „Grupy” dodaje go do grupy albo z niej usuwa. Szczegóły w sekcji „Grupy serwisów”.
- Prawy klik na serwisie: start, start bez buildu, stop, restart, przebuduj i uruchom ponownie, build, uruchom testy, grupy, ubij proces spoza JMR, otwórz/kopiuj `http://localhost:PORT`, pokaż w Finderze.

| Skrót | Akcja |
|---|---|
| `⌘O` | otwórz katalog z projektami |
| `⌘R` / `⌥⌘R` | start wybranego serwisu (z buildem / bez buildu) |
| `⌘.` | stop wybranego serwisu |
| `⇧⌘R` | restart (build tylko, gdy coś się zmieniło) |
| `⌥⇧⌘R` | przebuduj i uruchom ponownie (build zawsze, bez sprawdzania zmian) |
| `⌘B` | build serwisu (zawsze) albo `mvn install` biblioteki |
| `⌘U` | uruchom same testy wybranego serwisu |
| `⌃⌘R` / `⇧⌘.` | start / stop wszystkich |
| `⌥⌘1` … `⌥⌘9` | uruchom / zatrzymaj grupę nr 1…9 (menu „Grupy”) |
| `⇧⌘G` | nowa grupa |
| `⇧⌘C` | kopiuj cały log |
| `⌘K` | wyczyść log |
| `⇧⌘F` / `⇧⌘P` | git fetch / pull we wszystkich repozytoriach |

Zamknięcie aplikacji (`⌘Q`) najpierw zatrzymuje wszystkie uruchomione serwisy. Gdyby aplikacja padła, silnik też zatrzyma serwisy, bo traci połączenie z aplikacją.

### Gdy coś nie działa

- **„Nie znalazłem silnika JMR”**: w Ustawieniach (`⌘,`) wskaż plik `jmr.sh` z repozytorium.
- **Brak JDK albo Mavena w panelu Środowisko**: aplikacja uruchomiona z Docka nie widzi zmiennych z terminala, więc przy starcie pyta Twoją powłokę logowania o `PATH`, `JAVA_HOME` i `MAVEN_HOME` i dodaje ścieżki Homebrew. Jeśli JDK leży w nietypowym miejscu, dopisz je w `jmr.toml` w sekcji `[java]` (np. `21 = "/ścieżka/do/jdk"`, przykład w `jmr.example.toml`).
- **Silnik nie startuje**: szczegóły są w pozycji „Log i diagnostyka” na dole listy. To samo można sprawdzić w terminalu: `~/tools/jmr/jmr.sh env` i `~/tools/jmr/jmr.sh doctor KATALOG`.
- Gotową, niepodpisaną aplikację buduje też CI (GitHub Actions, artefakt `JMR-macos`); po pobraniu trzeba zdjąć kwarantannę: `xattr -dr com.apple.quarantine JMR.app`. Taka wersja nie zna ścieżki do repo, więc za pierwszym razem wskaż `jmr.sh` w Ustawieniach.

## Komendy

| Komenda | Co robi |
|---|---|
| `jmr [KATALOG]` | interfejs terminalowy |
| `jmr [KATALOG] --group NAZWA [--only]` | interfejs terminalowy, od razu uruchamia grupę; `--only` zatrzymuje resztę |
| `jmr groups [KATALOG]` | lista grup serwisów i ich członków |
| `jmr doctor [KATALOG]` | pokazuje wykryte JDK, Mavena, serwisy (z wersją Javy i portem) i biblioteki |
| `jmr build SERWIS [KATALOG]` | build serwisu bez TUI, razem z dobudowaniem brakujących bibliotek; sam build robi się zawsze; `--run` od razu go uruchamia i pomija build, gdy nic się nie zmieniło (`--force` wymusza). Dla serwisu z kilkoma konfiguracjami `--run` potrzebuje nazwy konfiguracji, np. `jmr build "orders@Orders local" --run` |
| `jmr build BIBLIOTEKA [KATALOG]` | `mvn install` biblioteki z jej aktualnego stanu |
| `jmr test SERWIS [KATALOG]` | same testy serwisu (`mvn test`) bez TUI; kod wyjścia 1, gdy testy nie przeszły |
| `jmr env [KATALOG] [--json]` | tylko wykryte JDK, Maven i lokalne repo, bez skanowania projektów |
| `jmr fetch [KATALOG] [-j N \| --seq]` | `git fetch --all --prune` we wszystkich repozytoriach z katalogu, domyślnie 4 naraz |
| `jmr pull [KATALOG] [-j N \| --seq]` | `git pull --ff-only` we wszystkich repozytoriach (patrz „Git: fetch i pull” niżej) |
| `jmr status [KATALOG]` | gałąź każdego repozytorium, `↓` commity do pobrania, `↑` do wypchnięcia, `✎` zmienione pliki |
| `jmr serve [KATALOG]` | tryb bez interfejsu dla aplikacji macOS: komendy i zdarzenia JSON na stdin/stdout |

## Klawisze w TUI

| Klawisz | Akcja |
|---|---|
| ↑ ↓ | wybór serwisu / biblioteki (logi po prawej przełączają się automatycznie) |
| Enter / → / ← | na serwisie z kilkoma konfiguracjami z `.run/` (▸): rozwiń / zwiń listę konfiguracji |
| `s` / Enter | start (z buildem, pomijanym gdy kod się nie zmienił); Enter na działającym serwisie go zatrzymuje. Na grupie: start / stop całej grupy |
| `S` | start bez buildu, jeśli w `target/` jest już jar |
| `x` / `X` | stop wybranego (albo całej grupy) / wszystkich |
| `r` | restart z buildem, pomijanym gdy kod się nie zmienił (na grupie: restart wszystkich jej serwisów) |
| `R` | przebuduj i uruchom ponownie: build zawsze, bez sprawdzania zmian |
| `b` | sam build serwisu (zawsze) albo `mvn install` biblioteki |
| `t` | same testy serwisu (`mvn test`); wynik w logu i w kolumnie stanu |
| `k` `k` | ubij proces serwisu uruchomiony poza JMR (☠); drugie `k` w ciągu 4 s potwierdza |
| `a` | start wszystkich serwisów (z serwisu z kilkoma konfiguracjami tylko pierwszej, bo zwykle mają ten sam port) |
| `g` | na serwisie: do których grup należy (i dodanie do nowej); na grupie: edycja nazwy i serwisów |
| `n` | nowa grupa (z wybranym serwisem zaznaczonym na start) |
| `o` | na grupie: uruchom tylko tę grupę, serwisy spoza niej zatrzymaj |
| `d` `d` | usuń wybraną grupę (serwisy zostają) |
| `f` / `p` | git fetch / pull we wszystkich repozytoriach (gałąź i stan widać w szczegółach pod listą) |
| `c` | kopiuj cały log wybranej pozycji do schowka |
| `l` | wyczyść log |
| `q` | wyjście (najpierw zatrzymuje serwisy) |

**Kopiowanie logów:** zaznacz tekst myszką w panelu logów i naciśnij `Ctrl+C`. Jeśli wolisz zaznaczanie terminala, przytrzymaj `Shift` (w iTerm2/Terminal.app `Option`) podczas zaznaczania. Każdy log jest też zapisywany do `KATALOG/.jmr/logs/<serwis>.log`.

## Konfiguracja (opcjonalna)

Plik `jmr.toml` w katalogu z serwisami: profile Springa, argumenty JVM, zmienne środowiskowe, wymuszone JDK, argumenty Mavena. Przykład z opisem: [`jmr.example.toml`](jmr.example.toml).

### Pomijanie niepotrzebnych buildów

Start i restart serwisu sprawdzają najpierw, czy od ostatniego udanego buildu coś się zmieniło. Jeśli nie, JMR od razu uruchamia jar z `target/`, a w logu pisze `⏭ Bez zmian od buildu z 14:02 16.12, pomijam build`. Jeśli tak, wypisuje co się zmieniło (np. `Zmiany: biblioteki w ~/.m2 → build`) i buduje jak zwykle.

Pod uwagę brane są:

- **kod i konfiguracja projektu**: suma SHA-256 zawartości wszystkich plików projektu Mavena, w którym leży serwis (wszystkie moduły, `pom.xml`, `src/`, `.mvn/`). Pomijane są `target/`, `.git/`, `.idea/`, `.jmr/`, `node_modules/`, `*.iml` i logi. Liczy się treść, nie data modyfikacji: przełączenie gałęzi tam i z powrotem albo `touch` nie wymusza buildu. Pliki, których rozmiar i data się nie zmieniły, nie są czytane ponownie, więc sprawdzenie trwa ułamek sekundy,
- **biblioteki z `~/.m2`**: rozmiar i data jarów i pomów wszystkich zależności z `pom.xml` (także parenta spoza projektu i zależności lokalnych bibliotek z katalogu, rekurencyjnie). Gdy przebudujesz `commons` (`mvn install` w JMR albo gdziekolwiek indziej), serwisy, które go używają, zbudują się przy następnym starcie,
- **ustawienia buildu**: komenda Mavena, argumenty (w tym pomijanie testów z ustawień serwisu i `build_args` z `jmr.toml`), wybrane JDK i `~/.m2/settings.xml`,
- **jar w `target/`**: jeśli zniknął (`mvn clean`) albo ktoś go podmienił (np. build z IntelliJ), JMR buduje od nowa.

Stan zapisuje się w `KATALOG/.jmr/build-cache.json`; usunięcie tego pliku wymusza build wszystkiego przy następnym starcie. Nieudany build nic nie zapisuje. Sam build (`b`, `⌘B`, `jmr build`) robi się zawsze, a przebudowę z uruchomieniem bez sprawdzania zmian dają `R` w TUI i `⌥⇧⌘R` w aplikacji. Całość wyłącza `skip_unchanged = false` w sekcji `[maven]` w `jmr.toml`.

Zmiana w jednym module wielomodułowego projektu przebudowuje wszystkie serwisy z tego projektu (ostrożnie, bo moduły mogą od siebie zależeć). Wersje bibliotek pobieranych z sieci (np. SNAPSHOT z Nexusa) są brane z `~/.m2` w chwili startu, więc JMR nie zauważy nowego SNAPSHOT-a, którego Maven jeszcze nie ściągnął; wtedy użyj `R`.

### Profile z konfiguracji uruchomieniowych IntelliJ (`.run`)

Jeśli projekt ma zapisane konfiguracje uruchomieniowe IntelliJ (`.run/*.run.xml` albo `.idea/runConfigurations/*.xml`), JMR czyta z nich aktywne profile Springa i ustawia je domyślnie, bez klikania. Obsługiwane są konfiguracje typu Spring Boot i Application, a profile brane są z pola „Active profiles”, z `-Dspring.profiles.active=…` w opcjach VM, z `--spring.profiles.active=…` w argumentach programu albo ze zmiennej `SPRING_PROFILES_ACTIVE`.

- JMR szuka w katalogu modułu, w katalogu projektu i w katalogu, który otwierasz w JMR.
- Konfiguracja pasuje do serwisu, gdy jej moduł IntelliJ to `artifactId` (albo nazwa katalogu) serwisu lub gdy jej klasa główna leży w tym module. W projekcie z jednym serwisem wystarczy, że konfiguracja Spring Boot leży w tym projekcie.
- Pierwszeństwo: ustawienia z aplikacji (`.jmr/settings.json`) > `jmr.toml` > `.run`. Puste pole profili w ustawieniach serwisu oznacza „użyj profili z `.run`”, a podpowiedź pod nim pokazuje, z którego pliku pochodzą.
- `jmr doctor` wypisuje przy serwisie, z której konfiguracji wziął profile, a log serwisu przy starcie mówi to samo.
- Tak jest, gdy serwis ma **jedną** pasującą konfigurację. Gdy ma kilka, każda staje się osobną pozycją (niżej).

Przykład `orders/.run/OrdersApplication.run.xml`:

```xml
<component name="ProjectRunConfigurationManager">
  <configuration name="OrdersApplication" type="SpringBootApplicationConfigurationType" factoryName="Spring Boot">
    <option name="ACTIVE_PROFILES" value="local,dev" />
    <module name="orders" />
    <option name="SPRING_BOOT_MAIN_CLASS" value="pl.acme.orders.OrdersApplication" />
  </configuration>
</component>
```

### Kilka konfiguracji jednego serwisu

Gdy do serwisu pasują co najmniej dwie konfiguracje z `.run/` (albo `.idea/runConfigurations/`), JMR pokazuje je osobno, jako rozwijaną listę pod serwisem (w aplikacji strzałka w bocznym menu, w TUI `▸ orders 0/2 konf.` i Enter). Każda konfiguracja to osobna pozycja o nazwie `serwis@Nazwa konfiguracji`, np. `orders@Orders local`:

- **uruchamia się z tym, co zapisano w konfiguracji**: profile, opcje VM (np. `-Xmx768m`, `-Dconfig.dir=$PROJECT_DIR$/conf`), argumenty programu, zmienne środowiskowe, nadpisane właściwości Spring Boot („Override configuration properties”, jako `-Dnazwa=wartość`) i katalog roboczy. Makra `$PROJECT_DIR$`, `$MODULE_DIR$`, `$MODULE_WORKING_DIR$` i `$USER_HOME$` są rozwijane. Port bierze z `--server.port`/`-Dserver.port`/`SERVER_PORT`, a gdy go tam nie ma, z `application-<profil>.yml`,
- **ma własne ustawienia** (`.jmr/settings.json`, klucz to nazwa konfiguracji), własny log (`.jmr/logs/orders_Orders_local.log`) i **własne członkostwo w grupach**: do grupy „e2e” możesz dodać `orders@Orders local`, a do „docker” `orders@Orders docker`,
- **build jest wspólny**: konfiguracje jednego modułu budują ten sam `target/`, więc JMR buduje je po kolei (druga czeka i pisze w logu `Czekam, aż skończy się build innej konfiguracji tego modułu…`), a pamięć buildów jest wspólna, więc druga zwykle w ogóle nie buduje. Każda konfiguracja uruchamia własną kopię jara z `.jmr/run/`, żeby przebudowa dla jednej nie podmieniała pliku pod działającą drugą,
- sekcja `[services.orders]` w `jmr.toml` dotyczy wszystkich konfiguracji serwisu poza profilami i portem (te są z konfiguracji); sekcja `[services."orders@Orders local"]` dotyczy jednej,
- „Uruchom wszystkie” startuje z takiego serwisu tylko jedną konfigurację (pierwszą, chyba że któraś już działa), a proces spoza JMR przypisywany jest do konfiguracji po profilach w jego linii poleceń.

Konfiguracje są posortowane po nazwie, jak w IntelliJ. Dodanie albo usunięcie pliku w `.run/` widać po ponownym otwarciu katalogu. Grupa zapisana wcześniej z samą nazwą serwisu (np. `orders`) pokaże go jako brakującego, bo teraz trzeba wybrać konfigurację. Całość wyłącza `run_configs = false` w sekcji `[jmr]` w `jmr.toml` (wtedy serwis znów jest jeden, z profilami z pierwszej konfiguracji, która je ma).

## Git: fetch i pull

JMR wykrywa repozytorium gita każdego projektu (kilka projektów w jednym repo to jedno repozytorium) i umie je wszystkie zaktualizować jednym ruchem: `jmr pull`, klawisz `p` w TUI albo przycisk „Git” w aplikacji macOS.

- **fetch** to `git fetch --all --prune`: niczego nie zmienia w katalogu roboczym, tylko pokazuje, ile commitów czeka (`↓N`).
- **pull** to `git pull --ff-only`, czyli tylko przewinięcie do przodu. JMR nigdy nie robi merge commita ani rebase'a i nie rusza lokalnych zmian. Pomija repozytoria z odłączonym HEAD i gałęzie bez gałęzi zdalnej. Gdy gałąź rozjechała się z originem albo lokalne zmiany kolidują z przychodzącymi, zgłasza to przy repozytorium i zostawia je do ręcznego rozwiązania.
- Domyślnie 4 repozytoria naraz; `git_jobs` w `jmr.toml` zmienia limit (`1` = po kolei), w CLI `-j N` albo `--seq`, w aplikacji przełącznik „Równolegle”.
- Wyjście gita trafia do logu JMR i do logów serwisów z danego repozytorium. Działający serwis nie jest restartowany sam; po pullu JMR podpowiada, które warto zrestartować.
- Commit i push zostają poza JMR, żeby narzędzie było proste.

## Grupy serwisów

Grupa to nazwana lista serwisów, którą uruchamiasz jednym ruchem, np. do testów konkretnego przepływu. Jeden serwis może należeć do wielu grup.

- Tworzenie i edycja: w aplikacji macOS sekcja „Grupy” (przycisk `+`) albo prawy klik na serwisie → „Grupy”; w TUI `n` (nowa) i `g` (edycja grupy albo przynależność wybranego serwisu).
- Start grupy uruchamia z buildem wszystkie jej serwisy, które jeszcze nie działają (te już działające zostają, jak są). Buildy brakujących bibliotek idą po kolei, więc wspólna biblioteka buduje się raz. Stop zatrzymuje tylko serwisy grupy.
- „Tylko ta grupa” (`o` w TUI, `--only` w CLI) najpierw zatrzymuje wszystkie serwisy spoza grupy, a potem startuje grupę. Przydaje się do przełączania między zestawami.
- Przy grupie widać, ile jej serwisów działa (np. `2/3`). Serwis, którego nie ma w otwartym katalogu (np. po zmianie nazwy), zostaje w grupie i jest oznaczony „brak”; start go pomija.
- Grupy zapisują się w `KATALOG/.jmr/settings.json`, obok ustawień serwisów, więc TUI i aplikacja widzą te same grupy:

```json
{
  "services": { "orders": { "profiles": "local" } },
  "groups": [
    { "name": "e2e zamówień", "services": ["gateway", "orders", "billing"] },
    { "name": "płatności", "services": ["gateway", "billing"] }
  ]
}
```

## Serwisy uruchomione poza JMR

Co 3 sekundy JMR przegląda procesy Javy w systemie (`ps`) i porty, na których słuchają (`lsof`, na Linuksie awaryjnie `ss`). Proces, którego JMR sam nie uruchomił, przypisuje do serwisu, gdy:

1. w jego linii poleceń jest katalog `target/` serwisu (`target/classes` w classpath z IntelliJ albo `mvn spring-boot:run`, `target/*.jar` przy `java -jar` z terminala),
2. albo uruchamia klasę z `@SpringBootApplication` tego serwisu (np. IntelliJ ze skróconą linią poleceń przez plik argumentów). Gdy kilka serwisów ma klasę o tej samej nazwie, rozstrzyga katalog roboczy procesu,
3. albo słucha na porcie serwisu z `application.yml/properties`.

Pomijane są procesy JMR (także buildy i testy Mavena) oraz testy Surefire/Failsafe. Źródło zgaduje z linii poleceń procesu i jego rodziców: „IntelliJ IDEA”, „Maven (spring-boot:run)”, „inny JMR”, „agent” albo „terminal / inny proces”.

Taki serwis ma w TUI znaczek ☠ i stan „działa poza JMR”, w aplikacji różową kropkę i przycisk 💀. W logu serwisu pojawia się PID, źródło i pełna komenda procesu. Ubicie wysyła `SIGTERM`, a gdy proces nie skończy się w 5 sekund, `SIGKILL`. JMR ubija tylko ten jeden proces (nie jego rodzica, np. IntelliJ) i przed ubiciem sprawdza, czy pod tym PID-em nadal działa ta sama komenda. Start serwisu, który już działa gdzie indziej, nie jest blokowany, ale JMR ostrzega w logu, że port może być zajęty.

Wykrywanie działa na macOS i Linuksie; na Windowsie jest wyłączone.

## Jak JMR szuka wersji biblioteki

Dla brakującego `pl.firma:commons:1.4.2`:

1. znajduje w katalogu projekt, którego `pom.xml` ma `groupId:artifactId` = `pl.firma:commons`,
2. robi `git fetch --all --tags` (można wyłączyć w `jmr.toml`),
3. szuka taga `1.4.2`, `v1.4.2`, `commons-1.4.2`, `release-1.4.2`…, sprawdzając wersję w `pom.xml` pod tagiem,
4. jeśli aktualny `pom.xml` ma tę wersję, buduje bieżący stan katalogu,
5. sprawdza czubki gałęzi (lokalnych i zdalnych),
6. przeszukuje historię `pom.xml` (`git log -S`) i bierze najnowszy commit z tą wersją,
7. buduje w tymczasowym `git worktree` z JDK dobranym do tamtej wersji `pom.xml`; jeśli biblioteka sama potrzebuje innej brakującej biblioteki, robi to samo rekurencyjnie.

Jeśli build serwisu pada na `package pl.firma.x does not exist`, a w zależnościach jest lokalna biblioteka z pasującym `groupId`, JMR raz przebudowuje ją i ponawia build.

## Bezpieczeństwo i prywatność

- **JMR niczego nie wysyła.** Silnik, TUI i aplikacja macOS nie mają telemetrii i nie otwierają portów; aplikacja rozmawia z silnikiem przez stdin/stdout. Ruch sieciowy robią tylko narzędzia, które JMR uruchamia: `pip` przy pierwszym starcie (pypi.org, wersje i hashe z `requirements.lock`), `git fetch` (Twoje remote'y; przed automatycznym fetchem JMR pisze w logu, z którymi się łączy), Maven (repozytoria z `pom.xml`/`settings.xml`) i same serwisy.
- **Serwisy słuchają tylko na 127.0.0.1.** JMR dodaje `-Dserver.address=127.0.0.1` (oraz `-Dmanagement.server.address=127.0.0.1`, gdy actuator ma osobny `management.server.port`), chyba że sam podasz adres (`server.address` w opcjach JVM, argumentach albo `SERVER_ADDRESS`). Wyłączysz to przełącznikiem „Tylko localhost” albo `local_only = false` w `jmr.toml`.
- **`.jmr/` jest prywatny:** katalog ma prawa `0700`, logi i ustawienia `0600`, a w środku jest `.gitignore` z `*`, więc nie trafi do commita, nawet gdy wybrany katalog jest repozytorium gita.
- **Logi maskują sekrety:** wartości wyglądające na hasła, tokeny i klucze (`-D…password=`, `--…token=`, `DB_PASSWORD=`, `https://user:hasło@…`, „Using generated security password”) są zapisywane jako `***`. Logi są rotowane po 10 MB (3 kopie).
- **Git nigdy nie pyta o hasło:** bez promptu w terminalu i bez askpass (`credential.interactive=never`), działa keychain i agent SSH; automatyczny fetch nie uruchamia `git maintenance`/`gc`.
- Otwarcie cudzego katalogu oznacza uruchomienie jego buildu (Maven, `mvnw`, ścieżki z `jmr.toml`), tak jak w IDE. Otwieraj katalogi, którym ufasz.

## Rozwój

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/pytest
# po zmianie zależności w requirements.in odśwież lockfile (hashe sha256, wszystkie wersje Pythona):
uv pip compile requirements.in --universal --generate-hashes --python-version 3.10 -o requirements.lock
cd macos && swift test      # część wspólna aplikacji macOS (działa też na Linuksie)
```
