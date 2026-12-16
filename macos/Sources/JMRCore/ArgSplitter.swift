import Foundation

public enum ArgSplitter {
    /// Shell-like split: spaces separate, quotes group, backslash escapes.
    public static func split(_ text: String) -> [String] {
        var out: [String] = []
        var cur = ""
        var quote: Character?
        var escape = false
        var has = false
        for ch in text {
            if escape { cur.append(ch); escape = false; has = true; continue }
            if ch == "\\" && quote != "'" { escape = true; continue }
            if let q = quote {
                if ch == q { quote = nil } else { cur.append(ch) }
                continue
            }
            if ch == "\"" || ch == "'" { quote = ch; has = true; continue }
            if ch == " " || ch == "\t" || ch == "\n" {
                if has { out.append(cur); cur = ""; has = false }
                continue
            }
            cur.append(ch)
            has = true
        }
        if has { out.append(cur) }
        return out
    }

    public static func join(_ args: [String]) -> String {
        args.map { a in
            if a.isEmpty { return "''" }
            if a.contains(where: { $0 == " " || $0 == "\"" || $0 == "'" || $0 == "\\" }) {
                return "'" + a.replacingOccurrences(of: "'", with: "'\\''") + "'"
            }
            return a
        }.joined(separator: " ")
    }
}
