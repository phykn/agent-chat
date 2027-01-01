import AVFoundation
import Speech

/// Takes what the microphone hears to the recognizer. The microphone calls it on a thread of its own.
final class Ear: @unchecked Sendable {
    private let lock = NSLock()
    private var request: SFSpeechAudioBufferRecognitionRequest?

    func turn(to next: SFSpeechAudioBufferRecognitionRequest?) {
        lock.withLock {
            request?.endAudio()
            request = next
        }
    }

    /// loud: how loud each moment is, from 0 to 1. It is called on the thread of the microphone.
    func listen(at input: AVAudioInputNode, loud: @escaping @Sendable (Double) -> Void) {
        input.installTap(onBus: 0, bufferSize: 1024, format: nil) { sound, _ in
            self.lock.withLock { self.request?.append(sound) }
            loud(Self.loudness(of: sound))
        }
    }
}

extension Ear {
    /// A quiet room is about -50 dB, and who speaks up close about -10.
    static func loudness(of sound: AVAudioPCMBuffer) -> Double {
        guard let wave = sound.floatChannelData?[0], sound.frameLength > 0 else { return 0 }
        var sum = 0.0
        for i in 0..<Int(sound.frameLength) {
            let one = Double(wave[i * sound.stride])
            sum += one * one
        }
        let decibels = 10 * log10(max(sum / Double(sound.frameLength), 1e-10))
        return min(1, max(0, (decibels + 50) / 40))
    }
}

/// Turns what the owner says into text while they speak. macOS does that on this Mac: the sound never leaves it.
@MainActor
final class Listening {
    private let id: Int
    private let recognizer: SFSpeechRecognizer?
    /// Tells the page: the number, all the text so far, and how it stands ("on", "" when it is over, or why it does not work).
    private let tell: (Int, String, String) -> Void
    /// Tells the page how loud the owner speaks.
    private let loud: @Sendable (Double) -> Void
    private let engine = AVAudioEngine()
    private let ear = Ear()
    private var task: SFSpeechRecognitionTask?
    /// macOS begins a new text after a pause. What came before stays here, and `now` is what still changes.
    private var said = ""
    private var now = ""
    private var heardAt = ContinuousClock.now
    private var round = 0
    private var changes = 0
    private var isEnding = false
    private var isOver = false
    private var isQuiet = true
    private var watch: NSObjectProtocol?

    init(id: Int, language: String, loud: @escaping @Sendable (Double) -> Void, tell: @escaping (Int, String, String) -> Void) {
        self.id = id
        self.loud = loud
        self.tell = tell
        recognizer = SFSpeechRecognizer(locale: Locale(identifier: language))
    }

    private var text: String { [said, now].filter { !$0.isEmpty }.joined(separator: " ") }

    nonisolated private static func mayRecognize() async -> Bool {
        await withCheckedContinuation { answer in
            SFSpeechRecognizer.requestAuthorization { answer.resume(returning: $0 == .authorized) }
        }
    }

    func start() async {
        guard AVCaptureDevice.default(for: .audio) != nil else { return end("none") }
        guard let recognizer, recognizer.supportsOnDeviceRecognition else { return end("language") }
        guard await AVCaptureDevice.requestAccess(for: .audio), await Self.mayRecognize() else { return end("denied") }
        // Stopped while macOS asked.
        if isOver { return }
        let input = engine.inputNode
        // Without a microphone that works, listening there would end the app.
        guard input.outputFormat(forBus: 0).sampleRate > 0, input.outputFormat(forBus: 0).channelCount > 0 else { return end("none") }
        isQuiet = false
        begin()
        ear.listen(at: input, loud: loud)
        do { try engine.start() } catch { return end("failed") }
        // Another microphone, none any more, or earphones that change how they work: the engine has stopped by itself.
        watch = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.goOn() }
        }
        tell(id, "", "on")
    }

    /// Listens with what there is now. A recognizer takes only one kind of sound, so it begins a new text.
    private func goOn() {
        guard !isOver, !isEnding else { return }
        changes += 1
        let input = engine.inputNode
        input.removeTap(onBus: 0)
        guard changes <= 5, AVCaptureDevice.default(for: .audio) != nil, input.outputFormat(forBus: 0).sampleRate > 0,
              input.outputFormat(forBus: 0).channelCount > 0 else { return stop() }
        keep()
        begin()
        ear.listen(at: input, loud: loud)
        do { try engine.start() } catch { stop() }
    }

    /// Begins a text. The microphone goes on meanwhile.
    private func begin() {
        round += 1
        let mine = round
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        ear.turn(to: request)
        // Answers on the main queue.
        task = recognizer?.recognitionTask(with: request) { [weak self] result, error in
            let heard = result?.bestTranscription.formattedString
            let isDone = result?.isFinal == true || result?.speechRecognitionMetadata != nil
            let problem = error as NSError?
            MainActor.assumeIsolated { self?.take(mine, heard, isDone, problem) }
        }
    }

    private func take(_ from: Int, _ heard: String?, _ isDone: Bool, _ problem: NSError?) {
        guard from == round, !isOver else { return }
        if let heard, !heard.isEmpty {
            if !isDone, isAnew(heard) { keep() }
            now = heard
            heardAt = .now
            tell(id, text, "on")
        }
        if let problem {
            // Dictation is off in the settings.
            if problem.domain == "kLSRErrorDomain", problem.code == 201 { return end("off") }
            // Nothing was said: that is no failure, and macOS says so in this way.
            let isSilence = problem.domain == "kAFAssistantErrorDomain" && [203, 1110].contains(problem.code)
            return end(isSilence || isEnding || !text.isEmpty ? "" : "failed")
        }
        guard isDone else { return }
        keep()
        // In the last moment after the button it still hears.
        if isEnding, isQuiet { end("") } else { begin() }
    }

    /// Some versions of macOS begin the new text without a word about it. After a pause it has fewer words then, and begins with
    /// another one. What macOS only corrects comes without a pause: "one hundred two" that turns into "102".
    private func isAnew(_ heard: String) -> Bool {
        let before = now.split(separator: " "), after = heard.split(separator: " ")
        return heardAt.duration(to: .now) > .seconds(1) && after.count < before.count && after.first != before.first
    }

    private func keep() {
        said = text
        now = ""
    }

    /// The owner has said all. Who presses the button is often still at the last syllable, so this hears on for a moment. The last
    /// words come after that.
    func stop() {
        guard !isOver, !isEnding else { return }
        isEnding = true
        guard engine.isRunning || task != nil else { return end("") }
        Task {
            try? await Task.sleep(for: .milliseconds(500))
            silence()
            try? await Task.sleep(for: .seconds(3))
            end("")
        }
    }

    private func silence() {
        if isQuiet { return }
        isQuiet = true
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        ear.turn(to: nil)
    }

    func end(_ how: String) {
        guard !isOver else { return }
        isOver = true
        if let watch { NotificationCenter.default.removeObserver(watch) }
        silence()
        task?.cancel()
        task = nil
        tell(id, text, how)
    }
}

extension AppDelegate {
    /// What the page wants: a number and a language to begin, anything else to stop.
    func listen(_ what: Any) {
        guard let what = what as? [String: Any], let id = what["id"] as? Int, let language = what["language"] as? String else {
            listening?.stop()
            return
        }
        listening?.end("")
        let next = Listening(id: id, language: language, loud: { [weak self] level in
            Task { @MainActor in await self?.callPage("loud", id, level) }
        }, tell: { [weak self] id, text, how in
            Task { await self?.callPage("hears", id, text, how) }
        })
        listening = next
        Task { await next.start() }
    }

    // Nobody sees any more that the microphone is on.
    func windowWillClose(_ notification: Notification) { listening?.stop() }
}
