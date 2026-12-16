import Foundation

public let supportedProtocol = 1

public enum EntryKind: String, Codable, Sendable {
    case service, library, system
}

public enum RunState: String, Sendable {
    case stopped, building, testing, starting, running, stopping, failed

    public var isActive: Bool {
        switch self {
        case .building, .testing, .starting, .running, .stopping: return true
        case .stopped, .failed: return false
        }
    }

    public var label: String {
        switch self {
        case .stopped: return "zatrzymany"
        case .building: return "buduje"
        case .testing: return "testuje"
        case .starting: return "startuje"
        case .running: return "działa"
        case .stopping: return "zatrzymuje"
        case .failed: return "błąd"
        }
    }
}

/// Per-service options stored by the engine in <dir>/.jmr/settings.json.
public struct ServiceSettings: Codable, Equatable, Sendable {
    public var profiles: String?
    public var xms: String?
    public var xmx: String?
    public var jvmArgs: [String]
    public var args: [String]
    public var skipTests: Bool?
    /// nil = default from jmr.toml (true: the service listens on 127.0.0.1 only).
    public var localOnly: Bool?

    public init(profiles: String? = nil, xms: String? = nil, xmx: String? = nil, jvmArgs: [String] = [], args: [String] = [], skipTests: Bool? = nil, localOnly: Bool? = nil) {
        self.profiles = profiles
        self.xms = xms
        self.xmx = xmx
        self.jvmArgs = jvmArgs
        self.args = args
        self.skipTests = skipTests
        self.localOnly = localOnly
    }

    var json: [String: Any] {
        var d: [String: Any] = ["jvmArgs": jvmArgs, "args": args]
        d["profiles"] = profiles ?? NSNull()
        d["xms"] = xms ?? NSNull()
        d["xmx"] = xmx ?? NSNull()
        d["skipTests"] = skipTests.map { $0 as Any } ?? NSNull()
        d["localOnly"] = localOnly.map { $0 as Any } ?? NSNull()
        return d
    }
}

/// What the engine will actually use after merging jmr.toml and the app's settings.
public struct EffectiveSettings: Codable, Equatable, Sendable {
    public var profiles: String?
    public var tomlProfiles: String?
    /// Profiles from an IntelliJ run configuration (.run/*.run.xml); used when nothing else sets them.
    public var runProfiles: String?
    public var runConfig: String?
    /// VM options of the run configuration (variants only), already part of jvmArgs.
    public var runConfigJvmArgs: [String]?
    /// Names of extra environment variables (values stay in the engine).
    public var env: [String]?
    public var workDir: String?
    public var jvmArgs: [String]
    public var args: [String]
    public var buildArgs: [String]
    public var skipTests: Bool
    public var testArgs: [String]?
    /// true: JMR adds -Dserver.address=127.0.0.1 (nil from engines older than this field).
    public var localOnly: Bool?
}

/// Surefire totals of the last test run (`Tests run: …` summary lines).
public struct TestSummary: Codable, Equatable, Sendable {
    public var run: Int
    public var failures: Int
    public var errors: Int
    public var skipped: Int

    public init(run: Int, failures: Int = 0, errors: Int = 0, skipped: Int = 0) {
        self.run = run
        self.failures = failures
        self.errors = errors
        self.skipped = skipped
    }

    public var failed: Int { failures + errors }
    public var passed: Int { max(0, run - failed - skipped) }
    public var executed: Int { run - skipped }
    public var succeeded: Bool { failed == 0 }

    public var text: String {
        var parts = ["\(passed)/\(executed) zaliczonych"]
        if failures > 0 { parts.append("\(failures) nieudanych") }
        if errors > 0 { parts.append("\(errors) błędów") }
        if skipped > 0 { parts.append("\(skipped) pominiętych") }
        return parts.joined(separator: ", ")
    }
}

/// Git state of the repository a project lives in (shared by all projects of that repository).
public struct GitInfo: Codable, Equatable, Sendable {
    public var repo: String
    public var path: String
    public var state: String
    public var message: String
    public var branch: String?
    public var head: String?
    public var upstream: String?
    public var ahead: Int
    public var behind: Int
    public var dirty: Int
    public var summary: String?

    public var isBusy: Bool { state == "fetching" || state == "pulling" }
    public var failed: Bool { state == "failed" }

    public var stateLabel: String? {
        switch state {
        case "fetching": return "fetch…"
        case "pulling": return "pull…"
        default: return nil
        }
    }
}

/// A process of this service that JMR did not start (IntelliJ, a terminal, an agent).
public struct ExternalProcess: Codable, Equatable, Sendable {
    public var pid: Int
    public var source: String
    public var reason: String
    public var ports: [Int]
    public var command: String

    public init(pid: Int, source: String, reason: String, ports: [Int] = [], command: String = "") {
        self.pid = pid
        self.source = source
        self.reason = reason
        self.ports = ports
        self.command = command
    }

    public var summary: String {
        let p = ports.isEmpty ? "" : " na :" + ports.map(String.init).joined(separator: ", :")
        return "PID \(pid) (\(source))\(p)"
    }
}

/// A named set of services stored in <dir>/.jmr/settings.json, started with one click.
public struct ServiceGroup: Codable, Identifiable, Equatable, Sendable {
    public var name: String
    public var services: [String]
    /// Members that are not services of the opened folder (renamed or from another workspace).
    public var missing: [String]
    public var running: Int
    public var active: Int
    public var failed: Int
    public var external: Int

    public init(name: String, services: [String], missing: [String] = [], running: Int = 0, active: Int = 0,
                failed: Int = 0, external: Int = 0) {
        self.name = name
        self.services = services
        self.missing = missing
        self.running = running
        self.active = active
        self.failed = failed
        self.external = external
    }

    public var id: String { name }
    public var key: String { Self.key(name) }
    public var available: Int { services.count - missing.count }
    public var isActive: Bool { active > 0 }
    public var allRunning: Bool { available > 0 && running == available }
    public var progress: String { "\(running)/\(available)" }

    public static func key(_ name: String) -> String { "grp:\(name)" }
}

public struct Entry: Codable, Identifiable, Equatable, Sendable {
    public var key: String
    public var kind: EntryKind
    public var name: String
    /// The service a run-configuration variant belongs to (equals name for plain services).
    public var base: String?
    /// Name of the IntelliJ run configuration when the service has several (.run/*.run.xml).
    public var variant: String?
    public var state: String
    public var message: String
    public var ports: [Int]
    public var expectedPort: Int?
    public var java: Int?
    public var javaHome: String?
    public var javaWarning: String?
    public var dir: String?
    public var logFile: String?
    public var coord: String?
    public var availableProfiles: [String]?
    public var settings: ServiceSettings?
    public var effective: EffectiveSettings?
    public var tests: TestSummary?
    public var git: GitInfo?
    public var external: ExternalProcess?
    /// Groups this service belongs to (services only).
    public var groups: [String]?

    public var id: String { key }
    public var isVariant: Bool { variant != nil }
    public var family: String { base ?? name }
    /// Short name for lists: the configuration's own name for a variant.
    public var shortName: String { variant ?? name }
    /// "orders › Local" for a variant, the plain name otherwise.
    public var displayName: String { variant.map { "\(family) › \($0)" } ?? name }
    public var runState: RunState { RunState(rawValue: state) ?? .stopped }
    public var port: Int? { ports.first }
    /// Running, but in a process JMR did not start.
    public var runsElsewhere: Bool { external != nil && !runState.isActive }
    public var libraryInstalled: Bool { kind == .library && runState == .stopped && message == "ok" }

    public init(key: String, kind: EntryKind, name: String, state: String = "stopped", message: String = "",
                ports: [Int] = [], expectedPort: Int? = nil, java: Int? = nil, javaHome: String? = nil,
                javaWarning: String? = nil, dir: String? = nil, logFile: String? = nil, coord: String? = nil) {
        self.key = key
        self.kind = kind
        self.name = name
        self.state = state
        self.message = message
        self.ports = ports
        self.expectedPort = expectedPort
        self.java = java
        self.javaHome = javaHome
        self.javaWarning = javaWarning
        self.dir = dir
        self.logFile = logFile
        self.coord = coord
    }
}

public struct JavaInfo: Codable, Equatable, Sendable {
    public var major: Int
    public var version: String
    public var home: String
    public var source: String
}

public struct Hello: Codable, Equatable, Sendable {
    public var `protocol`: Int
    public var version: String
    public var root: String
    public var maven: String?
    public var localRepo: String
    public var javas: [JavaInfo]
    public var errors: [String]
    public var entries: [Entry]
    public var groups: [ServiceGroup]?
}

public enum NoticeLevel: String, Codable, Sendable {
    case info, warning, error
}

public enum EngineEvent: Equatable, Sendable {
    case hello(Hello)
    case entries([Entry])
    case groups([ServiceGroup])
    case log(key: String, lines: [String], reset: Bool)
    case notice(level: NoticeLevel, text: String)
    case pong
    case bye
    case unknown(String)

    private struct Envelope: Decodable { var type: String }
    private struct EntriesBody: Decodable { var entries: [Entry] }
    private struct GroupsBody: Decodable { var groups: [ServiceGroup] }
    private struct LogBody: Decodable { var key: String; var lines: [String]; var reset: Bool }
    private struct NoticeBody: Decodable { var level: String; var text: String }

    public static func decode(_ data: Data) throws -> EngineEvent {
        let decoder = JSONDecoder()
        let type = try decoder.decode(Envelope.self, from: data).type
        switch type {
        case "hello":
            return .hello(try decoder.decode(Hello.self, from: data))
        case "entries":
            return .entries(try decoder.decode(EntriesBody.self, from: data).entries)
        case "groups":
            return .groups(try decoder.decode(GroupsBody.self, from: data).groups)
        case "log":
            let b = try decoder.decode(LogBody.self, from: data)
            return .log(key: b.key, lines: b.lines, reset: b.reset)
        case "notice":
            let b = try decoder.decode(NoticeBody.self, from: data)
            return .notice(level: NoticeLevel(rawValue: b.level) ?? .info, text: b.text)
        case "pong":
            return .pong
        case "bye":
            return .bye
        default:
            return .unknown(type)
        }
    }
}

public enum EngineCommand: Equatable, Sendable {
    case start(key: String, build: Bool)
    case stop(key: String)
    case restart(key: String, build: Bool)
    /// Builds even when the engine's checksum says nothing changed, then (re)starts.
    case rebuild(key: String)
    case build(key: String)
    case test(key: String)
    /// Kills the foreign process of a service; pid guards against killing a process that replaced it.
    case killExternal(key: String, pid: Int)
    case clear(key: String)
    case configure(key: String, settings: ServiceSettings)
    case startAll(build: Bool)
    case stopAll
    /// Creates or updates a group; oldName renames an existing one.
    case groupSave(name: String, services: [String], oldName: String?)
    case groupDelete(name: String)
    /// exclusive stops every service outside the group first.
    case groupStart(name: String, build: Bool, exclusive: Bool)
    case groupStop(name: String)
    case groupRestart(name: String)
    /// Puts a service in exactly these groups (missing ones are created).
    case groupMembership(key: String, groups: [String])
    /// keys == nil means every repository in the workspace.
    case gitFetch(keys: [String]?, parallel: Bool)
    case gitPull(keys: [String]?, parallel: Bool)
    case gitStatus
    case ping
    case quit

    var json: [String: Any] {
        switch self {
        case let .start(key, build): return ["cmd": "start", "key": key, "build": build]
        case let .stop(key): return ["cmd": "stop", "key": key]
        case let .restart(key, build): return ["cmd": "restart", "key": key, "build": build]
        case let .rebuild(key): return ["cmd": "restart", "key": key, "build": true, "force": true]
        case let .build(key): return ["cmd": "build", "key": key]
        case let .test(key): return ["cmd": "test", "key": key]
        case let .killExternal(key, pid): return ["cmd": "kill_external", "key": key, "pid": pid]
        case let .clear(key): return ["cmd": "clear", "key": key]
        case let .configure(key, settings): return ["cmd": "configure", "key": key, "settings": settings.json]
        case let .startAll(build): return ["cmd": "start_all", "build": build]
        case .stopAll: return ["cmd": "stop_all"]
        case let .groupSave(name, services, oldName):
            var d: [String: Any] = ["cmd": "group_save", "name": name, "services": services]
            if let oldName { d["oldName"] = oldName }
            return d
        case let .groupDelete(name): return ["cmd": "group_delete", "name": name]
        case let .groupStart(name, build, exclusive):
            return ["cmd": "group_start", "name": name, "build": build, "exclusive": exclusive]
        case let .groupStop(name): return ["cmd": "group_stop", "name": name]
        case let .groupRestart(name): return ["cmd": "group_restart", "name": name, "build": true]
        case let .groupMembership(key, groups): return ["cmd": "group_membership", "key": key, "groups": groups]
        case let .gitFetch(keys, parallel): return Self.git("git_fetch", keys, parallel)
        case let .gitPull(keys, parallel): return Self.git("git_pull", keys, parallel)
        case .gitStatus: return ["cmd": "git_status"]
        case .ping: return ["cmd": "ping"]
        case .quit: return ["cmd": "quit"]
        }
    }

    private static func git(_ cmd: String, _ keys: [String]?, _ parallel: Bool) -> [String: Any] {
        var d: [String: Any] = ["cmd": cmd, "parallel": parallel]
        if let keys { d["keys"] = keys }
        return d
    }

    public func encoded() -> Data {
        var data = (try? JSONSerialization.data(withJSONObject: json, options: [.sortedKeys])) ?? Data()
        data.append(0x0A)
        return data
    }
}

public struct LineSplitter: Sendable {
    private var pending = Data()

    public init() {}

    public mutating func feed(_ chunk: Data) -> [Data] {
        pending.append(chunk)
        var lines: [Data] = []
        while let nl = pending.firstIndex(of: 0x0A) {
            var line = pending[pending.startIndex..<nl]
            if line.last == 0x0D { line = line.dropLast() }
            if !line.isEmpty { lines.append(Data(line)) }
            pending = Data(pending[pending.index(after: nl)...])
        }
        return lines
    }

    public mutating func finish() -> Data? {
        defer { pending = Data() }
        return pending.isEmpty ? nil : pending
    }
}
