import JMRCore
import SwiftUI

struct WorkspaceView: View {
    @EnvironmentObject var model: AppModel
    @ObservedObject var session: WorkspaceSession
    @State private var showEnvironment = false
    @AppStorage("gitParallel") private var gitParallel = true

    var body: some View {
        NavigationSplitView {
            SidebarView(session: session)
                .navigationSplitViewColumnWidth(min: 260, ideal: 320, max: 480)
        } detail: {
            DetailView(session: session)
        }
        .navigationTitle(session.name)
        .navigationSubtitle(subtitle)
        .toolbar {
            ToolbarItemGroup(placement: .navigation) {
                Menu {
                    Button("Otwórz inny katalog…") { model.chooseFolder() }
                    if model.recentFolders.count > 1 {
                        Divider()
                        ForEach(model.recentFolders.filter { $0 != session.directory }, id: \.self) { path in
                            Button((path as NSString).abbreviatingWithTildeInPath) { model.open(folder: path) }
                        }
                    }
                    Divider()
                    Button("Pokaż w Finderze") { revealInFinder(session.directory) }
                    Button("Przeładuj (skanuj projekty ponownie)") { model.open(folder: session.directory) }
                    Button("Zamknij katalog") { model.closeWorkspace() }
                } label: {
                    Label("Katalog", systemImage: "folder")
                }
                .help(session.directory)
            }
            ToolbarItemGroup(placement: .primaryAction) {
                Button {
                    session.startAll()
                } label: {
                    Label("Uruchom wszystkie", systemImage: "play.fill")
                }
                .help("Uruchom wszystkie serwisy (z buildem)")
                .disabled(session.status != .ready)
                Button {
                    session.stopAll()
                } label: {
                    Label("Zatrzymaj wszystkie", systemImage: "stop.fill")
                }
                .help("Zatrzymaj wszystkie serwisy")
                .disabled(session.status != .ready)
                Menu {
                    Button("Fetch wszystkie repozytoria") { session.gitFetch() }
                    Button("Pull wszystkie repozytoria") { session.gitPull() }
                    Divider()
                    Toggle("Równolegle (kilka repozytoriów naraz)", isOn: $gitParallel)
                    Button("Odśwież stan gita") { session.gitRefresh() }
                } label: {
                    Label(session.gitBehind > 0 ? "Git ↓\(session.gitBehind)" : "Git",
                          systemImage: session.gitBusy ? "arrow.triangle.2.circlepath" : "arrow.down.circle")
                } primaryAction: {
                    session.gitPull()
                }
                .help("Kliknięcie: git pull --ff-only we wszystkich repozytoriach. Strzałka: fetch, tryb po kolei/równolegle")
                .disabled(session.status != .ready || !session.hasGit)
                Button {
                    showEnvironment.toggle()
                } label: {
                    Label("Środowisko", systemImage: "cup.and.saucer")
                }
                .help("Wykryte wersje Javy, Maven i JDK dobrane do projektów")
                .popover(isPresented: $showEnvironment, arrowEdge: .bottom) {
                    ScrollView {
                        EnvironmentView(session: session)
                            .environmentObject(model)
                            .padding(20)
                    }
                    .frame(width: 640, height: 620)
                }
            }
        }
        .overlay(alignment: .bottom) {
            if let n = session.notice {
                NoticeBanner(notice: n)
                    .padding(.bottom, 18)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                    .onTapGesture { session.notice = nil }
            }
        }
        .animation(.easeOut(duration: 0.2), value: session.notice)
    }

    private var subtitle: String {
        switch session.status {
        case .starting: return "uruchamiam silnik…"
        case .ready:
            let n = session.runningCount
            return n == 0 ? (session.directory as NSString).abbreviatingWithTildeInPath : "działa: \(n) z \(session.services.count)"
        case let .exited(code): return "silnik zatrzymany (kod \(code))"
        case .failed: return "błąd silnika"
        }
    }
}

struct NoticeBanner: View {
    let notice: Notice

    var body: some View {
        Label(notice.text, systemImage: icon)
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(.regularMaterial, in: Capsule())
            .overlay(Capsule().stroke(color.opacity(0.5)))
            .foregroundStyle(color == .primary ? Color.primary : color)
            .shadow(radius: 6, y: 2)
    }

    private var icon: String {
        switch notice.level {
        case .info: return "info.circle"
        case .warning: return "exclamationmark.triangle"
        case .error: return "xmark.octagon"
        }
    }

    private var color: Color {
        switch notice.level {
        case .info: return .primary
        case .warning: return .orange
        case .error: return .red
        }
    }
}

struct SidebarView: View {
    @ObservedObject var session: WorkspaceSession

    var body: some View {
        List(selection: $session.selection) {
            if case let .failed(msg) = session.status {
                Label(msg, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.red)
                    .font(.caption)
            }
            if session.status == .starting {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Skanuję projekty…").foregroundStyle(.secondary)
                }
            }
            if !session.services.isEmpty {
                Section("Serwisy (\(session.services.count))") {
                    ForEach(session.services) { e in
                        ServiceRow(session: session, entry: e).tag(e.key)
                    }
                }
            }
            if !session.libraries.isEmpty {
                Section("Biblioteki (\(session.libraries.count))") {
                    ForEach(session.libraries) { e in
                        LibraryRow(session: session, entry: e).tag(e.key)
                    }
                }
            }
            Section("JMR") {
                Label("Log i diagnostyka", systemImage: "gearshape")
                    .tag("jmr")
            }
        }
        .listStyle(.sidebar)
    }
}

struct ServiceRow: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry
    @State private var hover = false

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: entry.statusSymbol)
                .foregroundStyle(entry.statusColor)
                .frame(width: 16)
                .help(entry.runState.label)
            VStack(alignment: .leading, spacing: 1) {
                Text(entry.name)
                    .fontWeight(entry.runState == .running ? .semibold : .regular)
                    .lineLimit(1)
                if entry.runState == .failed, !entry.message.isEmpty {
                    Text(entry.message).font(.caption).foregroundStyle(.red).lineLimit(1)
                } else if entry.runState.isActive, entry.runState != .running {
                    Text(entry.runState.label).font(.caption).foregroundStyle(.secondary)
                } else if let p = entry.effective?.profiles {
                    Text(p).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer(minLength: 4)
            GitBadge(git: entry.git)
            if let port = entry.portLabel {
                Text(port)
                    .font(.system(.body, design: .monospaced))
                    .foregroundStyle(entry.port != nil ? Color.green : Color.secondary)
                    .help(entry.port != nil ? "Port, na którym serwis wstał" : "Port z konfiguracji (application.yml/properties)")
            }
            Button {
                session.toggle(entry)
            } label: {
                Image(systemName: entry.runState.isActive ? "stop.fill" : "play.fill")
                    .foregroundStyle(entry.runState.isActive ? Color.red : Color.accentColor)
            }
            .buttonStyle(.borderless)
            .opacity(hover || entry.runState.isActive ? 1 : 0.35)
            .help(entry.runState.isActive ? "Zatrzymaj" : "Uruchom (z buildem)")
        }
        .padding(.vertical, 2)
        .onHover { hover = $0 }
        .contextMenu { EntryMenu(session: session, entry: entry) }
    }
}

struct LibraryRow: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: entry.statusSymbol)
                .foregroundStyle(entry.statusColor)
                .frame(width: 16)
            Text(entry.name).foregroundStyle(.secondary).lineLimit(1)
            Spacer()
            GitBadge(git: entry.git)
            if entry.runState == .building {
                ProgressView().controlSize(.small)
            }
        }
        .contextMenu { EntryMenu(session: session, entry: entry) }
    }
}

struct EntryMenu: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry

    var body: some View {
        if entry.kind == .service {
            Button("Start") { session.start(entry.key, build: true) }
                .disabled(entry.runState.isActive)
            Button("Start bez buildu") { session.start(entry.key, build: false) }
                .disabled(entry.runState.isActive)
            Button("Stop") { session.stop(entry.key) }
                .disabled(!entry.runState.isActive)
            Button("Restart") { session.restart(entry.key) }
            Button("Build") { session.build(entry.key) }
                .disabled(entry.runState.isActive)
            Button("Uruchom testy") { session.test(entry.key) }
                .disabled(entry.runState.isActive)
            if let port = entry.port ?? entry.expectedPort {
                Divider()
                Button("Otwórz http://localhost:\(port)") { openURL("http://localhost:\(port)") }
                Button("Kopiuj adres http://localhost:\(port)") { copyToPasteboard("http://localhost:\(port)") }
            }
        } else if entry.kind == .library {
            Button("Zainstaluj (mvn install z bieżącego stanu)") { session.build(entry.key) }
                .disabled(entry.runState.isActive)
        }
        if let git = entry.git {
            Divider()
            Button("Git fetch (\(git.repo))") { session.gitFetch([entry.key]) }
                .disabled(git.isBusy)
            Button("Git pull (\(git.repo))") { session.gitPull([entry.key]) }
                .disabled(git.isBusy)
        }
        Divider()
        Button("Kopiuj cały log") { session.copyLog(entry.key) }
        Button("Wyczyść log") { session.clearLog(entry.key) }
        if entry.dir != nil {
            Button("Pokaż w Finderze") { revealInFinder(entry.dir) }
        }
        if let f = entry.logFile {
            Button("Pokaż plik logu") { revealInFinder(f) }
        }
    }
}

struct GitBadge: View {
    let git: GitInfo?

    var body: some View {
        if let git {
            if git.isBusy {
                ProgressView().controlSize(.mini).help(git.stateLabel ?? "")
            } else if git.failed {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .help("git: \(git.message)")
            } else if git.behind > 0 {
                Text("↓\(git.behind)")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(Color.accentColor)
                    .help("\(git.behind) nowych commitów w \(git.upstream ?? "upstream"), zrób pull")
            }
        }
    }
}
