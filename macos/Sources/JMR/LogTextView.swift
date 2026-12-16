import AppKit
import SwiftUI

/// Read-only NSTextView: fast for long logs, native selection + ⌘C, ⌘A, ⌘F (find bar), no line wrapping.
struct LogTextView: NSViewRepresentable {
    let store: LogStore
    let key: String
    let revision: Int

    final class Coordinator {
        var key: String?
        var generation = -1
        var shown = 0
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .noBorder
        guard let tv = scroll.documentView as? NSTextView else { return scroll }
        tv.isEditable = false
        tv.isSelectable = true
        tv.isRichText = false
        tv.usesFindBar = true
        tv.isIncrementalSearchingEnabled = true
        tv.allowsUndo = false
        tv.drawsBackground = true
        tv.backgroundColor = .textBackgroundColor
        tv.textContainerInset = NSSize(width: 8, height: 8)
        tv.font = LogStyle.font
        tv.isHorizontallyResizable = true
        tv.isVerticallyResizable = true
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.autoresizingMask = [.width]
        tv.textContainer?.widthTracksTextView = false
        tv.textContainer?.containerSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.layoutManager?.allowsNonContiguousLayout = true
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let tv = scroll.documentView as? NSTextView, let storage = tv.textStorage else { return }
        let c = context.coordinator
        let lines = store.lines
        if c.key != key || c.generation != store.generation || lines.count < c.shown {
            storage.setAttributedString(LogStyle.render(lines[...]))
            c.key = key
            c.generation = store.generation
            c.shown = lines.count
            tv.scrollToEndOfDocument(nil)
            return
        }
        guard lines.count > c.shown else { return }
        let atBottom = isAtBottom(scroll)
        storage.append(LogStyle.render(lines[c.shown...]))
        c.shown = lines.count
        if atBottom { tv.scrollToEndOfDocument(nil) }
    }

    private func isAtBottom(_ scroll: NSScrollView) -> Bool {
        guard let doc = scroll.documentView else { return true }
        let visible = scroll.contentView.documentVisibleRect
        return visible.maxY >= doc.bounds.height - 40
    }
}

enum LogStyle {
    static let font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
    static let bold = NSFont.monospacedSystemFont(ofSize: 12, weight: .semibold)

    static func color(for line: Substring) -> NSColor {
        if line.contains("✗") || line.contains(" ERROR ") || line.hasPrefix("[ERROR]") || line.contains("Exception") || line.hasPrefix("\tat ") || line.hasPrefix("    at ") {
            return .systemRed
        }
        if line.contains("⚠") || line.contains(" WARN ") || line.hasPrefix("[WARNING]") {
            return .systemOrange
        }
        if line.contains("✓") || line.contains("BUILD SUCCESS") || line.contains("Started ") {
            return .systemGreen
        }
        if line.hasPrefix("[jmr]") || line.hasPrefix("[app]") {
            return .systemTeal
        }
        return .labelColor
    }

    static func render(_ lines: ArraySlice<String>) -> NSAttributedString {
        let out = NSMutableAttributedString()
        out.beginEditing()
        for line in lines {
            let sub = Substring(line)
            let isJmr = sub.hasPrefix("[jmr]") || sub.hasPrefix("[app]")
            out.append(NSAttributedString(string: line + "\n", attributes: [
                .font: isJmr ? bold : font,
                .foregroundColor: color(for: sub),
            ]))
        }
        out.endEditing()
        return out
    }
}
