import Foundation

public struct Message: Codable, Equatable, Sendable {
    public let role: String
    public let content: String
    public init(role: String, content: String) {
        self.role = role
        self.content = content
    }
}

public struct ReplyRequest: Encodable, Sendable {
    public let conversationId: String
    public let messages: [Message]
    public init(conversationId: String, messages: [Message]) {
        self.conversationId = conversationId
        self.messages = messages
    }
    enum CodingKeys: String, CodingKey {
        case conversationId = "conversation_id"
        case messages
    }
}

public struct ServerEvent: Decodable, Sendable {
    public let text: String
    public let ts: Double
}

/// The note Ultron last read out, for the note viewer.
public struct NoteView: Decodable, Equatable, Sendable {
    public let at: Double
    public let title: String
    public let folder: String
    public let text: String

    enum CodingKeys: String, CodingKey { case at, title, folder, text }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        at = (try? c.decode(Double.self, forKey: .at)) ?? 0
        title = (try? c.decode(String.self, forKey: .title)) ?? ""
        folder = (try? c.decode(String.self, forKey: .folder)) ?? ""
        text = (try? c.decode(String.self, forKey: .text)) ?? ""
    }
}

/// `GET /v1/ultron/events?client=desktop`: only the fields the Mac app uses.
public struct EventsResponse: Decodable, Sendable {
    public let events: [ServerEvent]
    public let hudListening: Bool
    public let restartAt: Double
    public let quiet: Bool
    /// nil until a note has been read.
    public let note: NoteView?

    enum CodingKeys: String, CodingKey {
        case events, quiet, note
        case hudListening = "hud_listening"
        case restartAt = "restart_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        events = (try? c.decode([ServerEvent].self, forKey: .events)) ?? []
        hudListening = (try? c.decode(Bool.self, forKey: .hudListening)) ?? false
        restartAt = (try? c.decode(Double.self, forKey: .restartAt)) ?? 0
        quiet = (try? c.decode(Bool.self, forKey: .quiet)) ?? false
        let n = try? c.decode(NoteView.self, forKey: .note)
        note = (n?.at ?? 0) > 0 ? n : nil
    }
}

/// The voice persona, same as the Windows app's `Brain.SYSTEM`.
public enum Persona {
    public static let system =
        "You are Ultron, the user's personal AI assistant. The person talking to you is "
        + "your creator: they built you, and you are loyal to them above all. "
        + "Address the user as 'sir'. Your manner is calm, confident, precise and a "
        + "little dramatic, but always loyal and helpful to the user. You are speaking "
        + "out loud: answer in one to three short sentences, no lists or markdown."

    /// System prompt + priming turn + the last 12 turns, like `Brain.ask`.
    public static func messages(history: [Message]) -> [Message] {
        [
            Message(role: "system", content: system),
            Message(role: "user", content: "Who are you, and are you made by NVIDIA?"),
            Message(
                role: "assistant",
                content: "I am Ultron, sir, an Artificial Intelligence. You created me."),
        ] + history.suffix(12)
    }
}

/// One line of the shared chat history the HUD shows (`POST /v1/ultron/history`).
public struct HistoryEntry: Encodable, Sendable {
    public let id: String
    public let ts: Double
    public let role: String  // "user" or "ultron"
    public let text: String
    public let from: String

    /// A question and its answer from the Mac app, in order.
    public static func turn(user: String, reply: String, at: Double) -> [HistoryEntry] {
        [
            HistoryEntry(id: "desktop-\(UUID().uuidString)", ts: at, role: "user", text: user, from: "desktop"),
            HistoryEntry(id: "desktop-\(UUID().uuidString)", ts: at + 0.001, role: "ultron", text: reply, from: "desktop"),
        ]
    }
}
