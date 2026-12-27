import AppKit

// The hub, which the app starts, watches and brings back.
extension AppDelegate {
    func readPort() -> Int {
        let config = (try? String(contentsOf: home.appending(path: ".agent-chat/config.toml"), encoding: .utf8)) ?? ""
        for line in config.split(whereSeparator: \.isNewline) {
            let code = line.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false)[0]
            let parts = code.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            if parts.count == 2, parts[0] == "port", let port = Int(parts[1]), 1...65535 ~= port { return port }
        }
        return 8000
    }

    func startServer() {
        guard server == nil else { return }
        openLog()
        let process = Process()
        let input = Pipe()
        process.executableURL = tool
        process.arguments = ["serve", "--stop-on-eof"]
        // Started by the hub, the helper uses the app's own Bluetooth permission.
        let pairing = Bundle.main.url(forAuxiliaryExecutable: "MusePairing")?.path ?? ""
        process.environment = ProcessInfo.processInfo.environment.merging(
            ["AGENT_CHAT_PAIRING": pairing, "AGENT_CHAT_KEY": key.value]) { $1 }
        // The hub stops when this pipe closes, so it never outlives the app, even after a crash.
        process.standardInput = input
        process.standardOutput = log
        process.standardError = log
        process.terminationHandler = { process in
            Task { @MainActor in self.serverStopped(process) }
        }
        server = process
        serverInput = input
        do {
            try process.run()
        } catch {
            return serverStopped(process, error.localizedDescription)
        }
        // A page that is there stays, and connects anew by itself.
        if pagePort == nil { showWaiting(t("Starting the chat", "채팅을 시작하는 중")) }
        Task { await waitForHub(process) }
    }

    /// Whether our own hub answers within so many seconds. Asked without the key, it refuses but gives its process number; so
    /// another program on the port gets neither the key nor the window. The page has the key only while our hub is there.
    func answers(_ hub: Process, within seconds: Double) async -> Bool {
        let request = URLRequest(url: chatURL.appending(path: "api/agents"), timeoutInterval: seconds)
        let response = try? await plain.data(for: request).1 as? HTTPURLResponse
        return response?.value(forHTTPHeaderField: "X-Agent-Chat") == String(hub.processIdentifier)
    }

    // Shows the chat once the hub answers: at once as a rule, after some 20 seconds if it has to wait for the port.
    func waitForHub(_ hub: Process) async {
        // The time that the Mac sleeps does not count.
        let clock = SuspendingClock()
        let start = clock.now
        while hub === server {
            port = readPort()
            let answered = await answers(hub, within: 2)
            guard hub === server else { return }
            if answered {
                hubReady = true
                updates.works()
                if pagePort == port { await cookies?.setCookie(key) } else { loadChat() }
                return
            }
            let waited = start.duration(to: clock.now)
            if waited > .seconds(90) {
                if hub.isRunning { kill(hub.processIdentifier, SIGKILL) }
                return serverStopped(hub, t("It did not answer for 90 seconds.", "90초 동안 응답하지 않았어요."))
            }
            try? await Task.sleep(for: .milliseconds(waited < .seconds(3) ? 50 : 300))
        }
    }

    // A hub that hangs keeps its port and answers nobody. Once it is ended it starts anew by serverStopped.
    func watchHub() async {
        var silent = 0
        var asked: Process?
        while true {
            try? await Task.sleep(for: .seconds(30), clock: .suspending)
            let hub = server
            if !hubReady || justWoke || hub !== asked { silent = 0 }
            asked = hub
            guard hubReady, !justWoke, let hub else { continue }
            silent = await answers(hub, within: 5) ? 0 : silent + 1
            // It may have stopped, or the Mac may have slept, while it was asked.
            guard silent >= 3, hub === server, hub.isRunning, !justWoke else { continue }
            try? log?.write(contentsOf: Data("Agent Chat ends the hub, which has not answered three times.\n".utf8))
            kill(hub.processIdentifier, SIGKILL)
        }
    }

    // Right after a sleep everything on the Mac is slow, so no answer means nothing then.
    var justWoke: Bool { wokeAt.map { $0.duration(to: .now) < .seconds(60) } ?? false }

    @objc func macWoke() { wokeAt = .now }

    func serverStopped(_ hub: Process, _ problem: String? = nil) {
        // One that was given up ends a little later than that.
        guard hub === server, !quitting else { return }
        let answered = hubReady
        (server, serverInput, hubReady) = (nil, nil, false)
        // The page goes on trying to connect, whoever has the port meanwhile.
        cookies?.delete(key)
        // Agents work on while the owner is away, so the chat comes back by itself. If it stops again soon, the owner decides.
        if answered, lastStop.map({ $0.duration(to: .now) > .seconds(600) }) ?? true {
            lastStop = .now
            return startServer()
        }
        askWhatNow(problem, answered: answered)
    }

    /// The chat does not come back by itself, so the owner says how it goes on.
    func askWhatNow(_ problem: String?, answered: Bool = false) {
        let said = newLogLines()
        // From a hub that had the chat these are the words of another one, which did not get it.
        let runsTwice = problem == nil && !answered && said.contains { $0.contains("Agent Chat is already running") }
        let title = runsTwice ? t("Agent Chat is already running", "Agent Chat이 이미 켜져 있어요") : t("The chat stopped", "채팅이 멈췄어요")
        let text = runsTwice
            ? t("Quit the other Agent Chat, then press “Restart”.", "다른 Agent Chat을 종료하고 “다시 시작”을 누르세요.")
            : [t("Press “Restart”. If it stops again, press “Reinstall”. Your messages and everyone in the list stay.",
                 "“다시 시작”을 누르세요. 또 멈추면 “다시 설치”를 누르세요. 대화와 목록은 그대로 남아요."),
               problem,
               said.isEmpty ? nil : t("Last lines of ~/.agent-chat/server.log:\n", "~/.agent-chat/server.log 마지막 줄:\n")
                   + said.suffix(6).joined(separator: "\n")].compactMap { $0 }.joined(separator: "\n\n")
        let restart = t("Restart", "다시 시작"), again = t("Reinstall", "다시 설치"), newer = t("Get the New Version", "새 버전 받기")
        Task {
            _ = await updates.look()
            let ways = runsTwice ? [] : updates.newest == nil ? [again] : [newer, again]
            switch await ask(title, text, [restart] + ways + [t("Quit", "종료")]) {
            case restart: startServer()
            case again: await reinstall()
            case newer:
                showWaiting(t("Getting the new version", "새 버전을 받는 중"), after: 0)
                if let problem = await updates.take() { askWhatNow(problem) }
            default: quit()
            }
        }
    }
}
