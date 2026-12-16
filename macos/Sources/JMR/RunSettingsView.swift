import JMRCore
import SwiftUI

/// Per-service run options: Spring profiles, heap size, extra JVM/program arguments, skipping tests.
struct RunSettingsView: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry
    let close: () -> Void

    @State private var profiles = ""
    @State private var xms = ""
    @State private var xmx = ""
    @State private var jvmArgs = ""
    @State private var args = ""
    @State private var skipTests = true
    @State private var localOnly = true
    @State private var loaded = false

    private static let memoryPresets = ["256M", "512M", "1G", "2048M", "4G"]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Ustawienia uruchamiania: \(entry.displayName)").font(.headline)

            VStack(alignment: .leading, spacing: 6) {
                Text("Profile Springa").fontWeight(.medium)
                TextField("np. local,dev", text: $profiles)
                    .textFieldStyle(.roundedBorder)
                if let available = entry.availableProfiles, !available.isEmpty {
                    FlowRow(items: available) { p in
                        let on = selectedProfiles.contains(p)
                        Button {
                            toggleProfile(p)
                        } label: {
                            Label(p, systemImage: on ? "checkmark.circle.fill" : "circle")
                        }
                        .buttonStyle(.bordered)
                        .tint(on ? Color.accentColor : Color.secondary)
                        .controlSize(.small)
                    }
                    Text("Wykryte z application-*.yml/properties. Kolejność ma znaczenie: późniejszy profil nadpisuje wcześniejszy.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if profiles.trimmingCharacters(in: .whitespaces).isEmpty {
                    if let toml = entry.effective?.tomlProfiles {
                        Text("Puste = profile z jmr.toml: \(toml)").font(.caption).foregroundStyle(.secondary)
                    } else if let run = entry.effective?.runProfiles {
                        Text("Puste = profile z konfiguracji IntelliJ \(entry.effective?.runConfig ?? ".run"): \(run)")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }

            VStack(alignment: .leading, spacing: 6) {
                Text("Pamięć JVM").fontWeight(.medium)
                HStack(spacing: 12) {
                    memoryField("-Xms", text: $xms, placeholder: "np. 512M")
                    memoryField("-Xmx", text: $xmx, placeholder: "np. 2048M")
                    Button("512M / 2048M") {
                        xms = "512M"
                        xmx = "2048M"
                    }
                    .controlSize(.small)
                }
                if let err = memoryError {
                    Text(err).font(.caption).foregroundStyle(.red)
                }
            }

            VStack(alignment: .leading, spacing: 6) {
                Text("Dodatkowe opcje JVM").fontWeight(.medium)
                TextField("np. -Dlogging.level.root=DEBUG -agentlib:jdwp=transport=dt_socket,server=y,suspend=n,address=localhost:5005", text: $jvmArgs)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(.body, design: .monospaced))
                Text("Argumenty programu").fontWeight(.medium)
                TextField("np. --server.port=8085", text: $args)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(.body, design: .monospaced))
            }

            Toggle(isOn: $skipTests) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Pomijaj testy przy buildzie").fontWeight(.medium)
                    Text("Dodaje -DskipTests do mvn package. Wyłącz, żeby build uruchamiał testy.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .toggleStyle(.switch)

            Toggle(isOn: $localOnly) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Tylko localhost").fontWeight(.medium)
                    Text("Serwis słucha na 127.0.0.1 (-Dserver.address). Wyłącz, żeby był dostępny z innych komputerów w sieci.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .toggleStyle(.switch)

            GroupBox {
                Text(preview)
                    .font(.system(.caption, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
            } label: {
                Text("Podgląd").font(.caption)
            }

            HStack {
                Button("Przywróć domyślne") {
                    profiles = ""; xms = ""; xmx = ""; jvmArgs = ""; args = ""
                    skipTests = true
                    localOnly = true
                }
                Spacer()
                Button("Anuluj", role: .cancel) { close() }
                    .keyboardShortcut(.cancelAction)
                if entry.runState.isActive {
                    Button("Zapisz i zrestartuj") {
                        save()
                        session.restart(entry.key)
                    }
                    .disabled(memoryError != nil)
                }
                Button("Zapisz") { save() }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
                    .disabled(memoryError != nil)
            }
            Text("Zapisywane w \(session.name)/.jmr/settings.json, działają też w wersji terminalowej.")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(18)
        .frame(width: 560)
        .onAppear(perform: load)
    }

    private func memoryField(_ label: String, text: Binding<String>, placeholder: String) -> some View {
        HStack(spacing: 4) {
            Text(label).font(.system(.body, design: .monospaced))
            TextField(placeholder, text: text)
                .textFieldStyle(.roundedBorder)
                .frame(width: 90)
            Menu {
                ForEach(Self.memoryPresets, id: \.self) { v in
                    Button(v) { text.wrappedValue = v }
                }
                Divider()
                Button("brak") { text.wrappedValue = "" }
            } label: {
                Image(systemName: "chevron.down")
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .frame(width: 22)
        }
    }

    private var selectedProfiles: [String] {
        profiles.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    private func toggleProfile(_ p: String) {
        var list = selectedProfiles
        if let i = list.firstIndex(of: p) { list.remove(at: i) } else { list.append(p) }
        profiles = list.joined(separator: ",")
    }

    private static func validMemory(_ s: String) -> Bool {
        let v = s.trimmingCharacters(in: .whitespaces)
        if v.isEmpty { return true }
        return v.range(of: #"^\d+[kKmMgGtT]?$"#, options: .regularExpression) != nil
    }

    private var memoryError: String? {
        if !Self.validMemory(xms) { return "Niepoprawne -Xms (np. 512M, 1G)" }
        if !Self.validMemory(xmx) { return "Niepoprawne -Xmx (np. 2048M, 2G)" }
        return nil
    }

    private var current: ServiceSettings {
        func opt(_ s: String) -> String? {
            let t = s.trimmingCharacters(in: .whitespaces)
            return t.isEmpty ? nil : t
        }
        return ServiceSettings(
            profiles: opt(profiles),
            xms: opt(xms)?.uppercased(),
            xmx: opt(xmx)?.uppercased(),
            jvmArgs: ArgSplitter.split(jvmArgs),
            args: ArgSplitter.split(args),
            skipTests: skipTests,
            localOnly: localOnly
        )
    }

    private var preview: String {
        let s = current
        var java = ["java"]
        if localOnly { java.append("-Dserver.address=127.0.0.1") }
        if let xms = s.xms { java.append("-Xms\(xms)") }
        if let xmx = s.xmx { java.append("-Xmx\(xmx)") }
        java += (entry.effective?.runConfigJvmArgs ?? []) + s.jvmArgs
        if let p = s.profiles ?? entry.effective?.tomlProfiles ?? entry.effective?.runProfiles { java.append("-Dspring.profiles.active=\(p)") }
        java += ["-jar", "\(entry.family).jar"] + s.args
        let mvn = "mvn package" + (skipTests ? " -DskipTests" : "")
        return "\(mvn)\n\(java.joined(separator: " "))"
    }

    private func load() {
        guard !loaded else { return }
        loaded = true
        let s = entry.settings ?? ServiceSettings()
        profiles = s.profiles ?? ""
        xms = s.xms ?? ""
        xmx = s.xmx ?? ""
        jvmArgs = ArgSplitter.join(s.jvmArgs)
        args = ArgSplitter.join(s.args)
        skipTests = entry.effective?.skipTests ?? true
        localOnly = entry.effective?.localOnly ?? true
    }

    private func save() {
        session.configure(entry.key, current)
        close()
    }
}

/// Simple wrapping row of small views (macOS 13 has no built-in flow layout).
struct FlowRow<Item: Hashable, Content: View>: View {
    let items: [Item]
    @ViewBuilder let content: (Item) -> Content

    var body: some View {
        FlowLayout(spacing: 6) {
            ForEach(items, id: \.self) { content($0) }
        }
    }
}

struct FlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 500
        var x: CGFloat = 0, y: CGFloat = 0, rowHeight: CGFloat = 0
        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > 0 && x + s.width > width {
                x = 0
                y += rowHeight + spacing
                rowHeight = 0
            }
            x += s.width + spacing
            rowHeight = max(rowHeight, s.height)
        }
        return CGSize(width: width, height: y + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, rowHeight: CGFloat = 0
        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > bounds.minX && x + s.width > bounds.maxX {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            v.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(s))
            x += s.width + spacing
            rowHeight = max(rowHeight, s.height)
        }
    }
}
