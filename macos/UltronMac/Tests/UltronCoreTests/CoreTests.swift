import XCTest
@testable import UltronCore

final class WakeTests: XCTestCase {
    func testWakeVariants() {
        for said in ["Ultron", "hey ultron", "Okay, Altron.", "Ultra on", "ul tron", "Ultrón"] {
            XCTAssertTrue(Wake.split(said).heard, said)
        }
    }

    func testWakeWithQuestion() {
        let r = Wake.split("Hey Ultron, what's the time?")
        XCTAssertTrue(r.heard)
        XCTAssertEqual(r.question, "what's the time?")
        XCTAssertEqual(Wake.split("so ultron what time is it").question, "what time is it")
    }

    func testNoWake() {
        XCTAssertFalse(Wake.split("ultraviolet light").heard)
        XCTAssertFalse(Wake.split("what's the weather").heard)
    }
}

final class SentenceTests: XCTestCase {
    func testSentences() {
        var s = SentenceSplitter()
        XCTAssertEqual(s.push("Hello sir. It is"), ["Hello sir."])
        XCTAssertEqual(s.push(" nine degrees! Wind"), ["It is nine degrees!"])
        XCTAssertEqual(s.push(" is calm"), [])
    }

    func testFlushRemainder() {
        var s = SentenceSplitter()
        _ = s.push("No punctuation here")
        XCTAssertEqual(s.flush(), "No punctuation here")
        XCTAssertNil(s.flush())
    }
}

final class APITests: XCTestCase {
    func testEventsDecode() throws {
        let json = #"{"events":[{"text":"Call Mom","ts":1797700000.5}],"hud_listening":true,"restart_at":12.0,"look":"orb","pilot_on":false,"quiet":true}"#
        let e = try JSONDecoder().decode(EventsResponse.self, from: Data(json.utf8))
        XCTAssertEqual(e.events.first?.text, "Call Mom")
        XCTAssertTrue(e.hudListening)
        XCTAssertEqual(e.restartAt, 12.0)
        XCTAssertTrue(e.quiet)
        let empty = try JSONDecoder().decode(EventsResponse.self, from: Data("{}".utf8))
        XCTAssertTrue(empty.events.isEmpty)
        XCTAssertFalse(empty.hudListening)
        XCTAssertFalse(empty.quiet)
        XCTAssertNil(empty.note)
    }

    func testNoteDecodes() throws {
        let json = #"{"note":{"at":5.5,"title":"Shopping","folder":"Notes","text":"Wine\nMayo"}}"#
        let e = try JSONDecoder().decode(EventsResponse.self, from: Data(json.utf8))
        XCTAssertEqual(e.note?.title, "Shopping")
        XCTAssertEqual(e.note?.text, "Wine\nMayo")
        XCTAssertEqual(e.note?.at, 5.5)
        let none = try JSONDecoder().decode(EventsResponse.self, from: Data(#"{"note":{"at":0}}"#.utf8))
        XCTAssertNil(none.note)  // nothing read yet
    }

    func testHistoryTurnEncodes() throws {
        let turn = HistoryEntry.turn(user: "what time is it", reply: "Ten past ten, sir.", at: 100)
        let data = try JSONEncoder().encode(["entries": turn])
        let obj = try JSONSerialization.jsonObject(with: data) as! [String: [[String: Any]]]
        let entries = obj["entries"]!
        XCTAssertEqual(entries.map { $0["role"] as? String }, ["user", "ultron"])
        XCTAssertEqual(entries.map { $0["from"] as? String }, ["desktop", "desktop"])
        XCTAssertEqual(entries[1]["text"] as? String, "Ten past ten, sir.")
        XCTAssertNotEqual(entries[0]["id"] as? String, entries[1]["id"] as? String)
        XCTAssertLessThan(entries[0]["ts"] as! Double, entries[1]["ts"] as! Double)
    }

    func testReplyRequestEncodes() throws {
        let req = ReplyRequest(conversationId: "desktop", messages: [Message(role: "user", content: "hi")])
        let obj = try JSONSerialization.jsonObject(with: JSONEncoder().encode(req)) as! [String: Any]
        XCTAssertEqual(obj["conversation_id"] as? String, "desktop")
        XCTAssertEqual((obj["messages"] as? [[String: String]])?.first?["content"], "hi")
    }
}

final class ServicesTests: XCTestCase {
    func testCommands() {
        let repo = URL(fileURLWithPath: "/r")
        XCTAssertEqual(
            Services.serverCommand(repo: repo, apiPort: 8000),
            ["/r/.venv/bin/python", "-m", "ultron.cli", "serve", "--port", "8000"])
        XCTAssertEqual(
            Services.hudCommand(repo: repo, apiPort: 8000, hudPort: 5174),
            ["/r/.venv/bin/ultron", "gui", "--no-browser", "--no-server",
             "--api-port", "8000", "--frontend-port", "5174"])
    }
}
