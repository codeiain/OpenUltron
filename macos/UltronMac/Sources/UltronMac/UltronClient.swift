import Foundation
import UltronCore

/// Talks to Ultron's server on this Mac (no Origin header: a local app, not a page).
struct UltronClient {
    let base: URL

    private func post(_ path: String, json: Data, timeout: TimeInterval) -> URLRequest {
        var req = URLRequest(url: base.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = json
        req.timeoutInterval = timeout
        return req
    }

    /// The answer as it streams, in small text chunks.
    func reply(_ messages: [Message]) -> AsyncThrowingStream<String, Error> {
        AsyncThrowingStream { cont in
            let task = Task {
                do {
                    let body = try JSONEncoder().encode(
                        ReplyRequest(conversationId: "desktop", messages: messages))
                    let (bytes, resp) = try await URLSession.shared.bytes(
                        for: post("v1/ultron/reply/stream", json: body, timeout: 180))
                    guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
                        throw URLError(.badServerResponse)
                    }
                    var buf = Data()
                    for try await byte in bytes {
                        buf.append(byte)
                        // Emit at word ends, once the bytes form whole UTF-8 characters.
                        let boundary = byte == 0x20 || byte == 0x0A || (byte < 0x80 && buf.count > 48)
                        if boundary, let s = String(data: buf, encoding: .utf8) {
                            cont.yield(s)
                            buf.removeAll()
                        }
                    }
                    if let s = String(data: buf, encoding: .utf8), !s.isEmpty { cont.yield(s) }
                    cont.finish()
                } catch {
                    cont.finish(throwing: error)
                }
            }
            cont.onTermination = { _ in task.cancel() }
        }
    }

    /// Ultron's own voice for one sentence, as WAV.
    func speak(_ text: String) async throws -> Data {
        let body = try JSONSerialization.data(withJSONObject: ["text": String(text.prefix(1500))])
        let (data, resp) = try await URLSession.shared.data(
            for: post("v1/ultron/speak", json: body, timeout: 30))
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        return data
    }

    func presence(_ state: String) {
        guard let body = try? JSONSerialization.data(withJSONObject: ["state": state]) else { return }
        URLSession.shared.dataTask(with: post("v1/ultron/presence", json: body, timeout: 3)).resume()
    }

    /// Quiet mode for everything that speaks (the HUD reads it from events).
    func quiet(_ on: Bool) {
        var req = URLRequest(url: base.appendingPathComponent("v1/ultron/quiet"))
        req.url = URL(string: req.url!.absoluteString + "?on=\(on)")
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        URLSession.shared.dataTask(with: req).resume()
    }

    /// Save one exchange to the shared history, so the HUD's chat shows it too.
    func logTurn(user: String, reply: String) {
        let entries = HistoryEntry.turn(user: user, reply: reply, at: Date().timeIntervalSince1970)
        guard let body = try? JSONEncoder().encode(["entries": entries]) else { return }
        URLSession.shared.dataTask(with: post("v1/ultron/history", json: body, timeout: 5)).resume()
    }

    func events() async throws -> EventsResponse {
        var c = URLComponents(
            url: base.appendingPathComponent("v1/ultron/events"), resolvingAgainstBaseURL: false)!
        c.queryItems = [URLQueryItem(name: "client", value: "desktop")]
        var req = URLRequest(url: c.url!)
        req.timeoutInterval = 5
        let (data, _) = try await URLSession.shared.data(for: req)
        return try JSONDecoder().decode(EventsResponse.self, from: data)
    }
}
