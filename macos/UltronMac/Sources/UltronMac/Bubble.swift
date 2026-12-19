import AppKit

/// Quiet mode's speech bubble: Ultron's answer as text beside the orb. It fills in
/// as the answer streams, fades after a read-length pause, and a click dismisses it.
@MainActor
final class Bubble {
    private let panel: NSPanel
    private let label = NSTextField(wrappingLabelWithString: "")
    private let box = NSView()
    private var hideTimer: Timer?
    private let width: CGFloat = 320
    private let pad: CGFloat = 12

    /// Where the orb is (nil when it's hidden: the bubble sits top-right instead).
    var anchor: () -> NSRect? = { nil }

    init() {
        panel = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: 320, height: 60),
            styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false

        box.wantsLayer = true
        box.layer?.backgroundColor = NSColor(white: 0.06, alpha: 0.92).cgColor
        box.layer?.cornerRadius = 12
        box.layer?.borderWidth = 1
        box.layer?.borderColor = NSColor(red: 0.9, green: 0.15, blue: 0.15, alpha: 0.9).cgColor

        label.font = .systemFont(ofSize: 13)
        label.textColor = .white
        label.isSelectable = true
        label.preferredMaxLayoutWidth = width - pad * 2
        box.addSubview(label)
        panel.contentView = box
        box.addGestureRecognizer(NSClickGestureRecognizer(target: self, action: #selector(dismiss)))
    }

    var text: String { label.stringValue }

    /// Start a fresh answer (empty until the first words arrive).
    func begin() {
        hideTimer?.invalidate()
        label.stringValue = ""
    }

    func append(_ chunk: String) {
        hideTimer?.invalidate()
        label.stringValue += chunk
        layout()
    }

    /// The answer is complete: keep it up long enough to read, then fade.
    func finish() {
        let words = label.stringValue.split(separator: " ").count
        let seconds = min(30, 6 + Double(words) * 0.3)
        hideTimer?.invalidate()
        hideTimer = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.dismiss() }
        }
    }

    /// A whole message at once (reminders, "Yes, sir?").
    func say(_ text: String) {
        begin()
        append(text)
        finish()
    }

    @objc func dismiss() {
        hideTimer?.invalidate()
        NSAnimationContext.runAnimationGroup({ ctx in
            ctx.duration = 0.25
            panel.animator().alphaValue = 0
        }, completionHandler: { [panel] in
            Task { @MainActor in
                panel.orderOut(nil)
                panel.alphaValue = 1
            }
        })
    }

    private func layout() {
        guard !label.stringValue.isEmpty else { return }
        let size = label.sizeThatFits(NSSize(width: width - pad * 2, height: 2000))
        let height = min(size.height, 360) + pad * 2
        label.frame = NSRect(x: pad, y: pad, width: width - pad * 2, height: height - pad * 2)

        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        var origin: NSPoint
        if let orb = anchor() {
            // Left of the orb if there's room, otherwise right; top-aligned with it.
            let left = orb.minX - width - 8
            origin = NSPoint(x: left >= screen.minX ? left : orb.maxX + 8, y: orb.maxY - height)
        } else {
            origin = NSPoint(x: screen.maxX - width - 16, y: screen.maxY - height - 16)
        }
        origin.y = max(screen.minY + 8, min(origin.y, screen.maxY - height - 8))
        panel.setFrame(NSRect(origin: origin, size: NSSize(width: width, height: height)), display: true)
        panel.alphaValue = 1
        panel.orderFrontRegardless()
    }
}
