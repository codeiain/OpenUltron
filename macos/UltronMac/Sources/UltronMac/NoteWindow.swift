import AppKit
import UltronCore

/// The note Ultron just read, in a small floating window: drag it by its title bar,
/// resize it, scroll it, select and copy text, close it. Reopens where you left it.
@MainActor
final class NoteWindow: NSObject, NSWindowDelegate {
    private var panel: NSPanel?
    private var textView: NSTextView?

    func show(_ note: NoteView) {
        let panel = panel ?? make()
        panel.title = note.folder.isEmpty ? note.title : "\(note.title) — \(note.folder)"
        let body = NSMutableAttributedString(
            string: note.title + "\n",
            attributes: [.font: NSFont.boldSystemFont(ofSize: 16), .foregroundColor: NSColor.labelColor])
        // The first line of a note is usually its title again: don't show it twice.
        var text = note.text
        if let first = text.split(separator: "\n", maxSplits: 1).first,
           first.trimmingCharacters(in: .whitespaces) == note.title {
            text = String(text.dropFirst(first.count)).trimmingCharacters(in: .newlines)
        }
        body.append(NSAttributedString(
            string: "\n" + text,
            attributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]))
        textView?.textStorage?.setAttributedString(body)
        textView?.scrollToBeginningOfDocument(nil)
        panel.orderFrontRegardless()
    }

    private func make() -> NSPanel {
        let panel = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: 380, height: 440),
            styleMask: [.titled, .closable, .resizable, .utilityWindow],
            backing: .buffered, defer: false)
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false  // a menu-bar app is never "active" for long
        panel.isReleasedWhenClosed = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.minSize = NSSize(width: 240, height: 160)
        panel.delegate = self

        let scroll = NSScrollView(frame: panel.contentLayoutRect)
        scroll.autoresizingMask = [.width, .height]
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        let text = NSTextView(frame: scroll.bounds)
        text.isEditable = false
        text.isSelectable = true
        text.drawsBackground = false
        text.textContainerInset = NSSize(width: 12, height: 12)
        text.autoresizingMask = [.width]
        text.isVerticallyResizable = true
        text.textContainer?.widthTracksTextView = true
        scroll.documentView = text
        panel.contentView = scroll

        panel.setFrameAutosaveName("UltronNote")
        if !panel.setFrameUsingName("UltronNote") {
            let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            panel.setFrameOrigin(NSPoint(x: screen.maxX - 400, y: screen.maxY - 460))
        }
        self.panel = panel
        self.textView = text
        return panel
    }
}
