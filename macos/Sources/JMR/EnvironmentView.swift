import JMRCore
import SwiftUI

/// Detected JDKs, Maven and the engine. With a workspace open it also shows which JDK each project gets.
struct EnvironmentView: View {
    @EnvironmentObject var model: AppModel
    var session: WorkspaceSession?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Text("Środowisko").font(.title2.bold())
                Spacer()
                if model.toolchainLoading || !model.environmentReady {
                    ProgressView().controlSize(.small)
                }
                Button {
                    model.refreshToolchain()
                } label: {
                    Label("Odśwież", systemImage: "arrow.clockwise")
                }
                .disabled(model.toolchainLoading || !model.environmentReady)
            }

            if !model.environmentReady {
                Text("Wczytuję środowisko powłoki (PATH, JAVA_HOME)…").foregroundStyle(.secondary)
            } else if model.toolchainLoading && model.toolchain == nil {
                Text("Wykrywam JDK i Mavena… Przy pierwszym uruchomieniu JMR instaluje swoje zależności Pythona, to może chwilę potrwać.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let err = model.toolchainError {
                VStack(alignment: .leading, spacing: 8) {
                    Label("Problem z silnikiem JMR", systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                        .font(.headline)
                    Text(err)
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    Button("Wskaż jmr.sh…") { model.chooseEngine() }
                }
                .padding(12)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.orange.opacity(0.1)))
            }

            if let info = model.toolchain {
                section("Java (JDK)", count: info.javas.count) {
                    if info.javas.isEmpty {
                        missing("Nie znaleziono żadnego JDK. Zainstaluj np. brew install openjdk@21 albo przez SDKMAN.")
                    }
                    ForEach(info.javas, id: \.home) { j in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text("\(j.major)")
                                .font(.system(.title3, design: .rounded).bold())
                                .frame(width: 34, alignment: .trailing)
                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 6) {
                                    Text(j.version).fontWeight(.medium)
                                    Tag(text: j.source)
                                }
                                PathText(path: j.home)
                            }
                            Spacer()
                        }
                    }
                }
                section("Maven", count: nil) {
                    if let m = info.maven {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Image(systemName: "shippingbox").frame(width: 34, alignment: .trailing)
                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 6) {
                                    Text(m.version.map { "Maven \($0)" } ?? "Maven").fontWeight(.medium)
                                    Tag(text: m.source)
                                }
                                PathText(path: m.command.joined(separator: " "))
                            }
                        }
                    } else {
                        missing("Nie znaleziono Mavena: brew install maven albo ustaw [maven] home w jmr.toml. Projekty z mvnw działają i bez tego.")
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Image(systemName: "externaldrive").frame(width: 34, alignment: .trailing)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Lokalne repozytorium").fontWeight(.medium)
                            PathText(path: info.localRepo)
                        }
                    }
                }
            }

            if let s = session, s.hello != nil {
                ProjectsJavaView(session: s)
            }

            if let engine = model.engine {
                section("Silnik JMR", count: nil) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(model.toolchain.map { "JMR \($0.jmr) · Python \($0.python)" } ?? "JMR")
                                .fontWeight(.medium)
                            Tag(text: engine.source)
                        }
                        PathText(path: engine.path)
                    }
                }
            }
        }
        .frame(maxWidth: 720, alignment: .leading)
    }

    @ViewBuilder
    private func section<Content: View>(_ title: String, count: Int?, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Text(title).font(.headline)
                if let count { Text("\(count)").foregroundStyle(.secondary) }
            }
            content()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.04)))
    }

    private func missing(_ text: String) -> some View {
        Label(text, systemImage: "xmark.octagon").foregroundStyle(.red)
            .fixedSize(horizontal: false, vertical: true)
    }
}

struct ProjectsJavaView: View {
    @ObservedObject var session: WorkspaceSession

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Projekty w \(session.name)").font(.headline)
            Text("Wersja Javy z pom.xml i JDK, którego JMR użyje")
                .font(.caption).foregroundStyle(.secondary)
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 6) {
                ForEach(session.entries.filter { $0.kind != .system }) { e in
                    GridRow {
                        Image(systemName: e.kind == .service ? "server.rack" : "shippingbox")
                            .foregroundStyle(.secondary)
                        Text(e.name).fontWeight(.medium)
                        Text(e.java.map { "Java \($0)" } ?? "Java ?")
                            .monospacedDigit()
                        jdk(for: e)
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.04)))
    }

    @ViewBuilder
    private func jdk(for e: Entry) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            if let home = e.javaHome {
                PathText(path: home)
            }
            if let warn = e.javaWarning {
                Text(warn).font(.caption).foregroundStyle(e.javaHome == nil ? Color.red : Color.orange)
            }
        }
    }
}

struct Tag: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.caption2.weight(.medium))
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(Capsule().fill(Color.accentColor.opacity(0.15)))
            .foregroundStyle(Color.accentColor)
    }
}

struct PathText: View {
    let path: String

    var body: some View {
        Text((path as NSString).abbreviatingWithTildeInPath)
            .font(.system(.caption, design: .monospaced))
            .foregroundStyle(.secondary)
            .textSelection(.enabled)
            .lineLimit(1)
            .truncationMode(.middle)
    }
}
