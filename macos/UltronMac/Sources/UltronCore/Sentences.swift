import Foundation

/// Cuts streamed reply text into whole sentences so speech can start early.
public struct SentenceSplitter {
    private var pending = ""
    public init() {}

    /// Adds a chunk; returns every sentence it completed.
    public mutating func push(_ chunk: String) -> [String] {
        pending += chunk
        var out: [String] = []
        let ends: Set<Character> = [".", "!", "?", "…", "।"]
        while let i = pending.indices.first(where: { idx in
            ends.contains(pending[idx])
                && pending.index(after: idx) < pending.endIndex
                && pending[pending.index(after: idx)].isWhitespace
        }) {
            let sentence = pending[...i].trimmingCharacters(in: .whitespacesAndNewlines)
            if !sentence.isEmpty { out.append(sentence) }
            pending = String(pending[pending.index(after: i)...])
        }
        return out
    }

    /// What's left at the end of the stream, if anything.
    public mutating func flush() -> String? {
        let rest = pending.trimmingCharacters(in: .whitespacesAndNewlines)
        pending = ""
        return rest.isEmpty ? nil : rest
    }
}
