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
                    ForEach(session.groups) { g in
                        Button("\(g.isActive ? "■" : "▶") \(g.name)  (\(g.progress))") { session.toggleGroup(g) }
                    }
                    if !session.groups.isEmpty { Divider() }
                    Button("Nowa grupa…") { session.newGroup() }
                } label: {
                    Label("Grupy", systemImage: "square.grid.2x2")
                }
                .help("Uruchom albo zatrzymaj grupę serwisów jednym kliknięciem")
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
        .sheet(item: $session.groupDraft) { draft in
            GroupEditorView(session: session, draft: draft)
        }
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
    @State private var expanded: Set<String> = []

    private func expandedBinding(_ base: String, _ variants: [Entry]) -> Binding<Bool> {
        Binding(
            get: { expanded.contains(base) || variants.contains { $0.key == session.selection } },
            set: { open in
                if open {
                    expanded.insert(base)
                } else {
                    expanded.remove(base)
                    if variants.contains(where: { $0.key == session.selection }) { session.selection = nil }
                }
            }
        )
    }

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
                GroupsSection(session: session)
                Section("Serwisy (\(session.services.count))") {
                    ForEach(session.serviceRows) { item in
                        switch item {
                        case let .single(e):
                            ServiceRow(session: session, entry: e).tag(e.key)
                        case let .family(base, variants):
                            DisclosureGroup(isExpanded: expandedBinding(base, variants)) {
                                ForEach(variants) { e in
                                    ServiceRow(session: session, entry: e, nested: true).tag(e.key)
                                }
                            } label: {
                                VariantFamilyRow(session: session, base: base, variants: variants)
                            }
                        }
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
    /// Under its service in the sidebar: show only the configuration's name.
    var nested = false
    @State private var hover = false
    @State private var confirmKill = false

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: entry.statusSymbol)
                .foregroundStyle(entry.statusColor)
                .frame(width: 16)
                .help(entry.runsElsewhere ? "działa poza JMR" : entry.runState.label)
            VStack(alignment: .leading, spacing: 1) {
                Text(nested ? entry.shortName : entry.displayName)
                    .fontWeight(entry.runState == .running ? .semibold : .regular)
                    .lineLimit(1)
                    .help(entry.isVariant ? "Konfiguracja IntelliJ \(entry.effective?.runConfig ?? entry.shortName)" : entry.name)
                if entry.runsElsewhere, let ext = entry.external {
                    Text("poza JMR · \(ext.source) · PID \(ext.pid)").font(.caption).foregroundStyle(.pink).lineLimit(1)
                } else if entry.runState == .failed, !entry.message.isEmpty {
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
                    .foregroundStyle(entry.port != nil ? Color.green : entry.runsElsewhere ? Color.pink : Color.secondary)
                    .help(entry.port != nil ? "Port, na którym serwis wstał"
                          : entry.runsElsewhere ? "Port procesu spoza JMR" : "Port z konfiguracji (application.yml/properties)")
            }
            if let ext = entry.external {
                SkullButton(entry: entry, external: ext, confirm: $confirmKill)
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
        .killConfirmation(session: session, entry: entry, isPresented: $confirmKill)
    }
}

/// Header of a service with several IntelliJ run configurations; click the arrow to list them.
struct VariantFamilyRow: View {
    @ObservedObject var session: WorkspaceSession
    let base: String
    let variants: [Entry]

    private var running: Int { variants.filter { $0.runState == .running }.count }
    private var active: [Entry] { variants.filter { $0.runState.isActive } }

    private var symbol: (String, Color) {
        if variants.contains(where: { $0.runState == .failed }) { return ("xmark.circle.fill", .red) }
        if running > 0 { return ("circle.fill", .green) }
        if !active.isEmpty { return ("circle.lefthalf.filled", .orange) }
        if variants.contains(where: { $0.runsElsewhere }) { return ("circle.fill", .pink) }
        return ("circle", .secondary)
    }

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: symbol.0)
                .foregroundStyle(symbol.1)
                .frame(width: 16)
            VStack(alignment: .leading, spacing: 1) {
                Text(base)
                    .fontWeight(running > 0 ? .semibold : .regular)
                    .lineLimit(1)
                Text(running > 0 ? "\(running) z \(variants.count) konfiguracji działa" : "\(variants.count) konfiguracje z .run/")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            GitBadge(git: variants.first?.git)
            if !active.isEmpty {
                Button {
                    active.forEach { session.stop($0.key) }
                } label: {
                    Image(systemName: "stop.fill").foregroundStyle(Color.red)
                }
                .buttonStyle(.borderless)
                .help("Zatrzymaj wszystkie konfiguracje \(base)")
            }
        }
        .padding(.vertical, 2)
        .help("Konfiguracje uruchomieniowe IntelliJ: \(variants.map(\.shortName).joined(separator: ", "))")
    }
}

struct SkullButton: View {
    let entry: Entry
    let external: ExternalProcess
    @Binding var confirm: Bool

    var body: some View {
        Button {
            confirm = true
        } label: {
            Text("💀")
        }
        .buttonStyle(.borderless)
        .help("\(entry.displayName) działa poza JMR: \(external.summary). Kliknij, żeby ubić ten proces")
    }
}

extension View {
    func killConfirmation(session: WorkspaceSession, entry: Entry, isPresented: Binding<Bool>) -> some View {
        confirmationDialog("Ubić proces \(entry.displayName)?", isPresented: isPresented, titleVisibility: .visible) {
            Button("Ubij PID \(entry.external?.pid ?? 0)", role: .destructive) { session.killExternal(entry) }
            Button("Anuluj", role: .cancel) {}
        } message: {
            if let ext = entry.external {
                Text("\(ext.summary)\n\n\(String(ext.command.prefix(300)))\n\nNajpierw SIGTERM, po 5 s SIGKILL.")
            }
        }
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
            Button("Przebuduj i uruchom ponownie") { session.rebuild(entry.key) }
            Button("Build") { session.build(entry.key) }
                .disabled(entry.runState.isActive)
            Button("Uruchom testy") { session.test(entry.key) }
                .disabled(entry.runState.isActive)
            Divider()
            ServiceGroupsMenu(session: session, entry: entry)
            if let ext = entry.external {
                Divider()
                Button("💀 Ubij proces spoza JMR (PID \(ext.pid))") { session.killExternal(entry) }
                Button("Kopiuj komendę procesu") { copyToPasteboard(ext.command) }
            }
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
