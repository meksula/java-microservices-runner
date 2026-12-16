import AppKit
import SwiftUI

@main
struct JMRApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel.shared

    var body: some Scene {
        Window("JMR · Java Microservices Runner", id: "main") {
            RootView()
                .environmentObject(model)
                .frame(minWidth: 900, minHeight: 560)
        }
        .defaultSize(width: 1280, height: 800)
        .commands { JMRCommands(model: model) }

        Settings {
            SettingsView()
                .environmentObject(model)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        AppModel.shared.bootstrap()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let session = AppModel.shared.session, session.isEngineRunning else { return .terminateNow }
        session.shutdown {
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

struct JMRCommands: Commands {
    @ObservedObject var model: AppModel

    var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("Otwórz katalog z projektami…") { model.chooseFolder() }
                .keyboardShortcut("o")
            Menu("Ostatnie katalogi") {
                ForEach(model.recentFolders, id: \.self) { path in
                    Button(path) { model.open(folder: path) }
                }
            }
            .disabled(model.recentFolders.isEmpty)
            Button("Zamknij katalog") { model.closeWorkspace() }
                .disabled(model.session == nil)
        }
        CommandMenu("Serwisy") {
            let entry = model.session?.selectedEntry
            let service = entry?.kind == .service ? entry : nil
            Button("Start") { model.withSelection { $0.start($1.key, build: true) } }
                .keyboardShortcut("r")
                .disabled(service == nil)
            Button("Start bez buildu") { model.withSelection { $0.start($1.key, build: false) } }
                .keyboardShortcut("r", modifiers: [.command, .option])
                .disabled(service == nil)
            Button("Stop") { model.withSelection { $0.stop($1.key) } }
                .keyboardShortcut(".")
                .disabled(service == nil)
            Button("Restart") { model.withSelection { $0.restart($1.key) } }
                .keyboardShortcut("r", modifiers: [.command, .shift])
                .disabled(service == nil)
            Button("Przebuduj i uruchom ponownie") { model.withSelection { $0.rebuild($1.key) } }
                .keyboardShortcut("r", modifiers: [.command, .shift, .option])
                .disabled(service == nil)
            Button(entry?.kind == .library ? "Zainstaluj bibliotekę (mvn install)" : "Build") { model.withSelection { $0.build($1.key) } }
                .keyboardShortcut("b")
                .disabled(entry == nil || entry?.kind == .system)
            Button("Uruchom testy") { model.withSelection { $0.test($1.key) } }
                .keyboardShortcut("u")
                .disabled(service == nil || service?.runState.isActive == true)
            Divider()
            Button("Uruchom wszystkie") { model.session?.startAll() }
                .keyboardShortcut("r", modifiers: [.command, .control])
                .disabled(model.session == nil)
            Button("Zatrzymaj wszystkie") { model.session?.stopAll() }
                .keyboardShortcut(".", modifiers: [.command, .shift])
                .disabled(model.session == nil)
            Divider()
            Button("Kopiuj cały log") { model.withSelection { $0.copyLog($1.key) } }
                .keyboardShortcut("c", modifiers: [.command, .shift])
                .disabled(entry == nil)
            Button("Wyczyść log") { model.withSelection { $0.clearLog($1.key) } }
                .keyboardShortcut("k")
                .disabled(entry == nil)
        }
        CommandMenu("Grupy") {
            let groups = model.session?.groups ?? []
            ForEach(Array(groups.prefix(9).enumerated()), id: \.element.id) { i, g in
                Button("\(g.isActive ? "Zatrzymaj" : "Uruchom") \(g.name)") { model.session?.toggleGroup(g) }
                    .keyboardShortcut(KeyEquivalent(Character("\(i + 1)")), modifiers: [.command, .option])
            }
            ForEach(Array(groups.dropFirst(9))) { g in
                Button("\(g.isActive ? "Zatrzymaj" : "Uruchom") \(g.name)") { model.session?.toggleGroup(g) }
            }
            if !groups.isEmpty { Divider() }
            Button("Nowa grupa…") { model.session?.newGroup() }
                .keyboardShortcut("g", modifiers: [.command, .shift])
                .disabled(model.session == nil)
            Button("Dodaj wybrany serwis do nowej grupy…") {
                model.withSelection { s, e in s.newGroup(with: [e.name]) }
            }
            .disabled(model.session?.selectedEntry?.kind != .service)
            if let g = model.session?.selectedGroup {
                Button("Uruchom tylko \(g.name) (zatrzymaj resztę)") { model.session?.startGroup(g, exclusive: true) }
                Button("Edytuj \(g.name)…") { model.session?.editGroup(g) }
            }
        }
        CommandMenu("Git") {
            let hasGit = model.session?.hasGit ?? false
            Button("Fetch wszystkie repozytoria") { model.session?.gitFetch() }
                .keyboardShortcut("f", modifiers: [.command, .shift])
                .disabled(!hasGit)
            Button("Pull wszystkie repozytoria") { model.session?.gitPull() }
                .keyboardShortcut("p", modifiers: [.command, .shift])
                .disabled(!hasGit)
            Divider()
            Button("Fetch repozytorium wybranej pozycji") { model.withSelection { $0.gitFetch([$1.key]) } }
                .disabled(model.session?.selectedEntry?.git == nil)
            Button("Pull repozytorium wybranej pozycji") { model.withSelection { $0.gitPull([$1.key]) } }
                .disabled(model.session?.selectedEntry?.git == nil)
            Divider()
            Button("Odśwież stan gita") { model.session?.gitRefresh() }
                .disabled(!hasGit)
        }
    }
}
