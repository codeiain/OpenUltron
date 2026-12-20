import AppKit

/// The floating orb, drawn like the HUD's core: a wobbling cloud of red dust
/// (densest and brightest at its edge) with a glowing centre, inside faint rings
/// with tick marks that turn slowly. Pure Core Graphics, about 1,800 dots a frame.
enum OrbArt {
    /// A dot's fixed place in the cloud: angle, how far out (0 centre, 1 edge),
    /// size, brightness and its own drift speed.
    private struct Dot {
        let angle: CGFloat
        let reach: CGFloat
        let size: CGFloat
        let glow: CGFloat
        let drift: CGFloat
    }

    private static let dots: [Dot] = {
        var rng = SystemRandomNumberGenerator()
        func r() -> CGFloat { CGFloat.random(in: 0...1, using: &rng) }
        return (0..<2800).map { _ in
            // Fine dust filling the whole cloud, with a denser, brighter rim.
            let edge = r() < 0.38
            let reach = edge ? 1 - pow(r(), 2.5) * 0.18 : sqrt(r()) * 0.97
            return Dot(
                angle: r() * .pi * 2,
                reach: reach,
                size: 0.3 + r() * 0.55,
                glow: (edge ? 0.5 : 0.22) + r() * 0.5,
                drift: (r() - 0.5) * 0.6)
        }
    }()

    /// How lively each state is: wobble speed and size, brightness, pulse.
    private static func mood(_ state: UltronState) -> (wobble: CGFloat, bright: CGFloat, pulse: CGFloat) {
        switch state {
        case .listening: (1.4, 1.0, 0.05)
        case .thinking: (2.6, 0.95, 0.03)
        case .speaking: (1.6, 1.1, 0.09)
        case .muted: (0.4, 0.45, 0)
        case .starting, .error: (0.6, 0.6, 0.02)
        case .idle: (0.7, 0.8, 0.015)
        }
    }

    /// The blob's radius at an angle: a few slow sine waves, so it never looks round.
    private static func radius(_ angle: CGFloat, _ t: CGFloat, _ base: CGFloat, _ wobble: CGFloat) -> CGFloat {
        let w = 0.07 * sin(2 * angle + t * 0.9)
            + 0.05 * sin(3 * angle - t * 1.3 + 1.7)
            + 0.03 * sin(5 * angle + t * 2.1 + 0.4)
        return base * (1 + w * (0.6 + 0.4 * wobble))
    }

    static func draw(in ctx: CGContext, rect: CGRect, phase t: CGFloat, state: UltronState) {
        // Always Ultron red (grey when muted); the state shows in movement and brightness.
        let tint: NSColor = state == .muted
            ? NSColor(white: 0.6, alpha: 1)
            : NSColor(srgbRed: 1, green: 0.13, blue: 0.12, alpha: 1)
        let (wobble, bright, pulse) = mood(state)
        let c = CGPoint(x: rect.midX, y: rect.midY)
        let outer = min(rect.width, rect.height) / 2
        let base = outer * 0.6 * (1 + pulse * sin(t * 3))

        // Faint dark disc so the dust reads on a light wallpaper too.
        ctx.setFillColor(NSColor(red: 0.08, green: 0.01, blue: 0.02, alpha: 0.55).cgColor)
        ctx.fillEllipse(in: CGRect(x: c.x - outer * 0.98, y: c.y - outer * 0.98, width: outer * 1.96, height: outer * 1.96))

        // Rings: two thin circles, dashed arcs and a turning band of tick marks.
        ctx.setStrokeColor(tint.withAlphaComponent(0.22 * bright).cgColor)
        ctx.setLineWidth(0.8)
        for k in [0.93, 0.74] as [CGFloat] {
            ctx.strokeEllipse(in: CGRect(x: c.x - outer * k, y: c.y - outer * k, width: outer * k * 2, height: outer * k * 2))
        }
        ctx.setLineWidth(1.6)
        for i in 0..<6 {  // dashed arcs, turning the other way
            let a0 = CGFloat(i) * .pi / 3 - t * 0.05
            ctx.addArc(center: c, radius: outer * 0.84, startAngle: a0, endAngle: a0 + 0.55, clockwise: false)
            ctx.strokePath()
        }
        ctx.setLineWidth(0.7)
        ctx.setStrokeColor(tint.withAlphaComponent(0.3 * bright).cgColor)
        for i in 0..<72 {  // tick marks; every 6th is longer
            let a = CGFloat(i) * .pi / 36 + t * 0.03
            let long = i % 6 == 0
            let r0 = outer * (long ? 0.94 : 0.97), r1 = outer * 1.0
            ctx.move(to: CGPoint(x: c.x + cos(a) * r0, y: c.y + sin(a) * r0))
            ctx.addLine(to: CGPoint(x: c.x + cos(a) * r1, y: c.y + sin(a) * r1))
        }
        ctx.strokePath()

        // The cloud's body: its wobbling outline, filled deep red, brighter inside.
        let body = CGMutablePath()
        for i in 0...96 {
            let a = CGFloat(i) / 96 * .pi * 2 + t * 0.04
            let rr = radius(a, t * wobble, base, wobble)
            let p = CGPoint(x: c.x + cos(a) * rr, y: c.y + sin(a) * rr * 0.96)
            if i == 0 { body.move(to: p) } else { body.addLine(to: p) }
        }
        body.closeSubpath()
        let space = CGColorSpaceCreateDeviceRGB()
        ctx.saveGState()
        ctx.addPath(body)
        ctx.clip()
        let fill = CGGradient(
            colorsSpace: space,
            colors: [NSColor(srgbRed: 0.6, green: 0.05, blue: 0.05, alpha: 0.7 * bright).cgColor,
                     NSColor(srgbRed: 0.3, green: 0.02, blue: 0.03, alpha: 0.8 * bright).cgColor,
                     NSColor(srgbRed: 0.16, green: 0.01, blue: 0.02, alpha: 0.85 * bright).cgColor] as CFArray,
            locations: [0, 0.55, 1])!
        ctx.drawRadialGradient(
            fill, startCenter: CGPoint(x: c.x - base * 0.05, y: c.y + base * 0.05), startRadius: 0,
            endCenter: c, endRadius: base * 1.15, options: [.drawsAfterEndLocation])
        ctx.restoreGState()

        // Soft halo around it.
        let halo = CGGradient(
            colorsSpace: space,
            colors: [tint.withAlphaComponent(0).cgColor,
                     tint.withAlphaComponent(0.22 * bright).cgColor,
                     tint.withAlphaComponent(0).cgColor] as CFArray,
            locations: [0, 0.7, 1])!
        ctx.saveGState()
        ctx.setBlendMode(.plusLighter)
        ctx.drawRadialGradient(halo, startCenter: c, startRadius: 0, endCenter: c, endRadius: base * 1.4, options: [])

        // The dust: added light, so dense places (the rim) glow.
        // Drawn in 6 brightness groups, one fill each: a colour per dot cost ~40% CPU.
        let (r, g, b) = (tint.redComponent, tint.greenComponent, tint.blueComponent)
        let groups = (0..<6).map { _ in CGMutablePath() }
        for d in dots {
            let a = d.angle + t * 0.04 * (1 + d.drift)  // the cloud turns slowly, dots drift
            let edge = radius(a, t * wobble, base, wobble)
            let rr = edge * d.reach * (1 + 0.012 * sin(t * 2 + d.angle * 7))
            let x = c.x + cos(a) * rr, y = c.y + sin(a) * rr * 0.96
            groups[min(5, Int(d.glow * 6))].addRect(CGRect(x: x, y: y, width: d.size, height: d.size))
        }
        for (i, path) in groups.enumerated() {
            let glow = (CGFloat(i) + 0.5) / 6
            ctx.setFillColor(red: r, green: g + 0.12 * glow, blue: b + 0.1 * glow, alpha: min(1, glow * bright))
            ctx.addPath(path)
            ctx.fillPath()
        }
        // A soft bright heart instead of a dot.
        let heart = CGGradient(
            colorsSpace: space,
            colors: [NSColor(srgbRed: 1, green: 0.45, blue: 0.4, alpha: 0.7 * bright).cgColor,
                     tint.withAlphaComponent(0).cgColor] as CFArray,
            locations: [0, 1])!
        ctx.drawRadialGradient(heart, startCenter: c, startRadius: 0, endCenter: c, endRadius: base * 0.3, options: [])
        ctx.restoreGState()
    }
}
