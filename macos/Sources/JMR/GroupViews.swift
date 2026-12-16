import JMRCore
import SwiftUI

extension ServiceGroup {
    var statusSymbol: String {
        if failed > 0 { return "xmark.circle.fill" }
        if allRunning { return "circle.grid.2x2.fill" }
        if isActive { return "circle.grid.2x2" }
        return "square.grid.2x2"
    }

    var statusColor: Color {
        if failed > 0 { return .red }
        if allRunning { return .green }
        if isActive { return .yellow }
        return .secondary
    }

    var summary: String {
        if services.isEmpty { return "pusta" }
        var parts = ["działa \(running) z \(available)"]
        if external > 0 { parts.append("\(external) poza JMR") }
        if !missing.isEmpty { parts.append("brak: \(missing.joined(separator: ", "))") }
        return parts.joined(separator: " · ")
    }
}

struct GroupsSection: View {
    @ObservedObject var session: WorkspaceSession

    var body: some View {
        Section {
            ForEach(session.groups) { g in
                GroupRow(session: session, group: g).tag(g.key)
            }
            if session.groups.isEmpty {
                Button {
                    session.newGroup()
                } label: {
                    Label("Nowa grupa…", systemImage: "plus.square.on.square")
                        .foregroundStyle(.secondary)
                }
                .buttonStyle(.borderless)
                .help("Zgrupuj serwisy, żeby uruchamiać je razem jednym kliknięciem")
            }
        } header: {
            HStack {
                Text(session.groups.isEmpty ? "Grupy" : "Grupy (\(session.groups.count))")
                Spacer()
                Button {
                    session.newGroup()
                } label: {
                    Image(systemName: "plus")
                }
                .buttonStyle(.borderless)
                .help("Nowa grupa serwisów")
            }
        }
    }
}

struct GroupRow: View {
    @ObservedObject var session: WorkspaceSession
    let group: ServiceGroup
    @State private var hover = false

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: group.statusSymbol)
                .foregroundStyle(group.statusColor)
                .frame(width: 16)
            VStack(alignment: .leading, spacing: 1) {
                Text(group.name)
                    .fontWeight(group.allRunning ? .semibold : .regular)
                    .lineLimit(1)
                Text(group.services.isEmpty ? "pusta" : group.services.map(session.displayName).joined(separator: ", "))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            if !group.missing.isEmpty {
                Image(systemName: "questionmark.circle")
                    .foregroundStyle(.orange)
                    .help("Nie ma w tym katalogu: \(group.missing.joined(separator: ", "))")
            }
            Text(group.progress)
                .font(.system(.body, design: .monospaced))
                .foregroundStyle(group.running > 0 ? Color.green : Color.secondary)
            Button {
                session.toggleGroup(group)
            } label: {
                Image(systemName: group.isActive ? "stop.fill" : "play.fill")
                    .foregroundStyle(group.isActive ? Color.red : Color.accentColor)
            }
            .buttonStyle(.borderless)
            .opacity(hover || group.isActive ? 1 : 0.5)
            .disabled(group.available == 0)
            .help(group.isActive ? "Zatrzymaj grupę" : "Uruchom całą grupę (z buildem)")
        }
        .padding(.vertical, 2)
        .onHover { hover = $0 }
        .contextMenu { GroupMenu(session: session, group: group) }
    }
}

struct GroupMenu: View {
    @ObservedObject var session: WorkspaceSession
    let group: ServiceGroup

    var body: some View {
        Button("Uruchom grupę") { session.startGroup(group) }
            .disabled(group.available == 0)
        Button("Uruchom grupę bez buildu") { session.startGroup(group, build: false) }
            .disabled(group.available == 0)
        Button("Uruchom tylko tę grupę (zatrzymaj resztę)") { session.startGroup(group, exclusive: true) }
            .disabled(group.available == 0)
        Button("Zatrzymaj grupę") { session.stopGroup(group) }
            .disabled(!group.isActive)
        Button("Restartuj grupę") { session.restartGroup(group) }
            .disabled(group.available == 0)
        Divider()
        Button("Edytuj grupę…") { session.editGroup(group) }
        Button("Usuń grupę", role: .destructive) { session.deleteGroup(group) }
    }
}

/// Context submenu on a service: toggle membership in each group or create a new group with it.
struct ServiceGroupsMenu: View {
    @ObservedObject var session: WorkspaceSession
    let entry: Entry

    var body: some View {
        Menu("Grupy") {
            ForEach(session.groups) { g in
                Toggle(g.name, isOn: Binding(
                    get: { entry.groups?.contains(g.name) ?? false },
                    set: { session.setMembership(entry, group: g.name, member: $0) }
                ))
            }
            if !session.groups.isEmpty { Divider() }
            Button("Nowa grupa z \(entry.displayName)…") { session.newGroup(with: [entry.name]) }
        }
    }
}

struct GroupDetailView: View {
    @ObservedObject var session: WorkspaceSession
    let group: ServiceGroup

    var body: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Image(systemName: group.statusSymbol).foregroundStyle(group.statusColor)
                    Text(group.name).font(.title2.bold()).textSelection(.enabled)
                    Text(group.summary).foregroundStyle(.secondary).lineLimit(1)
                    Spacer()
                    actions
                }
                Text("Grupa zapisana w .jmr/settings.json. Kliknij dwukrotnie serwis, żeby zobaczyć jego log.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            Divider()
            if group.services.isEmpty {
                VStack(spacing: 10) {
                    Text("Grupa jest pusta").foregroundStyle(.secondary)
                    Button("Dodaj serwisy…") { session.editGroup(group) }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List {
                    ForEach(session.members(of: group)) { e in
                        ServiceRow(session: session, entry: e)
                            .contentShape(Rectangle())
                            .onTapGesture(count: 2) { session.selection = e.key }
                    }
                    ForEach(group.missing, id: \.self) { name in
                        Label("\(name): nie ma takiego serwisu w tym katalogu", systemImage: "questionmark.circle")
                            .foregroundStyle(.orange)
                    }
                }
                .listStyle(.inset)
            }
        }
    }

    @ViewBuilder
    private var actions: some View {
        HStack(spacing: 6) {
            Button { session.editGroup(group) } label: { Label("Edytuj", systemImage: "pencil") }
            if group.isActive {
                Button { session.stopGroup(group) } label: { Label("Stop", systemImage: "stop.fill") }
                    .tint(.red)
                Button { session.restartGroup(group) } label: { Label("Restart", systemImage: "arrow.clockwise") }
            }
            if !group.allRunning {
                Button { session.startGroup(group) } label: { Label("Uruchom grupę", systemImage: "play.fill") }
                    .buttonStyle(.borderedProminent)
                    .help("Build (z dobudowaniem brakujących bibliotek) i start wszystkich serwisów grupy")
                    .disabled(group.available == 0)
            }
            Button { session.startGroup(group, exclusive: true) } label: { Label("Tylko ta grupa", systemImage: "scope") }
                .help("Zatrzymaj serwisy spoza grupy i uruchom grupę")
                .disabled(group.available == 0)
        }
        .controlSize(.regular)
    }
}

struct GroupEditorView: View {
    @ObservedObject var session: WorkspaceSession
    @State var draft: GroupDraft
    @Environment(\.dismiss) private var dismiss

    private var trimmed: String { draft.name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var duplicate: Bool {
        trimmed != draft.oldName && session.groups.contains { $0.name == trimmed }
    }
    private var extra: [String] {
        draft.members.filter { m in !session.services.contains { $0.name == m } }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(draft.oldName == nil ? "Nowa grupa serwisów" : "Grupa \(draft.oldName ?? "")")
                .font(.headline)
            TextField("Nazwa, np. e2e zamówień", text: $draft.name)
                .textFieldStyle(.roundedBorder)
            if duplicate {
                Text("Grupa o tej nazwie już istnieje").font(.caption).foregroundStyle(.red)
            }
            HStack {
                Text("Serwisy (\(draft.members.count))").font(.subheadline.bold())
                Spacer()
                Button("Wszystkie") { draft.members = session.services.map(\.name) }
                    .buttonStyle(.link)
                Button("Żaden") { draft.members = [] }
                    .buttonStyle(.link)
            }
            List {
                ForEach(session.services) { e in
                    Toggle(isOn: binding(e.name)) {
                        HStack {
                            Text(e.displayName)
                            Spacer()
                            if let p = e.portLabel { Text(p).foregroundStyle(.secondary).font(.caption.monospaced()) }
                        }
                    }
                }
                ForEach(extra, id: \.self) { name in
                    Toggle(isOn: binding(name)) {
                        Text("\(name) (brak w katalogu)").foregroundStyle(.orange)
                    }
                }
            }
            .frame(minHeight: 220)
            HStack {
                if let old = draft.oldName, let g = session.groups.first(where: { $0.name == old }) {
                    Button("Usuń grupę", role: .destructive) {
                        session.deleteGroup(g)
                        dismiss()
                    }
                }
                Spacer()
                Button("Anuluj", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Zapisz") {
                    session.saveGroup(draft)
                    dismiss()
                }
                .keyboardShortcut(.defaultAction)
                .disabled(trimmed.isEmpty || duplicate)
            }
        }
        .padding(20)
        .frame(width: 440, height: 480)
    }

    private func binding(_ name: String) -> Binding<Bool> {
        Binding(
            get: { draft.members.contains(name) },
            set: { on in
                if on, !draft.members.contains(name) { draft.members.append(name) }
                if !on { draft.members.removeAll { $0 == name } }
            }
        )
    }
}
