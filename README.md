# JMR · Java Microservices Runner

Terminalowy runner mikroserwisów Spring Boot. Wskazujesz katalog, w którym leżą projekty, a JMR:

- sam znajduje JDK i Mavena (JAVA_HOME, PATH, SDKMAN, `~/.jdks` z IntelliJ, `/Library/Java/JavaVirtualMachines`, Homebrew, `/usr/lib/jvm`, Maven wbudowany w IntelliJ, `mvnw` w projekcie…),
- czyta z `pom.xml` każdego projektu, której Javy użyć (`maven.compiler.release`, `java.version`, konfiguracja `maven-compiler-plugin`, także z lokalnego parenta) i dobiera do niego właściwe JDK,
- odróżnia serwisy (moduły z `@SpringBootApplication` albo `spring-boot-maven-plugin`) od bibliotek,
- buduje i uruchamia serwis (`mvn package` + `java -jar`), pokazuje port, na którym wstał,
- **gdy brakuje jara biblioteki** (np. `commons` w wersji, której nie ma w `~/.m2`), znajduje ten projekt w katalogu, szuka w gicie wersji z `pom.xml` (tag → aktualny stan → gałęzie → historia commitów), robi z niej tymczasowy `git worktree`, wykonuje `mvn install` i ponawia build serwisu. Twój katalog roboczy biblioteki nie jest ruszany.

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

## Komendy

| Komenda | Co robi |
|---|---|
| `jmr [KATALOG]` | interfejs terminalowy |
| `jmr doctor [KATALOG]` | pokazuje wykryte JDK, Mavena, serwisy (z wersją Javy i portem) i biblioteki |
| `jmr build SERWIS [KATALOG]` | build serwisu bez TUI, razem z dobudowaniem brakujących bibliotek; `--run` od razu go uruchamia |
| `jmr build BIBLIOTEKA [KATALOG]` | `mvn install` biblioteki z jej aktualnego stanu |

## Klawisze w TUI

| Klawisz | Akcja |
|---|---|
| ↑ ↓ | wybór serwisu / biblioteki (logi po prawej przełączają się automatycznie) |
| `s` / Enter | start (z buildem); Enter na działającym serwisie go zatrzymuje |
| `S` | start bez buildu, jeśli w `target/` jest już jar |
| `x` / `X` | stop wybranego / wszystkich |
| `r` | restart z buildem |
| `b` | sam build serwisu albo `mvn install` biblioteki |
| `a` | start wszystkich serwisów |
| `c` | kopiuj cały log wybranej pozycji do schowka |
| `l` | wyczyść log |
| `q` | wyjście (najpierw zatrzymuje serwisy) |

**Kopiowanie logów:** zaznacz tekst myszką w panelu logów i naciśnij `Ctrl+C`. Jeśli wolisz zaznaczanie terminala, przytrzymaj `Shift` (w iTerm2/Terminal.app `Option`) podczas zaznaczania. Każdy log jest też zapisywany do `KATALOG/.jmr/logs/<serwis>.log`.

## Konfiguracja (opcjonalna)

Plik `jmr.toml` w katalogu z serwisami: profile Springa, argumenty JVM, zmienne środowiskowe, wymuszone JDK, argumenty Mavena. Przykład z opisem: [`jmr.example.toml`](jmr.example.toml).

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

## Rozwój

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```
