import AppKit
import WebKit

/// The web HUD in its own window, no browser needed. Grants the page the mic,
/// since it is Ultron's own page on this Mac.
@MainActor
final class HUDWindow: NSObject, WKUIDelegate, NSWindowDelegate {
    private var window: NSWindow?
    private var web: WKWebView?

    func show(_ url: URL) {
        // While the HUD is open Ultron is a normal app (Dock, Cmd-Tab), so its
        // full-screen space can be reached; menu-bar only again when it closes.
        NSApp.setActivationPolicy(.regular)
        if let window {
            if web?.url != url { web?.load(URLRequest(url: url)) }
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []
        let web = WKWebView(frame: .zero, configuration: config)
        web.uiDelegate = self
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 820),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false)
        win.title = "Ultron"
        // A menu-bar app's windows can't go full screen unless they say so.
        win.collectionBehavior = [.fullScreenPrimary, .managed]
        win.contentView = web
        win.isReleasedWhenClosed = false
        win.delegate = self
        win.setFrameAutosaveName("UltronHUD")
        if !win.setFrameUsingName("UltronHUD") { win.center() }
        web.load(URLRequest(url: url))
        self.window = win
        self.web = web
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func reload() { web?.reload() }

    func webView(
        _ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        decisionHandler(["localhost", "127.0.0.1"].contains(origin.host) ? .grant : .deny)
    }

    func windowWillClose(_ notification: Notification) {
        if window?.styleMask.contains(.fullScreen) == true { window?.toggleFullScreen(nil) }
        NSApp.setActivationPolicy(.accessory)
        // Stop the page so its mic and polling end with the window.
        web?.load(URLRequest(url: URL(string: "about:blank")!))
    }
}
