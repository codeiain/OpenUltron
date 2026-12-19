import AppKit

enum UltronState: Equatable {
    case starting, idle, listening, thinking, speaking, muted
    case error(String)

    /// The word the server's presence endpoint and the HUD orb understand.
    var presence: String {
        switch self {
        case .starting: "starting"
        case .idle, .muted: "idle"
        case .listening: "hearing"
        case .thinking: "thinking"
        case .speaking: "speaking"
        case .error: "error"
        }
    }

    var label: String {
        switch self {
        case .starting: "Starting up…"
        case .idle: "Listening for “Ultron”"
        case .listening: "Listening…"
        case .thinking: "Thinking…"
        case .speaking: "Speaking"
        case .muted: "Mic muted"
        case .error(let why): why
        }
    }

    var color: NSColor {
        switch self {
        case .starting: .systemOrange
        case .idle: NSColor(red: 0.85, green: 0.1, blue: 0.1, alpha: 1)
        case .listening: NSColor(red: 1, green: 0.25, blue: 0.2, alpha: 1)
        case .thinking: NSColor(red: 1, green: 0.45, blue: 0.1, alpha: 1)
        case .speaking: NSColor(red: 1, green: 0.15, blue: 0.3, alpha: 1)
        case .muted: .systemGray
        case .error: .systemYellow
        }
    }

    var active: Bool { [.listening, .thinking, .speaking].contains(self) }
}
