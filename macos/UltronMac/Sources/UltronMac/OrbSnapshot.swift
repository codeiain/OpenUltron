import AppKit

/// Draws the orb in each state side by side on a dark background, at 2x, to a PNG.
@MainActor
enum OrbSnapshot {
    static func write(to url: URL) {
        let states: [UltronState] = [.idle, .listening, .thinking, .speaking]
        let size = 240, scale = 2
        let width = size * states.count * scale, height = size * scale
        guard let ctx = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return }
        ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
        ctx.setFillColor(NSColor(white: 0.13, alpha: 1).cgColor)  // a dark desktop
        ctx.fill(CGRect(x: 0, y: 0, width: size * states.count, height: size))
        for (i, state) in states.enumerated() {
            let rect = CGRect(x: i * size, y: 0, width: size, height: size).insetBy(dx: 20, dy: 20)
            OrbArt.draw(in: ctx, rect: rect, phase: 1.7, state: state)
        }
        guard let image = ctx.makeImage() else { return }
        let rep = NSBitmapImageRep(cgImage: image)
        try? rep.representation(using: .png, properties: [:])?.write(to: url)
    }
}
