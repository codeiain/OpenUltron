import AppKit
import ServiceManagement
import UltronCore
import UserNotifications

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let services = ServiceManager()
    private let mouth = Mouth()
    private let ears = Ears()
    private let hud = HUDWindow()
    private let bubble = Bubble()
    private let noteWindow = NoteWindow()
    /// The last note shown; nil until the first events poll (an old note isn't reopened).
    private var noteSeen: Double?
    private var orb: Orb!
    private var statusItem: NSStatusItem!
    private var client: UltronClient!
    private var history: [Message] = []
    private var launchedAt = Date().timeIntervalSince1970
    private var eventsTask: Task<Void, Never>?
    private var muted = UserDefaults.standard.bool(forKey: "muted")
    /// Quiet mode: answers as text beside the orb, never spoken.
    private var quiet = UserDefaults.standard.bool(forKey: "quiet")
    private var hudListening = false

    private var state: UltronState = .starting {
        didSet {
            guard state != oldValue else { return }
            orb.state = state
            refreshMenu()
            client?.presence(state.presence)
        }
    }

    static let openHUDNote = Notification.Name("com.codeiain.ultron.openHUD")

    func applicationDidFinishLaunching(_ note: Notification) {
        // One copy only: a second launch asks the first to open the HUD and quits.
        let me = NSRunningApplication.current
        if let id = Bundle.main.bundleIdentifier,
           NSRunningApplication.runningApplications(withBundleIdentifier: id)
            .contains(where: { $0 != me }) {
            DistributedNotificationCenter.default().postNotificationName(
                Self.openHUDNote, object: nil, deliverImmediately: true)
            NSApp.terminate(nil)
            return
        }
        DistributedNotificationCenter.default().addObserver(
            forName: Self.openHUDNote, object: nil, queue: .main
        ) { [weak self] _ in Task { @MainActor in self?.openHUD() } }

        client = UltronClient(base: services.api)
        orb = Orb(
            onClick: { [weak self] in self?.openHUD() },
            menu: { [weak self] in self?.buildMenu() ?? NSMenu() })
        bubble.anchor = { [weak self] in self?.orb.frame }
        updateOrb()
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        refreshMenu()
        wire()
        if Bundle.main.bundleIdentifier != nil {
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { _, _ in }
        }
        boot()
    }

    func applicationWillTerminate(_ note: Notification) {
        client?.presence("idle")
        services.stop()
    }

    // MARK: flow

    private func wire() {
        mouth.client = client
        mouth.onSpeaking = { [weak self] on in
            guard let self else { return }
            self.ears.hold("speaking", on)
            if on { self.state = .speaking } else if self.state == .speaking { self.settle() }
        }
        ears.onHeardWake = { [weak self] in self?.state = .listening }
        ears.onWakeOnly = { [weak self] in
            guard let self else { return }
            self.ears.expectQuestion = true
            self.respond("Yes, sir?")
        }
        ears.onQuestion = { [weak self] q in self?.ask(q) }
        ears.onError = { [weak self] why in self?.state = .error(why) }
        ears.hold("muted", muted)
        ears.hold("starting", true)
    }

    private func boot() {
        state = .starting
        Task {
            do {
                try await services.start()
            } catch ServiceManager.Failure.notFound(let path) {
                state = .error("Ultron not found at \(path)")
                return
            } catch {
                state = .error("Ultron's server didn't start (see desktop-services.log)")
                return
            }
            settle()
            client.quiet(quiet)
            startEvents()
            if let why = await ears.start() {
                state = .error(why)
            } else {
                ears.hold("starting", false)
            }
            respond("Ultron online.")
        }
    }

    /// One whole line from Ultron: spoken, or shown in the bubble in quiet mode.
    private func respond(_ text: String) {
        if quiet { bubble.say(text) } else { mouth.say(text) }
    }

    /// Back to resting: idle, or muted.
    private func settle() {
        if case .error = state { return }
        state = muted ? .muted : .idle
    }

    private func ask(_ question: String) {
        state = .thinking
        ears.hold("thinking", true)
        history.append(Message(role: "user", content: question))
        let messages = Persona.messages(history: history)
        let quiet = quiet
        if quiet { bubble.begin() }
        Task {
            var splitter = SentenceSplitter()
            var full = ""
            do {
                for try await chunk in client.reply(messages) {
                    full += chunk
                    if quiet { bubble.append(chunk) } else { splitter.push(chunk).forEach(mouth.say) }
                }
                if !quiet, let rest = splitter.flush() { mouth.say(rest) }
            } catch {
                let sorry = "Sorry sir, I can't reach my brain right now."
                if quiet {
                    if full.isEmpty { bubble.append(sorry) }
                } else {
                    mouth.say(splitter.flush() ?? (full.isEmpty ? sorry : full))
                }
                full = full.isEmpty ? sorry : full
            }
            if quiet { bubble.finish() }
            let answer = full.trimmingCharacters(in: .whitespacesAndNewlines)
            history.append(Message(role: "assistant", content: answer))
            if !answer.isEmpty { client.logTurn(user: question, reply: answer) }  // HUD chat
            ears.hold("thinking", false)
            if !mouth.speaking { settle() }
        }
    }

    private func startEvents() {
        eventsTask?.cancel()
        eventsTask = Task {
            while !Task.isCancelled {
                if let e = try? await client.events() {
                    if e.hudListening != hudListening {
                        hudListening = e.hudListening
                        ears.hold("hud", hudListening)  // the HUD's own mic is on
                    }
                    if e.restartAt > launchedAt { restart() }
                    if e.quiet != quiet { client.quiet(quiet) }  // the server restarted
                    if let seen = noteSeen, let note = e.note, note.at > seen {
                        noteWindow.show(note)  // Ultron just read this note
                    }
                    noteSeen = max(noteSeen ?? 0, e.note?.at ?? 0)
                    for ev in e.events where Date().timeIntervalSince1970 - ev.ts < 600 {
                        respond(ev.text)
                        notify(ev.text)
                    }
                }
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    private func notify(_ text: String) {
        guard Bundle.main.bundleIdentifier != nil else { return }
        let c = UNMutableNotificationContent()
        c.title = "Ultron"
        c.body = String(text.prefix(250))
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil))
    }

    private func restart() {
        launchedAt = Date().timeIntervalSince1970
        eventsTask?.cancel()
        mouth.stop()
        ears.hold("starting", true)
        services.stop()
        history.removeAll()
        boot()
        hud.reload()
    }

    // MARK: menu

    private func refreshMenu() {
        guard let button = statusItem?.button else { return }
        let color = state.color
        button.image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { r in
            color.setFill()
            NSBezierPath(ovalIn: r.insetBy(dx: 4, dy: 4)).fill()
            color.withAlphaComponent(0.6).setStroke()
            let ring = NSBezierPath(ovalIn: r.insetBy(dx: 1.5, dy: 1.5))
            ring.lineWidth = 1.2
            ring.stroke()
            return true
        }
        button.toolTip = "Ultron: \(state.label)"
        statusItem.menu = buildMenu()
    }

    private func buildMenu() -> NSMenu {
        let menu = NSMenu()
        let status = NSMenuItem(title: "Ultron: \(state.label)", action: nil, keyEquivalent: "")
        status.isEnabled = false
        menu.addItem(status)
        menu.addItem(.separator())
        menu.addItem(item("Open HUD", #selector(openHUD), key: "h"))
        menu.addItem(item("Show orb", #selector(toggleOrb), on: orbWanted))
        menu.addItem(item("Mute mic", #selector(toggleMute), on: muted))
        menu.addItem(item("Quiet mode (text answers)", #selector(toggleQuiet), on: quiet))
        menu.addItem(item("Start at login", #selector(toggleLogin),
                          on: SMAppService.mainApp.status == .enabled))
        menu.addItem(.separator())
        menu.addItem(item("Restart Ultron", #selector(restartFromMenu)))
        menu.addItem(item("Quit Ultron", #selector(quit), key: "q"))
        return menu
    }

    private func item(_ title: String, _ action: Selector, key: String = "", on: Bool? = nil) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
        i.target = self
        if let on { i.state = on ? .on : .off }
        return i
    }

    @objc func openHUD() { hud.show(services.hudURL) }

    /// The user's choice in the menu ("Show orb").
    private var orbWanted: Bool { !UserDefaults.standard.bool(forKey: "orbHidden") }

    /// The orb shows when the user wants it, except while Ultron's own window has
    /// focus (the HUD already shows Ultron there).
    private func updateOrb() {
        if orbWanted && !NSApp.isActive { orb.show() } else { orb.hide() }
    }

    func applicationDidBecomeActive(_ note: Notification) { updateOrb() }
    func applicationDidResignActive(_ note: Notification) { updateOrb() }

    @objc private func toggleOrb() {
        UserDefaults.standard.set(orbWanted, forKey: "orbHidden")  // flip the choice
        updateOrb()
        refreshMenu()
    }

    @objc private func toggleMute() {
        muted.toggle()
        UserDefaults.standard.set(muted, forKey: "muted")
        ears.hold("muted", muted)
        settle()
        refreshMenu()
    }

    @objc private func toggleQuiet() {
        quiet.toggle()
        UserDefaults.standard.set(quiet, forKey: "quiet")
        client.quiet(quiet)
        if quiet { mouth.stop() }  // stop talking now, not after this sentence
        refreshMenu()
    }

    @objc private func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            NSSound.beep()
        }
        refreshMenu()
    }

    @objc private func restartFromMenu() { restart() }

    @objc private func quit() { NSApp.terminate(nil) }
}
