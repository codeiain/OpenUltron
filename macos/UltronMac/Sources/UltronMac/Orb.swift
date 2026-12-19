import AppKit

/// The small floating orb: always on top, see-through, draggable; a click opens the HUD.
@MainActor
final class Orb {
    let panel: NSPanel
    private let view: OrbView

    init(onClick: @escaping () -> Void, menu: @escaping () -> NSMenu) {
        let size = NSSize(width: 96, height: 124)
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
        timer = Timer.scheduledTimer(withTimeInterval: 1 / 30, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.phase += self.state.active ? 0.18 : 0.05
            self.needsDisplay = true
        }
    }

    required init?(coder: NSCoder) { fatalError() }

    override func draw(_ dirty: NSRect) {
        let color = state.color
        let pulse = 0.5 + 0.5 * sin(phase)
        let base: CGFloat = 30 + (state.active ? 8 * pulse : 3 * pulse)
        let center = NSPoint(x: bounds.midX, y: bounds.height - 48)
        // glow
        let glow = NSGradient(colors: [color.withAlphaComponent(0.55), color.withAlphaComponent(0)])
        glow?.draw(
            in: NSBezierPath(ovalIn: NSRect(x: center.x - 46, y: center.y - 46, width: 92, height: 92)),
            relativeCenterPosition: .zero)
        // core
        let core = NSRect(x: center.x - base, y: center.y - base, width: base * 2, height: base * 2)
        let fill = NSGradient(colors: [
            NSColor.white.withAlphaComponent(0.9), color, color.shadow(withLevel: 0.6) ?? color,
        ])
        fill?.draw(in: NSBezierPath(ovalIn: core), relativeCenterPosition: NSPoint(x: -0.3, y: 0.3))
        // ring
        color.withAlphaComponent(0.8).setStroke()
        let ring = NSBezierPath(ovalIn: core.insetBy(dx: -4, dy: -4))
        ring.lineWidth = 1.5
        ring.stroke()
        // label with a shadow, readable on any wallpaper
        let font = NSFont.monospacedSystemFont(ofSize: 11, weight: .bold)
        let label = NSAttributedString(string: "U L T R O N", attributes: [
            .font: font, .foregroundColor: color,
            .shadow: { let s = NSShadow(); s.shadowColor = .black; s.shadowBlurRadius = 3; return s }(),
        ])
        label.draw(at: NSPoint(x: bounds.midX - label.size().width / 2, y: 4))
    }

    /// Right-click (or Control-click) shows the app's menu: the menu-bar icon can
    /// hide behind the notch on smaller MacBook screens.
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
