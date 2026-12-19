import AVFoundation

/// Speaks sentences in order with Ultron's server voice; the Mac's own voice if that fails.
/// Each sentence's audio is fetched as soon as it arrives, so playback rarely waits.
@MainActor
final class Mouth: NSObject, AVAudioPlayerDelegate, AVSpeechSynthesizerDelegate {
    var client: UltronClient?
    var onSpeaking: (Bool) -> Void = { _ in }

    private var queue: [(text: String, audio: Task<Data?, Never>)] = []
    private var player: AVAudioPlayer?
    private let synth = AVSpeechSynthesizer()
    private var finished: CheckedContinuation<Void, Never>?
    private var running = false
    private var generation = 0

    override init() {
        super.init()
        synth.delegate = self
    }

    var speaking: Bool { running }

    func say(_ text: String) {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        let client = client
        queue.append((text, Task { try? await client?.speak(text) }))
        if !running { Task { await drain() } }
    }

    func stop() {
        generation += 1
        queue.forEach { $0.audio.cancel() }
        queue.removeAll()
        player?.stop()
        synth.stopSpeaking(at: .immediate)
        resume()
    }

    private func drain() async {
        running = true
        onSpeaking(true)
        let gen = generation
        while !queue.isEmpty, gen == generation {
            let next = queue.removeFirst()
            let data = await next.audio.value
            guard gen == generation else { break }
            await withCheckedContinuation { cont in
                finished = cont
                if let data, let p = try? AVAudioPlayer(data: data) {
                    player = p
                    p.delegate = self
                    p.play()
                } else {
                    synth.speak(AVSpeechUtterance(string: next.text))
                }
            }
        }
        running = false
        onSpeaking(false)
    }

    private func resume() {
        finished?.resume()
        finished = nil
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in self.resume() }
    }

    nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        Task { @MainActor in self.resume() }
    }
}
