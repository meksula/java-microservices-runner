import Foundation

public struct MavenInfo: Codable, Equatable, Sendable {
    public var command: [String]
    public var version: String?
    public var source: String
    public var label: String
}

/// Output of `jmr env --json`: what the engine detected on this Mac, without scanning projects.
public struct ToolchainInfo: Codable, Equatable, Sendable {
    public var javas: [JavaInfo]
    public var maven: MavenInfo?
    public var localRepo: String
    public var python: String
    public var jmr: String

    public static func parse(_ output: Data) -> ToolchainInfo? {
        let text = String(decoding: output, as: UTF8.self)
        for line in text.split(whereSeparator: \.isNewline).reversed() where line.hasPrefix("{") {
            if let info = try? JSONDecoder().decode(ToolchainInfo.self, from: Data(line.utf8)) { return info }
        }
        return nil
    }
}

public enum ToolchainProbe {
    public struct Failure: Error, CustomStringConvertible {
        public var description: String
    }

    /// Runs `<engine> env --json [dir]`. The first run may take a while: jmr.sh creates its .venv.
    public static func run(engine: String, directory: String?, environment: [String: String], timeout: TimeInterval = 300) -> Result<ToolchainInfo, Failure> {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: engine)
        p.arguments = ["env", "--json"] + (directory.map { [$0] } ?? [])
        p.environment = environment
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        p.standardInput = FileHandle.nullDevice
        let outData = DataBox(), errData = DataBox()
        out.fileHandleForReading.readabilityHandler = { outData.append($0.availableData) }
        err.fileHandleForReading.readabilityHandler = { errData.append($0.availableData) }
        do { try p.run() } catch {
            return .failure(Failure(description: "Nie mogę uruchomić \(engine): \(error.localizedDescription)"))
        }
        let deadline = Date().addingTimeInterval(timeout)
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if p.isRunning { p.terminate() }
        p.waitUntilExit()
        out.fileHandleForReading.readabilityHandler = nil
        err.fileHandleForReading.readabilityHandler = nil
        outData.append(out.fileHandleForReading.readDataToEndOfFile())
        errData.append(err.fileHandleForReading.readDataToEndOfFile())
        if let info = parse(outData.value) { return .success(info) }
        let stderr = String(decoding: errData.value, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        return .failure(Failure(description: stderr.isEmpty ? "Silnik JMR zakończył się kodem \(p.terminationStatus) bez wyniku" : stderr))
    }

    static func parse(_ data: Data) -> ToolchainInfo? { ToolchainInfo.parse(data) }
}
