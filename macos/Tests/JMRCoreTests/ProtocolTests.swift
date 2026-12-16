import XCTest
@testable import JMRCore

final class ProtocolTests: XCTestCase {
    func testDecodeHello() throws {
        let json = """
        {"type":"hello","protocol":1,"version":"0.1.0","root":"/w","maven":"Maven 3.9.9 (mvn)","localRepo":"/r",
         "javas":[{"major":21,"version":"21.0.5","home":"/jdk21","source":"SDKMAN"}],"errors":[],
         "entries":[{"key":"svc:orders","kind":"service","name":"orders","state":"running","message":"","ports":[8081],
                     "expectedPort":8081,"java":21,"javaHome":"/jdk21","dir":"/w/orders","logFile":null,"coord":"pl.x:orders:1.0"},
                    {"key":"jmr","kind":"system","name":"JMR","state":"stopped","message":"","ports":[],"expectedPort":null,
                     "java":null,"javaHome":null,"dir":"/w","logFile":null,"coord":null}]}
        """
        guard case let .hello(h) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(h.javas.first?.major, 21)
        XCTAssertEqual(h.entries.count, 2)
        XCTAssertEqual(h.entries[0].runState, .running)
        XCTAssertEqual(h.entries[0].port, 8081)
        XCTAssertEqual(h.entries[1].kind, .system)
    }

    func testDecodeOthers() throws {
        XCTAssertEqual(try EngineEvent.decode(Data(#"{"type":"log","key":"jmr","lines":["a","b"],"reset":true}"#.utf8)),
                       .log(key: "jmr", lines: ["a", "b"], reset: true))
        XCTAssertEqual(try EngineEvent.decode(Data(#"{"type":"notice","level":"warning","text":"x"}"#.utf8)),
                       .notice(level: .warning, text: "x"))
        XCTAssertEqual(try EngineEvent.decode(Data(#"{"type":"bye"}"#.utf8)), .bye)
        XCTAssertEqual(try EngineEvent.decode(Data(#"{"type":"future"}"#.utf8)), .unknown("future"))
        XCTAssertThrowsError(try EngineEvent.decode(Data("JMR: instaluję".utf8)))
    }

    func testDecodeExternalProcess() throws {
        let json = """
        {"type":"entries","entries":[{"key":"svc:orders","kind":"service","name":"orders","state":"stopped","message":"","ports":[],
         "expectedPort":8081,"external":{"pid":4321,"source":"IntelliJ IDEA","reason":"classpath","ports":[8081],"command":"java Main"}},
         {"key":"svc:billing","kind":"service","name":"billing","state":"running","message":"","ports":[8082],"external":null}]}
        """
        guard case let .entries(e) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(e[0].external?.pid, 4321)
        XCTAssertTrue(e[0].runsElsewhere)
        XCTAssertEqual(e[0].external?.summary, "PID 4321 (IntelliJ IDEA) na :8081")
        XCTAssertNil(e[1].external)
        XCTAssertFalse(e[1].runsElsewhere)
        let cmd = try JSONSerialization.jsonObject(with: EngineCommand.killExternal(key: "svc:orders", pid: 4321).encoded()) as? [String: Any]
        XCTAssertEqual(cmd?["cmd"] as? String, "kill_external")
        XCTAssertEqual(cmd?["pid"] as? Int, 4321)
    }

    func testRebuildCommand() throws {
        let cmd = try JSONSerialization.jsonObject(with: EngineCommand.rebuild(key: "svc:orders").encoded()) as? [String: Any]
        XCTAssertEqual(cmd?["cmd"] as? String, "restart")
        XCTAssertEqual(cmd?["build"] as? Bool, true)
        XCTAssertEqual(cmd?["force"] as? Bool, true)
    }

    func testGroups() throws {
        let json = """
        {"type":"groups","groups":[{"name":"e2e","services":["orders","billing","ghost"],"missing":["ghost"],
         "running":1,"active":2,"failed":0,"external":0},{"name":"pusta","services":[],"missing":[],"running":0,"active":0,"failed":0,"external":0}]}
        """
        guard case let .groups(g) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(g.count, 2)
        XCTAssertEqual(g[0].key, "grp:e2e")
        XCTAssertEqual(g[0].progress, "1/2")
        XCTAssertTrue(g[0].isActive)
        XCTAssertFalse(g[0].allRunning)
        XCTAssertFalse(g[1].allRunning)
        let hello = """
        {"type":"hello","protocol":1,"version":"0.2.0","root":"/w","maven":null,"localRepo":"/r","javas":[],"errors":[],
         "entries":[{"key":"svc:orders","kind":"service","name":"orders","state":"stopped","message":"","ports":[],"groups":["e2e"]}],
         "groups":[{"name":"e2e","services":["orders"],"missing":[],"running":0,"active":0,"failed":0,"external":0}]}
        """
        guard case let .hello(h) = try EngineEvent.decode(Data(hello.utf8)) else { return XCTFail() }
        XCTAssertEqual(h.groups?.first?.services, ["orders"])
        XCTAssertEqual(h.entries[0].groups, ["e2e"])
        let old = #"{"type":"hello","protocol":1,"version":"0.1","root":"/w","localRepo":"/r","javas":[],"errors":[],"entries":[]}"#
        guard case let .hello(h2) = try EngineEvent.decode(Data(old.utf8)) else { return XCTFail() }
        XCTAssertNil(h2.groups)

        func obj(_ c: EngineCommand) throws -> [String: Any] {
            try XCTUnwrap(JSONSerialization.jsonObject(with: c.encoded()) as? [String: Any])
        }
        let save = try obj(.groupSave(name: "e2e", services: ["a", "b"], oldName: "old"))
        XCTAssertEqual(save["cmd"] as? String, "group_save")
        XCTAssertEqual(save["services"] as? [String], ["a", "b"])
        XCTAssertEqual(save["oldName"] as? String, "old")
        XCTAssertNil(try obj(.groupSave(name: "e2e", services: [], oldName: nil))["oldName"])
        let start = try obj(.groupStart(name: "e2e", build: false, exclusive: true))
        XCTAssertEqual(start["cmd"] as? String, "group_start")
        XCTAssertEqual(start["exclusive"] as? Bool, true)
        XCTAssertEqual(start["build"] as? Bool, false)
        XCTAssertEqual(try obj(.groupMembership(key: "svc:a", groups: ["x"]))["groups"] as? [String], ["x"])
        XCTAssertEqual(try obj(.groupDelete(name: "e2e"))["cmd"] as? String, "group_delete")
    }

    func testUnknownStateFallsBack() {
        XCTAssertEqual(Entry(key: "svc:a", kind: .service, name: "a", state: "weird").runState, .stopped)
    }

    func testCommandEncoding() throws {
        let data = EngineCommand.start(key: "svc:a", build: false).encoded()
        XCTAssertEqual(data.last, 0x0A)
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        XCTAssertEqual(obj?["cmd"] as? String, "start")
        XCTAssertEqual(obj?["key"] as? String, "svc:a")
        XCTAssertEqual(obj?["build"] as? Bool, false)
        XCTAssertEqual(String(decoding: EngineCommand.stopAll.encoded(), as: UTF8.self), "{\"cmd\":\"stop_all\"}\n")
    }

    func testLineSplitter() {
        var s = LineSplitter()
        XCTAssertEqual(s.feed(Data("ab".utf8)), [])
        XCTAssertEqual(s.feed(Data("c\r\nd\n\ne".utf8)).map { String(decoding: $0, as: UTF8.self) }, ["abc", "d"])
        XCTAssertEqual(s.finish().map { String(decoding: $0, as: UTF8.self) }, "e")
        XCTAssertNil(s.finish())
    }

    func testShellEnvParse() {
        let raw = "Last login...\n__JMR_ENV_BEGIN__PATH=/opt/homebrew/bin:/usr/bin\0JAVA_HOME=/jdk\0SECRET=x\0JAVA_HOME_17=/j17\0__JMR_ENV_END__\n"
        let env = ShellEnvironment.parse(Data(raw.utf8))
        XCTAssertEqual(env["PATH"], "/opt/homebrew/bin:/usr/bin")
        XCTAssertEqual(env["JAVA_HOME"], "/jdk")
        XCTAssertEqual(env["JAVA_HOME_17"], "/j17")
        XCTAssertNil(env["SECRET"])
        XCTAssertEqual(ShellEnvironment.parse(Data("garbage".utf8)), [:])
    }

    func testMergedPath() {
        let env = ShellEnvironment.merged(base: ["PATH": "/usr/bin:/bin", "HOME": "/h"], shell: ["JAVA_HOME": "/jdk"], home: "/h")
        let path = env["PATH"]!.split(separator: ":").map(String.init)
        XCTAssertEqual(path.first, "/usr/bin")
        XCTAssertTrue(path.contains("/opt/homebrew/bin"))
        XCTAssertTrue(path.contains("/h/.sdkman/candidates/maven/current/bin"))
        XCTAssertEqual(path.filter { $0 == "/usr/bin" }.count, 1)
        XCTAssertEqual(env["JAVA_HOME"], "/jdk")
        XCTAssertEqual(env["PYTHONUNBUFFERED"], "1")
    }

    func testLocatorOrder() {
        let c = EngineLocator.candidates(override: "~/x/jmr.sh", environment: ["JMR_ENGINE": "/e/jmr.sh", "PATH": "/a:/b"],
                                         infoPlist: "/p/jmr.sh", home: "/h")
        XCTAssertEqual(c.map(\.source).prefix(3), ["ustawienia", "JMR_ENGINE", "Info.plist"])
        XCTAssertFalse(c[0].path.hasPrefix("~"))
        XCTAssertTrue(c.contains { $0.path == "/a/jmr" })
        XCTAssertTrue(EngineLocator.repoFromSource("/r/macos/Sources/JMRCore/EngineLocator.swift").hasSuffix("/r/jmr.sh"))
    }

    func testEngineProcessEndToEnd() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("jmr-fake-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let script = dir.appendingPathComponent("fake.sh")
        try """
        #!/bin/sh
        echo "starting" >&2
        echo '{"type":"hello","protocol":1,"version":"t","root":"'"$2"'","maven":null,"localRepo":"/r","javas":[],"errors":[],"entries":[]}'
        read line
        echo "{\\"type\\":\\"notice\\",\\"level\\":\\"info\\",\\"text\\":$(printf '%s' "$line" | sed 's/"/\\\\"/g; s/^/"/; s/$/"/')}"
        read line
        echo '{"type":"bye"}'
        """.write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)

        let engine = EngineProcess(engine: script.path, directory: dir.path, environment: ProcessInfo.processInfo.environment)
        var events: [EngineEvent] = []
        var errs: [String] = []
        let done = expectation(description: "exit")
        engine.onEvent = { events.append($0) }
        engine.onStderr = { errs.append($0) }
        engine.onExit = { code in XCTAssertEqual(code, 0); done.fulfill() }
        try engine.start()
        engine.send(.ping)
        engine.shutdown(timeout: 5)
        wait(for: [done], timeout: 10)
        XCTAssertEqual(errs, ["starting"])
        XCTAssertEqual(events.count, 3)
        guard case let .hello(h) = events[0] else { return XCTFail() }
        XCTAssertEqual(h.root, dir.path)
        XCTAssertEqual(events[1], .notice(level: .info, text: #"{"cmd":"ping"}"#))
        XCTAssertEqual(events[2], .bye)
    }
}

final class ToolchainTests: XCTestCase {
    func testParseSkipsNoise() {
        let out = """
        Collecting textual
        {"javas":[{"major":25,"version":"25.0.1","home":"/j25","source":"SDKMAN"}],"maven":{"command":["mvn"],"version":"3.9.9","source":"PATH","label":"Maven 3.9.9 (mvn)"},"localRepo":"/r","python":"3.13.1","jmr":"0.2.0"}

        """
        let info = ToolchainInfo.parse(Data(out.utf8))
        XCTAssertEqual(info?.javas.first?.major, 25)
        XCTAssertEqual(info?.maven?.version, "3.9.9")
        XCTAssertNil(ToolchainInfo.parse(Data("nope".utf8)))
        XCTAssertNil(ToolchainInfo.parse(Data(#"{"javas":[],"maven":null,"localRepo":"/r","python":"3","jmr":"1"}"#.utf8))?.maven)
    }

    func testProbeAgainstFakeEngine() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("jmr-env-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let script = dir.appendingPathComponent("fake.sh")
        try """
        #!/bin/sh
        [ "$1" = env ] && [ "$2" = --json ] || exit 3
        echo noise
        echo '{"javas":[],"maven":null,"localRepo":"/r","python":"3","jmr":"1"}'
        """.write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)
        let r = ToolchainProbe.run(engine: script.path, directory: nil, environment: ProcessInfo.processInfo.environment)
        XCTAssertEqual(try r.get().localRepo, "/r")
        let bad = ToolchainProbe.run(engine: "/nonexistent/jmr.sh", directory: nil, environment: [:])
        if case .success = bad { XCTFail() }
    }
}

final class ShellEnvFallbackTests: XCTestCase {
    func testNewlineSeparatedEnv() {
        let raw = "\n__JMR_ENV_BEGIN__HOME=/h\nPATH=/a:/b\nMAVEN_HOME=/m\n__JMR_ENV_END__\n"
        let env = ShellEnvironment.parse(Data(raw.utf8))
        XCTAssertEqual(env, ["PATH": "/a:/b", "MAVEN_HOME": "/m"])
    }

    func testRealShell() {
        let env = ShellEnvironment.fromLoginShell(timeout: 5)
        XCTAssertNotNil(env["PATH"])
    }
}

final class SettingsProtocolTests: XCTestCase {
    func testDecodeEntryWithSettings() throws {
        let json = """
        {"type":"entries","entries":[{"key":"svc:a","kind":"service","name":"a","state":"stopped","message":"","ports":[],
          "expectedPort":null,"java":21,"javaHome":null,"javaWarning":null,"dir":"/a","logFile":null,"coord":null,
          "availableProfiles":["dev","local"],
          "settings":{"profiles":"local","xms":"512M","xmx":null,"jvmArgs":[],"args":[],"skipTests":false},
          "effective":{"profiles":"local","tomlProfiles":null,"jvmArgs":["-Xms512M"],"args":[],"buildArgs":[],"skipTests":false}},
         {"key":"lib:c","kind":"library","name":"c","state":"stopped","message":"","ports":[]}]}
        """
        guard case let .entries(list) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(list[0].availableProfiles, ["dev", "local"])
        XCTAssertEqual(list[0].settings?.skipTests, false)
        XCTAssertNil(list[0].settings?.xmx)
        XCTAssertEqual(list[0].effective?.jvmArgs, ["-Xms512M"])
        XCTAssertNil(list[1].settings)
    }

    func testDecodeRunConfigProfiles() throws {
        let json = """
        {"profiles":"local","tomlProfiles":null,"runProfiles":"local","runConfig":"Orders (orders/.run/Orders.run.xml)",
         "jvmArgs":[],"args":[],"buildArgs":[],"skipTests":true}
        """
        let e = try JSONDecoder().decode(EffectiveSettings.self, from: Data(json.utf8))
        XCTAssertEqual(e.runProfiles, "local")
        XCTAssertEqual(e.runConfig, "Orders (orders/.run/Orders.run.xml)")
        XCTAssertNil(e.localOnly)
    }

    func testLocalOnly() throws {
        let json = #"{"profiles":null,"tomlProfiles":null,"jvmArgs":["-Dserver.address=127.0.0.1"],"args":[],"buildArgs":[],"skipTests":true,"localOnly":true}"#
        let e = try JSONDecoder().decode(EffectiveSettings.self, from: Data(json.utf8))
        XCTAssertEqual(e.localOnly, true)
        let data = EngineCommand.configure(key: "svc:a", settings: ServiceSettings(localOnly: false)).encoded()
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        XCTAssertEqual((obj?["settings"] as? [String: Any])?["localOnly"] as? Bool, false)
        let empty = try JSONSerialization.jsonObject(with: EngineCommand.configure(key: "svc:a", settings: ServiceSettings()).encoded()) as? [String: Any]
        XCTAssertTrue((empty?["settings"] as? [String: Any])?["localOnly"] is NSNull)
    }

    func testDecodeRunConfigVariant() throws {
        let json = """
        [{"key":"svc:orders@Local","kind":"service","name":"orders@Local","base":"orders","variant":"Local",
          "state":"stopped","message":"","ports":[],"expectedPort":8082,
          "effective":{"profiles":"local","runConfig":"Local (orders/.run/Local.run.xml)","runConfigJvmArgs":["-Xmx256m"],
                       "env":["DB_URL"],"workDir":"/w/orders","jvmArgs":["-Xmx256m"],"args":[],"buildArgs":[],"skipTests":true}},
         {"key":"svc:billing","kind":"service","name":"billing","state":"stopped","message":"","ports":[]}]
        """
        let list = try JSONDecoder().decode([Entry].self, from: Data(json.utf8))
        XCTAssertTrue(list[0].isVariant)
        XCTAssertEqual(list[0].family, "orders")
        XCTAssertEqual(list[0].shortName, "Local")
        XCTAssertEqual(list[0].displayName, "orders › Local")
        XCTAssertEqual(list[0].effective?.runConfigJvmArgs, ["-Xmx256m"])
        XCTAssertEqual(list[0].effective?.env, ["DB_URL"])
        XCTAssertFalse(list[1].isVariant)
        XCTAssertEqual(list[1].displayName, "billing")
        XCTAssertEqual(list[1].family, "billing")
    }

    func testGitEncodingAndDecoding() throws {
        let all = try JSONSerialization.jsonObject(with: EngineCommand.gitPull(keys: nil, parallel: true).encoded()) as? [String: Any]
        XCTAssertEqual(all?["cmd"] as? String, "git_pull")
        XCTAssertEqual(all?["parallel"] as? Bool, true)
        XCTAssertNil(all?["keys"])
        let one = try JSONSerialization.jsonObject(with: EngineCommand.gitFetch(keys: ["svc:a"], parallel: false).encoded()) as? [String: Any]
        XCTAssertEqual(one?["keys"] as? [String], ["svc:a"])
        XCTAssertEqual(one?["parallel"] as? Bool, false)
        let json = #"{"type":"entries","entries":[{"key":"svc:a","kind":"service","name":"a","state":"stopped","message":"","ports":[],"git":{"repo":"a","path":"/w/a","state":"pulling","message":"","branch":"main","head":"abc12345","upstream":"origin/main","ahead":0,"behind":2,"dirty":1,"summary":"main ↓2 ✎1"}}]}"#
        guard case let .entries(list) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(list[0].git?.behind, 2)
        XCTAssertTrue(list[0].git?.isBusy ?? false)
    }

    func testConfigureEncoding() throws {
        let s = ServiceSettings(profiles: "local", xms: "512M", xmx: "2048M", jvmArgs: ["-Dx=1"], skipTests: true)
        let data = EngineCommand.configure(key: "svc:a", settings: s).encoded()
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        XCTAssertEqual(obj?["cmd"] as? String, "configure")
        let settings = obj?["settings"] as? [String: Any]
        XCTAssertEqual(settings?["xmx"] as? String, "2048M")
        XCTAssertEqual(settings?["skipTests"] as? Bool, true)
        XCTAssertEqual(settings?["jvmArgs"] as? [String], ["-Dx=1"])
        let empty = try JSONSerialization.jsonObject(with: EngineCommand.configure(key: "svc:a", settings: ServiceSettings()).encoded()) as? [String: Any]
        XCTAssertTrue((empty?["settings"] as? [String: Any])?["skipTests"] is NSNull)
    }
}

final class ArgSplitterTests: XCTestCase {
    func testSplit() {
        XCTAssertEqual(ArgSplitter.split("  -Da=1   -Db='x y' \"-Dc=q\\\"z\" e\\ f "), ["-Da=1", "-Db=x y", "-Dc=q\"z", "e f"])
        XCTAssertEqual(ArgSplitter.split(""), [])
        XCTAssertEqual(ArgSplitter.split("''"), [""])
    }

    func testRoundTrip() {
        let args = ["-Da=1", "-Db=x y", "it's", "back\\slash", ""]
        XCTAssertEqual(ArgSplitter.split(ArgSplitter.join(args)), args)
    }
}

final class TestRunProtocolTests: XCTestCase {
    func testDecodeTestingStateAndSummary() throws {
        let json = """
        {"type":"entries","entries":[{"key":"svc:a","kind":"service","name":"a","state":"testing","message":"","ports":[],
          "tests":{"run":10,"failures":1,"errors":1,"skipped":1},
          "effective":{"profiles":null,"tomlProfiles":null,"jvmArgs":[],"args":[],"buildArgs":["-DskipTests"],"skipTests":true,"testArgs":[]}}]}
        """
        guard case let .entries(list) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertEqual(list[0].runState, .testing)
        XCTAssertTrue(list[0].runState.isActive)
        XCTAssertEqual(list[0].runState.label, "testuje")
        let t = try XCTUnwrap(list[0].tests)
        XCTAssertEqual(t.passed, 7)
        XCTAssertFalse(t.succeeded)
        XCTAssertEqual(t.text, "7/9 zaliczonych, 1 nieudanych, 1 błędów, 1 pominiętych")
        XCTAssertEqual(list[0].effective?.testArgs, [])
    }

    func testOlderEngineWithoutTestFields() throws {
        let json = """
        {"type":"entries","entries":[{"key":"svc:a","kind":"service","name":"a","state":"stopped","message":"","ports":[],
          "effective":{"profiles":null,"tomlProfiles":null,"jvmArgs":[],"args":[],"buildArgs":[],"skipTests":false}}]}
        """
        guard case let .entries(list) = try EngineEvent.decode(Data(json.utf8)) else { return XCTFail() }
        XCTAssertNil(list[0].tests)
        XCTAssertNil(list[0].effective?.testArgs)
    }

    func testTestCommandEncoding() {
        XCTAssertEqual(String(decoding: EngineCommand.test(key: "svc:a").encoded(), as: UTF8.self), "{\"cmd\":\"test\",\"key\":\"svc:a\"}\n")
        XCTAssertTrue(TestSummary(run: 3, skipped: 1).succeeded)
        XCTAssertEqual(TestSummary(run: 3, skipped: 1).text, "2/2 zaliczonych, 1 pominiętych")
    }
}
