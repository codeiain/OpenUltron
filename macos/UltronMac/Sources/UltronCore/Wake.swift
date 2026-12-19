import Foundation

/// Finds the wake word in what the recogniser heard. Same variants as the
/// Windows app's `_ULTRON` pattern (speech engines mishear "Ultron" a lot).
public enum Wake {
    static let variants =
        "ultron|ultrons|iron ?tron|iron throne|ultran|ultrin|altron|alltron|all tron"
        + "|ul tron|ultra on|ultraon|old ron|ultrón"
    static let pattern = try! NSRegularExpression(
        pattern: "\\b(?:" + variants + ")\\b[\\W_]*", options: [.caseInsensitive])

    /// `heard`: the wake word is in `text`. `question`: whatever follows it.
    public static func split(_ text: String) -> (heard: Bool, question: String) {
        let ns = text as NSString
        guard let m = pattern.firstMatch(in: text, range: NSRange(location: 0, length: ns.length))
        else { return (false, "") }
        let rest = ns.substring(from: m.range.location + m.range.length)
        return (true, rest.trimmingCharacters(in: .whitespacesAndNewlines))
    }
}
