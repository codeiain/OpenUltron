import Foundation

/// The commands that start Ultron's Python server and web HUD from the repo's venv.
public enum Services {
    public static func serverCommand(repo: URL, apiPort: Int) -> [String] {
        [repo.appendingPathComponent(".venv/bin/python").path,
         "-m", "ultron.cli", "serve", "--port", String(apiPort)]
    }

    public static func hudCommand(repo: URL, apiPort: Int, hudPort: Int) -> [String] {
        [repo.appendingPathComponent(".venv/bin/ultron").path,
         "gui", "--no-browser", "--no-server",
         "--api-port", String(apiPort), "--frontend-port", String(hudPort)]
    }
}
