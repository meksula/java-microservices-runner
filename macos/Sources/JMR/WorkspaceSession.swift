import AppKit
import Foundation
import JMRCore

final class LogStore {
    static let maxLines = 100_000
    private(set) var lines: [String] = []
    private(set) var generation = 0

    func append(_ new: [String]) {
        lines.append(contentsOf: new)
        if lines.count > Self.maxLines {
            lines.removeFirst(lines.count - Self.maxLines + Self.maxLines / 5)
            generation += 1
        }
    }

    func reset(_ new: [String]) {
        lines = new
        generation += 1
    }

    var text: String { lines.joined(separator: "\n") }
}

struct Notice: Identifiable, Equatable {
    let id = UUID()
    let level: NoticeLevel
    let text: String
}

/// Opens the group editor sheet: oldName == nil creates a new group.
struct GroupDraft: Identifiable {
    let id = UUID()
    var oldName: String?
    var name: String
    var members: [String]
}

enum EngineStatus: Equatable {
    case starting
    case ready
    case exited(Int32)
    case failed(String)
}

final class WorkspaceSession: ObservableObject, Identifiable {
    let directory: String
    let engine: EngineProcess

    @Published private(set) var hello: Hello?
    @Published private(set) var entries: [Entry] = []
    @Published private(set) var groups: [ServiceGroup] = []
    @Published var groupDraft: GroupDraft?
    @Published private(set) var status: EngineStatus = .starting
    @Published private(set) var logRevision = 0
    @Published var notice: Notice?
    @Published var selection: String? {
        didSet {
            logRevision += 1
            AppModel.shared.objectWillChange.send()
        }
    }

    private(set) var logs: [String: LogStore] = ["jmr": LogStore()]
    private var exitHandlers: [() -> Void] = []
    private var noticeTimer: Timer?

    var name: String { (directory as NSString).lastPathComponent }
    var services: [Entry] { entries.filter { $0.kind == .service } }
    /// Services for the sidebar: plain ones, and run-configuration variants folded under their service.
    var serviceRows: [ServiceRowItem] {
        var out: [ServiceRowItem] = []
        var index: [String: Int] = [:]
        for e in services {
            guard e.isVariant else {
                out.append(.single(e))
                continue
            }
            if let i = index[e.family], case let .family(base, list) = out[i] {
                out[i] = .family(base: base, variants: list + [e])
            } else {
                index[e.family] = out.count
                out.append(.family(base: e.family, variants: [e]))
            }
        }
        return out
    }
    func displayName(_ service: String) -> String {
        services.first { $0.name == service }?.displayName ?? service
    }
    var libraries: [Entry] { entries.filter { $0.kind == .library } }
    var selectedEntry: Entry? { entries.first { $0.key == selection } }
    var selectedGroup: ServiceGroup? { groups.first { $0.key == selection } }
    var isEngineRunning: Bool { engine.isRunning }
    var runningCount: Int { services.filter { $0.runState == .running }.count }

    init(directory: String, engine path: String, environment: [String: String]) {
        self.directory = directory
        self.engine = EngineProcess(engine: path, directory: directory, environment: environment)
    }

    func log(_ key: String) -> LogStore {
        if let l = logs[key] { return l }
        let l = LogStore()
        logs[key] = l
        return l
    }

    func start() {
        engine.onEvent = { [weak self] e in DispatchQueue.main.async { self?.handle(e) } }
        engine.onStderr = { [weak self] line in DispatchQueue.main.async { self?.appendLog("jmr", [line]) } }
        engine.onExit = { [weak self] code in DispatchQueue.main.async { self?.exited(code) } }
        appendLog("jmr", ["[app] $ \(engine.engine) serve \(directory)",
                          "[app] Uruchamiam silnik JMR (pierwszy start może potrwać: instalacja zależności Pythona)…"])
        do {
            try engine.start()
        } catch {
            status = .failed("Nie mogę uruchomić \(engine.engine): \(error.localizedDescription)")
            appendLog("jmr", ["[app] ✗ \(error.localizedDescription)"])
        }
    }

    private func handle(_ event: EngineEvent) {
        switch event {
        case let .hello(h):
            hello = h
            entries = h.entries
            groups = h.groups ?? []
            status = .ready
            if h.protocol != supportedProtocol {
                show(Notice(level: .warning, text: "Wersja protokołu silnika (\(h.protocol)) różni się od aplikacji (\(supportedProtocol)). Zaktualizuj repozytorium JMR."))
            }
            if selection == nil { selection = services.first?.key ?? "jmr" }
        case let .entries(list):
            entries = list
        case let .groups(list):
            let deleted = groups.contains { $0.key == selection } && !list.contains { $0.key == selection }
            groups = list
            AppModel.shared.objectWillChange.send()
            if deleted { selection = services.first?.key ?? "jmr" }
        case let .log(key, lines, reset):
            if reset { log(key).reset(lines) } else { log(key).append(lines) }
            if key == selection { logRevision += 1 }
        case let .notice(level, text):
            show(Notice(level: level, text: text))
        case .pong, .unknown:
            break
        case .bye:
            appendLog("jmr", ["[app] Silnik zatrzymał serwisy i kończy pracę"])
        }
    }

    private func exited(_ code: Int32) {
        if case .failed = status {} else { status = .exited(code) }
        entries = entries.map { var e = $0; e.state = RunState.stopped.rawValue; e.ports = []; return e }
        appendLog("jmr", ["[app] Silnik JMR zakończył pracę (kod \(code))"])
        if code != 0 && hello == nil {
            selection = "jmr"
            status = .failed("Silnik JMR nie wystartował (kod \(code)). Szczegóły w logu JMR.")
        }
        let handlers = exitHandlers
        exitHandlers = []
        handlers.forEach { $0() }
    }

    private func appendLog(_ key: String, _ lines: [String]) {
        log(key).append(lines)
        if key == selection { logRevision += 1 }
    }

    func show(_ n: Notice) {
        notice = n
        noticeTimer?.invalidate()
        noticeTimer = Timer.scheduledTimer(withTimeInterval: n.level == .info ? 3 : 6, repeats: false) { [weak self] _ in
            self?.notice = nil
        }
    }

    func start(_ key: String, build: Bool) { engine.send(.start(key: key, build: build)) }
    func stop(_ key: String) { engine.send(.stop(key: key)) }
    func restart(_ key: String) { engine.send(.restart(key: key, build: true)) }
    func build(_ key: String) { engine.send(.build(key: key)) }
    func rebuild(_ key: String) { engine.send(.rebuild(key: key)) }
    func test(_ key: String) { engine.send(.test(key: key)) }
    func killExternal(_ entry: Entry) {
        if let ext = entry.external { engine.send(.killExternal(key: entry.key, pid: ext.pid)) }
    }
    func configure(_ key: String, _ settings: ServiceSettings) { engine.send(.configure(key: key, settings: settings)) }
    func startAll() { engine.send(.startAll(build: true)) }
    func stopAll() { engine.send(.stopAll) }
    func startGroup(_ g: ServiceGroup, build: Bool = true, exclusive: Bool = false) {
        engine.send(.groupStart(name: g.name, build: build, exclusive: exclusive))
    }
    func stopGroup(_ g: ServiceGroup) { engine.send(.groupStop(name: g.name)) }
    func restartGroup(_ g: ServiceGroup) { engine.send(.groupRestart(name: g.name)) }
    func toggleGroup(_ g: ServiceGroup) { if g.isActive { stopGroup(g) } else { startGroup(g) } }
    func deleteGroup(_ g: ServiceGroup) { engine.send(.groupDelete(name: g.name)) }
    func saveGroup(_ draft: GroupDraft) {
        let name = draft.name.trimmingCharacters(in: .whitespacesAndNewlines)
        engine.send(.groupSave(name: name, services: draft.members, oldName: draft.oldName))
        if draft.oldName == nil || selection == draft.oldName.map(ServiceGroup.key) {
            selection = ServiceGroup.key(name)
        }
    }
    func newGroup(with members: [String] = []) { groupDraft = GroupDraft(oldName: nil, name: "", members: members) }
    func editGroup(_ g: ServiceGroup) { groupDraft = GroupDraft(oldName: g.name, name: g.name, members: g.services) }
    func setMembership(_ entry: Entry, group: String, member: Bool) {
        var current = entry.groups ?? []
        if member, !current.contains(group) { current.append(group) }
        if !member { current.removeAll { $0 == group } }
        engine.send(.groupMembership(key: entry.key, groups: current))
    }
    func members(of g: ServiceGroup) -> [Entry] {
        g.services.compactMap { name in services.first { $0.name == name } }
    }

    func gitFetch(_ keys: [String]? = nil) { engine.send(.gitFetch(keys: keys, parallel: gitParallel)) }
    func gitPull(_ keys: [String]? = nil) { engine.send(.gitPull(keys: keys, parallel: gitParallel)) }
    func gitRefresh() { engine.send(.gitStatus) }

    var gitParallel: Bool { UserDefaults.standard.object(forKey: "gitParallel") as? Bool ?? true }
    var hasGit: Bool { entries.contains { $0.git != nil } }
    var gitBusy: Bool { entries.contains { $0.git?.isBusy ?? false } }
    var gitBehind: Int {
        var seen = Set<String>()
        return entries.compactMap(\.git).filter { seen.insert($0.repo).inserted }.reduce(0) { $0 + $1.behind }
    }

    func toggle(_ entry: Entry) {
        if entry.runState.isActive { stop(entry.key) } else { start(entry.key, build: true) }
    }

    func clearLog(_ key: String) {
        log(key).reset([])
        if key == selection { logRevision += 1 }
        if key != "jmr" || hello != nil { engine.send(.clear(key: key)) }
    }

    func copyLog(_ key: String) {
        let text = log(key).text
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        let n = text.isEmpty ? 0 : log(key).lines.count
        show(Notice(level: .info, text: "Skopiowano \(n) linii do schowka"))
    }

    func shutdown(_ done: @escaping () -> Void) {
        guard engine.isRunning else {
            done()
            return
        }
        exitHandlers.append(done)
        appendLog("jmr", ["[app] Zatrzymuję serwisy…"])
        engine.shutdown()
    }
}

enum ServiceRowItem: Identifiable {
    case single(Entry)
    case family(base: String, variants: [Entry])

    var id: String {
        switch self {
        case let .single(e): return e.key
        case let .family(base, _): return "var:\(base)"
        }
    }
}
