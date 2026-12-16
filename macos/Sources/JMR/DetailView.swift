import JMRCore
import SwiftUI

struct DetailView: View {
    @ObservedObject var session: WorkspaceSession

    var body: some View {
        if let group = session.selectedGroup {
            GroupDetailView(session: session, group: group)
        } else if let entry = session.selectedEntry {
            VStack(spacing: 0) {
                HeaderView(session: session, entry: entry)
                Divider()
                LogTextView(store: session.log(entry.key), key: entry.key, revision: session.logRevision)
            }
        } else {
            Text("Wybierz serwis z listy po lewej")
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

struct HeaderView: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry
    @State private var showSettings = false
    @State private var confirmKill = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: entry.statusSymbol)
                    .foregroundStyle(entry.statusColor)
                Text(entry.kind == .system ? "JMR" : entry.displayName)
                    .font(.title2.bold())
                    .textSelection(.enabled)
                if entry.kind != .system {
                    StateBadge(entry: entry)
                }
                if !entry.message.isEmpty, entry.message != "ok" {
                    Text(entry.message)
                        .foregroundStyle(entry.runState == .failed ? Color.red : Color.secondary)
                        .lineLimit(1)
                        .textSelection(.enabled)
                }
                Spacer()
                actions
            }
            info
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .killConfirmation(session: session, entry: entry, isPresented: $confirmKill)
    }

    @ViewBuilder
    private var actions: some View {
        HStack(spacing: 6) {
            if entry.kind == .service {
                Button { showSettings = true } label: { Label("Ustawienia", systemImage: "slider.horizontal.3") }
                    .help("Profile Springa, pamięć (-Xms/-Xmx), opcje JVM, testy")
                    .popover(isPresented: $showSettings, arrowEdge: .bottom) {
                        RunSettingsView(session: session, entry: entry) { showSettings = false }
                    }
                if entry.external != nil {
                    Button { confirmKill = true } label: { Text("💀 Ubij") }
                        .tint(.pink)
                        .help("Ubij proces tego serwisu uruchomiony poza JMR")
                }
                if entry.runState.isActive {
                    Button { session.stop(entry.key) } label: { Label("Stop", systemImage: "stop.fill") }
                        .tint(.red)
                    Button { session.restart(entry.key) } label: { Label("Restart", systemImage: "arrow.clockwise") }
                } else {
                    Button { session.start(entry.key, build: true) } label: { Label("Start", systemImage: "play.fill") }
                        .buttonStyle(.borderedProminent)
                        .help("Build (z dobudowaniem brakujących bibliotek) i start")
                    Button { session.start(entry.key, build: false) } label: { Label("Bez buildu", systemImage: "forward.fill") }
                        .help("Uruchom jar z target/, jeśli już jest")
                    Button { session.build(entry.key) } label: { Label("Build", systemImage: "hammer") }
                    Button { session.test(entry.key) } label: { Label("Testy", systemImage: "testtube.2") }
                        .help("Uruchom same testy (mvn test), bez startowania serwisu (⌘U)")
                }
            } else if entry.kind == .library {
                Button { session.build(entry.key) } label: { Label("mvn install", systemImage: "hammer") }
                    .disabled(entry.runState.isActive)
                    .help("Instaluje bibliotekę z bieżącego stanu katalogu do lokalnego repo Mavena")
            }
            Divider().frame(height: 18)
            Button { session.copyLog(entry.key) } label: { Label("Kopiuj log", systemImage: "doc.on.doc") }
                .help("Kopiuj cały log do schowka (⇧⌘C)")
            Button { session.clearLog(entry.key) } label: { Label("Wyczyść", systemImage: "trash") }
                .help("Wyczyść log (⌘K)")
        }
        .labelStyle(.titleAndIcon)
        .controlSize(.regular)
    }

    @ViewBuilder
    private var info: some View {
        Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 4) {
            if entry.kind == .service {
                GridRow {
                    label("Port")
                    portView
                }
            }
            if let ext = entry.external {
                GridRow {
                    label("Poza JMR")
                    VStack(alignment: .leading, spacing: 2) {
                        Text(ext.summary).foregroundStyle(.pink).fontWeight(.medium)
                        Text(ext.command)
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                            .truncationMode(.middle)
                            .textSelection(.enabled)
                            .help(ext.command)
                    }
                }
            }
            if entry.kind == .service, let eff = entry.effective {
                if entry.isVariant {
                    GridRow {
                        label("Konfiguracja")
                        VStack(alignment: .leading, spacing: 2) {
                            Text(eff.runConfig ?? entry.shortName).textSelection(.enabled)
                            let extra = (eff.runConfigJvmArgs ?? []) + (eff.env ?? []).map { "$\($0)" }
                            if !extra.isEmpty {
                                Text(extra.joined(separator: " "))
                                    .font(.system(.caption, design: .monospaced))
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                                    .textSelection(.enabled)
                            }
                        }
                    }
                }
                GridRow {
                    label("Uruchamianie")
                    RunSummary(effective: eff)
                }
            }
            if entry.kind == .service, entry.tests != nil || entry.runState == .testing {
                GridRow {
                    label("Testy")
                    TestResultView(entry: entry)
                }
            }
            if entry.kind != .system {
                GridRow {
                    label("Java")
                    HStack(spacing: 8) {
                        Text(entry.java.map { "\($0)" } ?? "?").fontWeight(.medium)
                        if let home = entry.javaHome { PathText(path: home) }
                        if let w = entry.javaWarning {
                            Text(w).font(.caption).foregroundStyle(entry.javaHome == nil ? Color.red : Color.orange)
                        }
                    }
                }
            }
            if let git = entry.git {
                GridRow {
                    label("Git")
                    GitRow(session: session, entry: entry, git: git)
                }
            }
            if let coord = entry.coord {
                GridRow {
                    label("Artefakt")
                    Text(coord).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                }
            }
            if let dir = entry.dir {
                GridRow {
                    label("Katalog")
                    HStack(spacing: 6) {
                        PathText(path: dir)
                        Button { revealInFinder(dir) } label: { Image(systemName: "arrow.up.forward.square") }
                            .buttonStyle(.borderless)
                            .help("Pokaż w Finderze")
                    }
                }
            }
            if let log = entry.logFile {
                GridRow {
                    label("Plik logu")
                    PathText(path: log)
                }
            }
            if entry.kind == .system, let hello = session.hello {
                GridRow {
                    label("Maven")
                    Text(hello.maven ?? "nie znaleziono").font(.caption).foregroundStyle(hello.maven == nil ? Color.red : Color.primary)
                }
                GridRow {
                    label("JDK")
                    Text(hello.javas.map { "\($0.major) (\($0.version))" }.joined(separator: ", ")).font(.caption)
                }
            }
        }
    }

    @ViewBuilder
    private var portView: some View {
        if entry.ports.isEmpty {
            if let p = entry.expectedPort {
                Text("\(p) (z konfiguracji)").font(.system(.body, design: .monospaced)).foregroundStyle(.secondary)
            } else {
                Text("—").foregroundStyle(.secondary)
            }
        } else {
            HStack(spacing: 10) {
                ForEach(entry.ports, id: \.self) { p in
                    Link("localhost:\(p)", destination: URL(string: "http://localhost:\(p)")!)
                        .font(.system(.body, design: .monospaced))
                }
            }
        }
    }

    private func label(_ s: String) -> some View {
        Text(s).foregroundStyle(.secondary).gridColumnAlignment(.trailing)
    }
}

struct StateBadge: View {
    let entry: Entry

    var body: some View {
        let text = entry.kind == .library
            ? (entry.runState == .building ? "instaluje" : entry.libraryInstalled ? "zainstalowana" : entry.runState == .failed ? "błąd" : "biblioteka")
            : entry.runsElsewhere ? "działa poza JMR" : entry.runState.label
        Text(text)
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .background(Capsule().fill(entry.statusColor.opacity(0.18)))
            .foregroundStyle(entry.statusColor)
    }
}

struct TestResultView: View {
    let entry: Entry

    var body: some View {
        HStack(spacing: 8) {
            if entry.runState == .testing {
                ProgressView().controlSize(.small)
                Text("trwają…").foregroundStyle(.secondary)
            } else if let t = entry.tests {
                Image(systemName: t.succeeded ? "checkmark.circle.fill" : "xmark.octagon.fill")
                    .foregroundStyle(t.succeeded ? Color.green : Color.red)
                Text(t.text).fontWeight(.medium)
            }
        }
    }
}

struct RunSummary: View {
    let effective: EffectiveSettings

    var body: some View {
        HStack(spacing: 6) {
            if let p = effective.profiles {
                Tag(text: "profile: \(p)")
            } else {
                Text("profil domyślny").font(.caption).foregroundStyle(.secondary)
            }
            Tag(text: effective.skipTests ? "bez testów" : "z testami")
            if effective.localOnly == false {
                Tag(text: "dostępny w sieci")
            }
            if !effective.jvmArgs.isEmpty {
                Text(effective.jvmArgs.joined(separator: " "))
                    .font(.system(.caption, design: .monospaced))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .textSelection(.enabled)
            }
        }
    }
}

struct GitRow: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry
    let git: GitInfo

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "arrow.triangle.branch").foregroundStyle(.secondary)
            Text(git.summary ?? "…")
                .font(.system(.body, design: .monospaced))
                .textSelection(.enabled)
                .help(git.upstream.map { "śledzi \($0)" } ?? "brak gałęzi zdalnej")
            if git.repo != entry.name {
                Text("repo \(git.repo)").font(.caption).foregroundStyle(.secondary)
            }
            if let s = git.stateLabel {
                ProgressView().controlSize(.mini)
                Text(s).font(.caption).foregroundStyle(.secondary)
            } else if !git.message.isEmpty {
                Text(git.message).font(.caption)
                    .foregroundStyle(git.failed ? Color.red : Color.secondary)
                    .lineLimit(1)
                    .textSelection(.enabled)
            }
            Button("Fetch") { session.gitFetch([entry.key]) }
                .controlSize(.small)
                .disabled(git.isBusy)
            Button("Pull") { session.gitPull([entry.key]) }
                .controlSize(.small)
                .disabled(git.isBusy)
                .help("git pull --ff-only")
        }
    }
}
