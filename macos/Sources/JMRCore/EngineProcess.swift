import Foundation

/// Runs `jmr serve <dir>` and translates its JSON lines into `EngineEvent`s.
/// Callbacks arrive on a private serial queue; hop to the main actor yourself.
public final class EngineProcess: @unchecked Sendable {
    public var onEvent: ((EngineEvent) -> Void)?
    public var onStderr: ((String) -> Void)?
    public var onExit: ((Int32) -> Void)?

    public let engine: String
    public let directory: String
    private let environment: [String: String]
    private let process = Process()
    private let stdin = Pipe()
    private let stdout = Pipe()
    private let stderr = Pipe()
    private let queue = DispatchQueue(label: "jmr.engine")
    private var outSplitter = LineSplitter()
    private var errSplitter = LineSplitter()
    private var exited = false

    public init(engine: String, directory: String, environment: [String: String]) {
        self.engine = engine
        self.directory = directory
        self.environment = environment
    }

    public var isRunning: Bool { process.isRunning }
    public var pid: Int32 { process.processIdentifier }

    public func start() throws {
        process.executableURL = URL(fileURLWithPath: engine)
        process.arguments = ["serve", directory]
        process.currentDirectoryURL = URL(fileURLWithPath: directory)
        process.environment = environment
        process.standardInput = stdin
        process.standardOutput = stdout
        process.standardError = stderr
        stdout.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard let self else { return }
            self.queue.async { self.consumeOut(data) }
        }
        stderr.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard let self else { return }
            self.queue.async { self.consumeErr(data) }
        }
        process.terminationHandler = { [weak self] p in
            let code = p.terminationStatus
            guard let self else { return }
            self.queue.async { self.finish(code) }
        }
        try process.run()
    }

    private func consumeOut(_ data: Data) {
        if data.isEmpty {
            stdout.fileHandleForReading.readabilityHandler = nil
            if let rest = outSplitter.finish() { decode(rest) }
            return
        }
        for line in outSplitter.feed(data) { decode(line) }
    }

    private func decode(_ line: Data) {
        do {
            onEvent?(try EngineEvent.decode(line))
        } catch {
            onStderr?(String(decoding: line, as: UTF8.self))
        }
    }

    private func consumeErr(_ data: Data) {
        if data.isEmpty {
            stderr.fileHandleForReading.readabilityHandler = nil
            if let rest = errSplitter.finish() { onStderr?(String(decoding: rest, as: UTF8.self)) }
            return
        }
        for line in errSplitter.feed(data) { onStderr?(String(decoding: line, as: UTF8.self)) }
    }

    private func finish(_ code: Int32) {
        guard !exited else { return }
        exited = true
        let restOut = stdout.fileHandleForReading.readDataToEndOfFile()
        if !restOut.isEmpty { consumeOut(restOut) }
        if let rest = outSplitter.finish() { decode(rest) }
        let restErr = stderr.fileHandleForReading.readDataToEndOfFile()
        if !restErr.isEmpty { consumeErr(restErr) }
        if let rest = errSplitter.finish() { onStderr?(String(decoding: rest, as: UTF8.self)) }
        stdout.fileHandleForReading.readabilityHandler = nil
        stderr.fileHandleForReading.readabilityHandler = nil
        onExit?(code)
    }

    public func send(_ command: EngineCommand) {
        queue.async { [self] in
            guard process.isRunning else { return }
            do {
                try stdin.fileHandleForWriting.write(contentsOf: command.encoded())
            } catch {
                onStderr?("Nie udało się wysłać komendy do silnika: \(error.localizedDescription)")
            }
        }
    }

    /// Asks the engine to stop all services and exit; if it does not finish in time, it is killed.
    public func shutdown(timeout: TimeInterval = 35) {
        send(.quit)
        queue.async { [self] in try? stdin.fileHandleForWriting.close() }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeout) { [weak self] in
            guard let self, self.process.isRunning else { return }
            self.process.terminate()
        }
    }

    public func kill() {
        if process.isRunning { process.terminate() }
    }
}
