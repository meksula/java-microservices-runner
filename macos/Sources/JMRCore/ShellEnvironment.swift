import Foundation

/// Apps started from Finder/Dock get a minimal environment (PATH=/usr/bin:/bin:...), without Homebrew,
/// SDKMAN or JAVA_HOME from ~/.zshrc. We ask the user's login shell once for its environment.
public enum ShellEnvironment {
    static let begin = "__JMR_ENV_BEGIN__"
    static let end = "__JMR_ENV_END__"
    static let wanted: Set<String> = ["PATH", "JAVA_HOME", "MAVEN_HOME", "M2_HOME", "MAVEN_OPTS", "SDKMAN_DIR",
                                      "JAVA_TOOL_OPTIONS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
                                      "http_proxy", "https_proxy", "no_proxy", "LANG", "LC_ALL"]

    public static let extraPath = [
        "/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/usr/local/sbin",
        "/usr/bin", "/bin", "/usr/sbin", "/sbin",
    ]

    public static func parse(_ output: Data) -> [String: String] {
        guard let text = String(data: output, encoding: .utf8),
              let b = text.range(of: begin),
              let e = text.range(of: end, range: b.upperBound..<text.endIndex) else { return [:] }
        var env: [String: String] = [:]
        for item in text[b.upperBound..<e.lowerBound].split(whereSeparator: { $0 == "\0" || $0 == "\n" }) {
            let s = String(item)
            guard let eq = s.firstIndex(of: "="), eq != s.startIndex else { continue }
            let k = String(s[..<eq])
            if wanted.contains(k) || k.hasPrefix("JAVA_HOME_") || k.hasPrefix("JMR_") {
                env[k] = String(s[s.index(after: eq)...])
            }
        }
        return env
    }

    public static func fromLoginShell(timeout: TimeInterval = 8) -> [String: String] {
        let candidates = [ProcessInfo.processInfo.environment["SHELL"], "/bin/zsh", "/bin/bash", "/bin/sh"].compactMap { $0 }
        guard let shell = candidates.first(where: { !$0.isEmpty && FileManager.default.isExecutableFile(atPath: $0) }) else { return [:] }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: shell)
        p.arguments = ["-l", "-i", "-c", "printf '\\n\(begin)'; /usr/bin/env -0 2>/dev/null || /usr/bin/env; printf '\(end)\\n'"]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        let collected = DataBox()
        out.fileHandleForReading.readabilityHandler = { h in collected.append(h.availableData) }
        do { try p.run() } catch { return [:] }
        let deadline = Date().addingTimeInterval(timeout)
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if p.isRunning { p.terminate() }
        p.waitUntilExit()
        out.fileHandleForReading.readabilityHandler = nil
        let rest = out.fileHandleForReading.readDataToEndOfFile()
        collected.append(rest)
        return parse(collected.value)
    }

    public static func merged(base: [String: String], shell: [String: String], home: String = NSHomeDirectory()) -> [String: String] {
        var env = base
        for (k, v) in shell { env[k] = v }
        var path = (env["PATH"] ?? "").split(separator: ":").map(String.init)
        for extra in extraPath + ["\(home)/.sdkman/candidates/maven/current/bin", "\(home)/.local/bin"] where !path.contains(extra) {
            path.append(extra)
        }
        env["PATH"] = path.joined(separator: ":")
        if env["LANG"] == nil { env["LANG"] = "en_US.UTF-8" }
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return env
    }
}

final class DataBox: @unchecked Sendable {
    private var data = Data()
    private let lock = NSLock()

    func append(_ chunk: Data) {
        lock.lock(); data.append(chunk); lock.unlock()
    }

    var value: Data {
        lock.lock(); defer { lock.unlock() }
        return data
    }
}
