import JMRCore
import SwiftUI
import UniformTypeIdentifiers

struct RootView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Group {
            if let session = model.session {
                WorkspaceView(session: session)
                    .id(session.directory)
            } else {
                WelcomeView()
            }
        }
        .onDrop(of: [.fileURL], isTargeted: nil) { providers in
            guard let provider = providers.first else { return false }
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                guard let url, url.isFileURL else { return }
                DispatchQueue.main.async { model.open(folder: url.path) }
            }
            return true
        }
    }
}

struct WelcomeView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("JMR")
                        .font(.system(size: 44, weight: .bold, design: .rounded))
                    Text("Java Microservices Runner")
                        .font(.title3)
                        .foregroundStyle(.secondary)
                    Text("Uruchamia mikroserwisy z katalogu bez IDE. Sam dobiera JDK z pom.xml i dobudowuje brakujące biblioteki z gita.")
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Button {
                    model.chooseFolder()
                } label: {
                    Label("Wybierz katalog z projektami…", systemImage: "folder.badge.plus")
                        .frame(maxWidth: .infinity)
                }
                .controlSize(.large)
                .buttonStyle(.borderedProminent)
                .disabled(!model.environmentReady)

                if !model.recentFolders.isEmpty {
                    Text("Ostatnie katalogi").font(.headline)
                    VStack(spacing: 4) {
                        ForEach(model.recentFolders, id: \.self) { path in
                            RecentFolderRow(path: path)
                        }
                    }
                }
                Text("Możesz też przeciągnąć katalog na to okno.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
            }
            .padding(28)
            .frame(width: 380)

            Divider()

            ScrollView {
                EnvironmentView()
                    .padding(28)
            }
            .frame(maxWidth: .infinity)
        }
    }
}

struct RecentFolderRow: View {
    @EnvironmentObject var model: AppModel
    let path: String
    @State private var hover = false

    var body: some View {
        HStack {
            Image(systemName: "folder")
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 1) {
                Text((path as NSString).lastPathComponent).fontWeight(.medium)
                Text((path as NSString).abbreviatingWithTildeInPath)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer()
            if hover {
                Button {
                    model.removeRecent(path)
                } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .help("Usuń z listy")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(RoundedRectangle(cornerRadius: 7).fill(hover ? Color.primary.opacity(0.07) : Color.clear))
        .contentShape(Rectangle())
        .onHover { hover = $0 }
        .onTapGesture { model.open(folder: path) }
        .disabled(!model.environmentReady)
    }
}
