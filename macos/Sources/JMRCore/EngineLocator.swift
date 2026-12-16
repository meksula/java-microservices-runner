import Foundation

public struct EngineCandidate: Equatable, Sendable {
    public var path: String
    public var source: String
}

/// Finds `jmr.sh` (the Python engine launcher from this repository).
public enum EngineLocator {
    public static let infoPlistKey = "JMREnginePath"
    public static let defaultsKey = "enginePath"

    public static func repoFromSource(_ file: String = #filePath) -> String {
        var url = URL(fileURLWithPath: file)
        for _ in 0..<4 { url.deleteLastPathComponent() }
        return url.appendingPathComponent("jmr.sh").path
    }

    public static func candidates(override: String?, environment: [String: String], infoPlist: String?, home: String = NSHomeDirectory()) -> [EngineCandidate] {
        var out: [EngineCandidate] = []
        func add(_ p: String?, _ src: String) {
            guard let p, !p.isEmpty else { return }
            let expanded = (p as NSString).expandingTildeInPath
            if !out.contains(where: { $0.path == expanded }) { out.append(EngineCandidate(path: expanded, source: src)) }
        }
        add(override, "ustawienia")
        add(environment["JMR_ENGINE"], "JMR_ENGINE")
        add(infoPlist, "Info.plist")
        add(repoFromSource(), "katalog źródeł")
        add("\(home)/tools/jmr/jmr.sh", "~/tools/jmr")
        add("\(home)/java-microservices-runner/jmr.sh", "~/java-microservices-runner")
        for dir in (environment["PATH"] ?? "").split(separator: ":") {
            add("\(dir)/jmr", "PATH")
        }
        return out
    }

    public static func locate(override: String?, environment: [String: String], infoPlist: String?) -> EngineCandidate? {
        let fm = FileManager.default
        return candidates(override: override, environment: environment, infoPlist: infoPlist)
            .first { fm.isExecutableFile(atPath: $0.path) }
    }
}
