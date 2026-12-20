import AppKit

/// The small floating orb: always on top, see-through, draggable; a click opens the HUD.
@MainActor
final class Orb {
    let panel: NSPanel
    private let view: OrbView

    init(onClick: @escaping () -> Void, menu: @escaping () -> NSMenu) {
        let size = NSSize(width: 120, height: 142)
        view = OrbView(frame: NSRect(origin: .zero, size: size))
        view.onClick = onClick
        view.menuProvider = menu
        panel = NSPanel(
            contentRect: NSRect(origin: Orb.savedOrigin(size), size: size),
            styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.contentView = view
    }

    var state: UltronState = .starting { didSet { view.state = state } }

    func show() { panel.orderFrontRegardless() }
    func hide() { panel.orderOut(nil) }
    var visible: Bool { panel.isVisible }
    var frame: NSRect? { visible ? panel.frame : nil }

    private static func savedOrigin(_ size: NSSize) -> NSPoint {
        let d = UserDefaults.standard
        if d.object(forKey: "orbX") != nil {
            return NSPoint(x: d.double(forKey: "orbX"), y: d.double(forKey: "orbY"))
        }
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        return NSPoint(x: screen.maxX - size.width - 24, y: screen.minY + 24)
    }
}

final class OrbView: NSView {
    var onClick: () -> Void = {}
    var menuProvider: () -> NSMenu? = { nil }
    var state: UltronState = .starting { didSet { needsDisplay = true } }
    private var phase: CGFloat = 0
    private var dragStart: NSPoint?
    private var moved = false
    private var timer: Timer?

    override init(frame: NSRect) {
        super.init(frame: frame)
        // 30 frames a second while Ultron is busy, 20 at rest (it's on screen all day).
        var last = Date()
        timer = Timer.scheduledTimer(withTimeInterval: 1 / 30, repeats: true) { [weak self] _ in
            guard let self else { return }
            let now = Date()
            let gap = now.timeIntervalSince(last)
            if !self.state.active && gap < 1.0 / 20 { return }
            last = now
            self.phase += CGFloat(gap)  // seconds; OrbArt sets the pace per state
            self.needsDisplay = true
        }
    }

    required init?(coder: NSCoder) { fatalError() }

    override func draw(_ dirty: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let orb = NSRect(x: 0, y: bounds.height - bounds.width, width: bounds.width, height: bounds.width)
        OrbArt.draw(in: ctx, rect: orb, phase: phase, state: state)
        let label = OrbView.label(state.color)
        label.draw(
            at: NSPoint(x: bounds.midX - label.size.width / 2, y: 2), from: .zero,
            operation: .sourceOver, fraction: 1)
    }

    /// The "U L T R O N" label, drawn once per colour and reused. Laying the text out
    /// 20-30 times a second once crashed inside macOS's text engine (a font attribute
    /// came back empty mid-layout).
    private static var labels: [NSColor: NSImage] = [:]

    private static func label(_ color: NSColor) -> NSImage {
        if let cached = labels[color] { return cached }
        let font = NSFont.monospacedSystemFont(ofSize: 11, weight: .bold)
        let shadow = NSShadow()
        shadow.shadowColor = .black
        shadow.shadowBlurRadius = 3
        let text = NSAttributedString(
            string: "U L T R O N",
            attributes: [.font: font, .foregroundColor: color, .shadow: shadow])
        let size = NSSize(width: ceil(text.size().width) + 8, height: ceil(text.size().height) + 6)
        let image = NSImage(size: size)
        image.lockFocus()
        text.draw(at: NSPoint(x: 4, y: 3))
        image.unlockFocus()
        labels[color] = image
        return image
    }

    override func rightMouseDown(with e: NSEvent) {
        guard let menu = menuProvider() else { return }
        NSMenu.popUpContextMenu(menu, with: e, for: self)
    }

    override func mouseDown(with e: NSEvent) {
        if e.modifierFlags.contains(.control) {
            rightMouseDown(with: e)
            return
        }
        dragStart = e.locationInWindow
        moved = false
    }

    override func mouseDragged(with e: NSEvent) {
        guard let start = dragStart, let win = window else { return }
        let now = e.locationInWindow
        if abs(now.x - start.x) + abs(now.y - start.y) > 3 { moved = true }
        win.setFrameOrigin(NSPoint(
            x: win.frame.origin.x + now.x - start.x, y: win.frame.origin.y + now.y - start.y))
    }

    override func mouseUp(with e: NSEvent) {
        guard dragStart != nil else { return }
        if moved, let o = window?.frame.origin {
            UserDefaults.standard.set(Double(o.x), forKey: "orbX")
            UserDefaults.standard.set(Double(o.y), forKey: "orbY")
        } else {
            onClick()
        }
        dragStart = nil
    }

    override func acceptsFirstMouse(for e: NSEvent?) -> Bool { true }
}
