import AppKit
import JMRCore
import SwiftUI

extension RunState {
    var color: Color {
        switch self {
        case .running: return .green
        case .starting, .stopping: return .yellow
        case .building: return .cyan
        case .testing: return .purple
        case .failed: return .red
        case .stopped: return .secondary
        }
    }

    var symbol: String {
        switch self {
        case .running: return "circle.fill"
        case .starting: return "circle.lefthalf.filled"
        case .stopping: return "circle.righthalf.filled"
        case .building: return "hammer.fill"
        case .testing: return "testtube.2"
        case .failed: return "xmark.circle.fill"
        case .stopped: return "circle"
        }
    }
}

extension Entry {
    var statusSymbol: String {
        if kind == .library {
            if libraryInstalled { return "shippingbox.fill" }
            if runState == .stopped { return "shippingbox" }
        }
        if kind == .system { return "gearshape" }
        if runsElsewhere { return "circle.dashed.inset.filled" }
        return runState.symbol
    }

    var statusColor: Color {
        if libraryInstalled { return .green }
        if runsElsewhere { return .pink }
        return runState.color
    }

    var portLabel: String? {
        if let p = port { return ":\(p)" }
        if runsElsewhere, let p = external?.ports.first { return ":\(p)" }
        if let p = expectedPort { return ":\(p)" }
        return nil
    }
}

func revealInFinder(_ path: String?) {
    guard let path else { return }
    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
}

func openURL(_ s: String) {
    if let url = URL(string: s) { NSWorkspace.shared.open(url) }
}

func copyToPasteboard(_ s: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(s, forType: .string)
}
