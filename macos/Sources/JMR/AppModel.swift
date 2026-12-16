import AppKit
import Foundation
import JMRCore

final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published private(set) var session: WorkspaceSession?
    @Published private(set) var toolchain: ToolchainInfo?
    @Published private(set) var toolchainError: String?
    @Published private(set) var toolchainLoading = false
    @Published private(set) var engine: EngineCandidate?
    @Published private(set) var environmentReady = false
    @Published var recentFolders: [String] = UserDefaults.standard.stringArray(forKey: "recentFolders") ?? []

    private(set) var environment: [String: String] = ProcessInfo.processInfo.environment
    private var pendingFolder: String?

    var engineOverride: String? {
        let v = UserDefaults.standard.string(forKey: EngineLocator.defaultsKey)?.trimmingCharacters(in: .whitespaces)
        return (v?.isEmpty ?? true) ? nil : v
    }

    func bootstrap() {
        DispatchQueue.global(qos: .userInitiated).async {
            let shell = ShellEnvironment.fromLoginShell()
            let env = ShellEnvironment.merged(base: ProcessInfo.processInfo.environment, shell: shell)
            DispatchQueue.main.async {
                self.environment = env
                self.environmentReady = true
                self.refreshToolchain()
                if let folder = self.pendingFolder ?? Self.folderArgument() {
                    self.pendingFolder = nil
                    self.open(folder: folder)
                }
            }
        }
    }

    static func folderArgument() -> String? {
        CommandLine.arguments.dropFirst().first { arg in
            var isDir: ObjCBool = false
            return !arg.hasPrefix("-") && FileManager.default.fileExists(atPath: (arg as NSString).expandingTildeInPath, isDirectory: &isDir) && isDir.boolValue
        }
    }

    func locateEngine() -> EngineCandidate? {
        let plist = Bundle.main.object(forInfoDictionaryKey: EngineLocator.infoPlistKey) as? String
        let found = EngineLocator.locate(override: engineOverride, environment: environment, infoPlist: plist)
        engine = found
        return found
    }

    func refreshToolchain() {
        guard environmentReady else { return }
        guard let engine = locateEngine() else {
            toolchain = nil
            toolchainError = "Nie znalazłem silnika JMR (jmr.sh). Wskaż go w Ustawieniach (⌘,)."
            return
        }
        toolchainLoading = true
        toolchainError = nil
        let env = environment
        let dir = session?.directory
        DispatchQueue.global(qos: .userInitiated).async {
            let result = ToolchainProbe.run(engine: engine.path, directory: dir, environment: env)
            DispatchQueue.main.async {
                self.toolchainLoading = false
                switch result {
                case let .success(info):
                    self.toolchain = info
                    self.toolchainError = nil
                case let .failure(f):
                    self.toolchainError = f.description
                }
            }
        }
    }

    func withSelection(_ action: (WorkspaceSession, Entry) -> Void) {
        guard let s = session, let e = s.selectedEntry else { return }
        action(s, e)
    }

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Otwórz"
        panel.message = "Wybierz katalog, w którym leżą projekty (serwisy i biblioteki)"
        if let last = recentFolders.first {
            panel.directoryURL = URL(fileURLWithPath: last).deletingLastPathComponent()
        }
        if panel.runModal() == .OK, let url = panel.url {
            open(folder: url.path)
        }
    }

    func chooseEngine() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.showsHiddenFiles = true
        panel.message = "Wskaż plik jmr.sh z repozytorium java-microservices-runner"
        if panel.runModal() == .OK, let url = panel.url {
            UserDefaults.standard.set(url.path, forKey: EngineLocator.defaultsKey)
            refreshToolchain()
        }
    }

    func open(folder: String) {
        let path = (folder as NSString).expandingTildeInPath
        guard environmentReady else {
            pendingFolder = path
            return
        }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue else {
            toolchainError = "Katalog nie istnieje: \(path)"
            removeRecent(path)
            return
        }
        guard let engine = locateEngine() else {
            toolchainError = "Nie znalazłem silnika JMR (jmr.sh). Wskaż go w Ustawieniach (⌘,)."
            return
        }
        addRecent(path)
        let start = { [self] in
            let s = WorkspaceSession(directory: path, engine: engine.path, environment: environment)
            session = s
            s.start()
            refreshToolchain()
        }
        if let old = session {
            session = nil
            old.shutdown { start() }
        } else {
            start()
        }
    }

    func closeWorkspace() {
        guard let old = session else { return }
        session = nil
        old.shutdown {}
    }

    private func addRecent(_ path: String) {
        recentFolders.removeAll { $0 == path }
        recentFolders.insert(path, at: 0)
        recentFolders = Array(recentFolders.prefix(10))
        UserDefaults.standard.set(recentFolders, forKey: "recentFolders")
    }

    func removeRecent(_ path: String) {
        recentFolders.removeAll { $0 == path }
        UserDefaults.standard.set(recentFolders, forKey: "recentFolders")
    }
}
