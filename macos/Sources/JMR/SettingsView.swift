import JMRCore
import SwiftUI

struct SettingsView: View {
    @EnvironmentObject var model: AppModel
    @AppStorage(EngineLocator.defaultsKey) private var enginePath = ""

    var body: some View {
        Form {
            Section {
                HStack {
                    TextField("Ścieżka do jmr.sh", text: $enginePath, prompt: Text("wykrywana automatycznie"))
                        .textFieldStyle(.roundedBorder)
                        .font(.system(.body, design: .monospaced))
                    Button("Wybierz…") { model.chooseEngine() }
                }
                if let e = model.engine {
                    Text("Używany: \((e.path as NSString).abbreviatingWithTildeInPath) (\(e.source))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                Text("Aplikacja jest nakładką na silnik JMR z repozytorium (jmr.sh). Zostaw puste, żeby wykrywać automatycznie.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                HStack {
                    Spacer()
                    Button("Zastosuj") { model.refreshToolchain() }
                }
            } header: {
                Text("Silnik JMR")
            }
        }
        .formStyle(.grouped)
        .frame(width: 560)
        .padding()
    }
}
