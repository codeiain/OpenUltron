import AppKit

MainActor.assumeIsolated {
    // `--orb-snapshot <file.png>`: draw the orb in a few states to an image and quit
    // (to check how it looks without running the app).
    let args = CommandLine.arguments
    if let i = args.firstIndex(of: "--orb-snapshot"), i + 1 < args.count {
        OrbSnapshot.write(to: URL(fileURLWithPath: args[i + 1]))
        exit(0)
    }
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.accessory)  // menu bar only, no Dock icon
    app.run()
}
