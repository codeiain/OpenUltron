import Foundation
import UltronCore

/// Starts Ultron's Python server and web HUD (unless already running) and stops
/// only what it started.
@MainActor
final class ServiceManager {
    let apiPort = 8000
    private(set) var hudPort = 5173
    private var started: [Process] = []
    private let home = FileManager.default.homeDirectoryForCurrentUser

    var repo: URL {
        if let p = UserDefaults.standard.string(forKey: "repoPath"), !p.isEmpty {
            return URL(fileURLWithPath: (p as NSString).expandingTildeInPath)
        }
        return home.appendingPathComponent("Dev/OpenUltron")
    }
    var api: URL { URL(string: "http://127.0.0.1:\(apiPort)")! }
    var hudURL: URL { URL(string: "http://localhost:\(hudPort)/ultron?app=1")! }

    enum Failure: Error { case notFound(String), timedOut }

    func start() async throws {
        let python = repo.appendingPathComponent(".venv/bin/python").path
        guard FileManager.default.isExecutableFile(atPath: python) else {
            throw Failure.notFound(repo.path)
        }
        if !(await Self.ok(api.appendingPathComponent("health"))) {
            try launch(Services.serverCommand(repo: repo, apiPort: apiPort))
        }
        hudPort = await pickHUDPort()
        if !(await isHUD(hudPort)) {
            try launch(Services.hudCommand(repo: repo, apiPort: apiPort, hudPort: hudPort))
        }
        for _ in 0..<180 {
            if await Self.ok(api.appendingPathComponent("health")) { return }
            try await Task.sleep(for: .seconds(1))
        }
        throw Failure.timedOut
    }

    /// Ask everything it started to stop; force-stop whatever is still running after
    /// 3 s (the server waits for a slow request, e.g. Mail, before it exits).
    func stop() {
        var pids: [pid_t] = []
        for p in started where p.isRunning { pids += Self.tree(p.processIdentifier) }
        started.removeAll()
        pids.forEach { kill($0, SIGTERM) }
        let deadline = Date().addingTimeInterval(3)
        while Date() < deadline, pids.contains(where: { kill($0, 0) == 0 }) {
            usleep(100_000)
        }
        pids.filter { kill($0, 0) == 0 }.forEach { kill($0, SIGKILL) }
    }

    // MARK: helpers

    private func launch(_ cmd: [String]) throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: cmd[0])
        p.arguments = Array(cmd.dropFirst())
        p.currentDirectoryURL = repo
        var env = ProcessInfo.processInfo.environment
        // Apps get a bare PATH: the HUD needs node/npm, the brain needs `claude`.
        env["PATH"] = [home.appendingPathComponent(".local/bin").path, "/opt/homebrew/bin",
                       "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
            .joined(separator: ":")
        p.environment = env
        let logURL = home.appendingPathComponent(".openjarvis/desktop-services.log")
        try? FileManager.default.createDirectory(
            at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let log = try? FileHandle(forWritingTo: logURL) {
            log.seekToEndOfFile()
            p.standardOutput = log
            p.standardError = log
        }
        try p.run()
        started.append(p)
    }

    private func pickHUDPort() async -> Int {
        for port in 5173...5182 {
            if await isHUD(port) { return port }
        }
        return (5173...5182).first(where: Self.portFree) ?? 5173
    }

    private func isHUD(_ port: Int) async -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/ultron"),
              let (data, resp) = try? await URLSession.shared.data(from: url),
              (resp as? HTTPURLResponse)?.statusCode == 200
        else { return false }
        return String(decoding: data, as: UTF8.self).contains("Ultron")
    }

    static func ok(_ url: URL) async -> Bool {
        var req = URLRequest(url: url)
        req.timeoutInterval = 2
        guard let (_, resp) = try? await URLSession.shared.data(for: req) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    nonisolated static func portFree(_ port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        return withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
    }

    /// A process and all its descendants (`ultron gui` runs npm, which runs vite).
    nonisolated static func tree(_ pid: pid_t) -> [pid_t] {
        let pgrep = Process()
        pgrep.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
        pgrep.arguments = ["-P", String(pid)]
        let out = Pipe()
        pgrep.standardOutput = out
        try? pgrep.run()
        pgrep.waitUntilExit()
        let kids = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
            .split(whereSeparator: \.isNewline).compactMap { pid_t($0) }
        return kids.flatMap(tree) + [pid]
    }
}
