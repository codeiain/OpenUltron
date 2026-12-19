import AVFoundation
import Speech
import UltronCore

/// Listens for "Ultron …" with Apple's on-device speech recognition (audio never
/// leaves the Mac) and hands over the question once the speaker pauses.
@MainActor
final class Ears {
    var onHeardWake: () -> Void = {}
    var onQuestion: (String) -> Void = { _ in }
    var onWakeOnly: () -> Void = {}
    var onError: (String) -> Void = { _ in }

    private let engine = AVAudioEngine()
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var silence: Timer?
    private var sessionLimit: Timer?
    private var question = ""
    private var woke = false
    /// After a bare "Ultron" and a "Yes, sir?": the next thing said is the question.
    var expectQuestion = false
    private var session = 0  // results from an older session are ignored
    private(set) var running = false

    /// Pause reasons: listening only when none apply.
    private var holds: Set<String> = []

    /// Ask for mic + speech permission, then start. Returns a reason if it can't listen.
    func start() async -> String? {
        let speech = await withCheckedContinuation { cont in
            SFSpeechRecognizer.requestAuthorization { cont.resume(returning: $0) }
        }
        guard speech == .authorized else {
            return "Speech recognition is off: allow Ultron in System Settings › Privacy"
        }
        guard await AVCaptureDevice.requestAccess(for: .audio) else {
            return "Microphone is off: allow Ultron in System Settings › Privacy"
        }
        recognizer = [Locale.current, Locale(identifier: "en-US")]
            .compactMap { SFSpeechRecognizer(locale: $0) }
            .first { $0.supportsOnDeviceRecognition }
        guard recognizer != nil else {
            return "On-device speech isn't installed: turn on Dictation in System Settings › Keyboard"
        }
        update()
        return nil
    }

    func hold(_ reason: String, _ on: Bool) {
        if on { holds.insert(reason) } else { holds.remove(reason) }
        update()
    }

    private func update() {
        let want = holds.isEmpty && recognizer != nil
        if want && !running { begin() } else if !want && running { end() }
    }

    // MARK: session

    private func begin() {
        guard let recognizer else { return }
        session += 1
        let id = session
        woke = expectQuestion
        question = ""
        if expectQuestion {  // nobody spoke: back to waiting for the wake word
            silence?.invalidate()
            silence = Timer.scheduledTimer(withTimeInterval: 8, repeats: false) { [weak self] _ in
                Task { @MainActor in
                    guard let self, self.session == id, self.question.isEmpty else { return }
                    self.expectQuestion = false
                    self.restart()
                }
            }
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        req.requiresOnDeviceRecognition = true
        req.taskHint = .dictation
        req.contextualStrings = ["Ultron", "Hey Ultron"]
        request = req

        let input = engine.inputNode
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0)) {
            buf, _ in req.append(buf)
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            onError("Can't open the microphone")
            return
        }
        running = true
        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            let text = result?.bestTranscription.formattedString
            let final = result?.isFinal ?? false
            Task { @MainActor in self?.heard(text, final: final || error != nil, session: id) }
        }
        // Apple ends a recognition session after about a minute: start a fresh one first.
        sessionLimit?.invalidate()
        sessionLimit = Timer.scheduledTimer(withTimeInterval: 50, repeats: false) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.session == id, !self.woke else { return }
                self.restart()
            }
        }
    }

    private func end() {
        session += 1
        silence?.invalidate()
        sessionLimit?.invalidate()
        task?.cancel()
        task = nil
        request?.endAudio()
        request = nil
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        running = false
    }

    private func restart() {
        end()
        update()
    }

    private func heard(_ text: String?, final: Bool, session id: Int) {
        guard id == session else { return }
        if let text, expectQuestion {
            question = Wake.split(text).heard ? Wake.split(text).question : text
            silence?.invalidate()
            silence = Timer.scheduledTimer(withTimeInterval: 1.2, repeats: false) { [weak self] _ in
                Task { @MainActor in self?.done(session: id) }
            }
        } else if let text {
            let split = Wake.split(text)
            if split.heard {
                if !woke {
                    woke = true
                    onHeardWake()
                }
                question = split.question
                // A pause after the question ends it; after a bare "Ultron", wait longer.
                silence?.invalidate()
                silence = Timer.scheduledTimer(
                    withTimeInterval: question.isEmpty ? 5 : 1.2, repeats: false
                ) { [weak self] _ in
                    Task { @MainActor in self?.done(session: id) }
                }
            }
        }
        if final && !woke { restart() }
    }

    private func done(session id: Int) {
        guard id == session else { return }
        let q = question
        expectQuestion = false
        end()
        if q.isEmpty { onWakeOnly() } else { onQuestion(q) }
        update()
    }
}
