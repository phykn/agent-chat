import AppKit

/// Brings new versions of the app: looks now and then whether there is one, and takes it while nobody needs the chat, with the
/// script that installs the app (install.sh).
@MainActor
final class Updates {
    unowned let app: AppDelegate
    let own = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
    /// The latest version, if it is newer than this one.
    var newest: String?
    /// It is being fetched.
    var isBusy = false
    /// Fetched and tried already: it only has to take its place.
    var fetched: String?
    let folder = FileManager.default.temporaryDirectory.appending(path: "agent-chat-update")
    let name = "Agent Chat.app"
    /// Where the app is, and what stands there beside it during an update (install.sh knows the same names).
    let place = Bundle.main.bundleURL.deletingLastPathComponent()
    var before: URL { place.appending(path: ".\(name).old") }
    /// Tests have releases of their own; install.sh knows the same name.
    let releases = ProcessInfo.processInfo.environment["AGENT_CHAT_RELEASES"] ?? "https://github.com/phykn/agent-chat/releases"

    init(app: AppDelegate) {
        self.app = app
        // Said by install.sh to the version that comes back.
        if CommandLine.arguments.contains("failed") {
            UserDefaults.standard.set(UserDefaults.standard.string(forKey: "trying"), forKey: "tried")
        }
    }

    /// The chat is there, so this version stays.
    func works() {
        let files = FileManager.default
        if files.fileExists(atPath: folder.path) { files.createFile(atPath: folder.appending(path: "works").path, contents: nil) }
        try? files.removeItem(at: before)
    }

    /// Whether a new version is taken without a word. It has no switch in the settings: the README tells how to turn it off.
    var isOn: Bool { UserDefaults.standard.object(forKey: "updates") as? Bool ?? true }

    /// Whether the latest version was to take the place of this one before, and did not start here. It waits for the owner then,
    /// or the app would try it again and again.
    var hasFailed: Bool { newest != nil && newest == UserDefaults.standard.string(forKey: "tried") }

    /// What the page's settings show.
    var state: [String: Any] {
        ["own": own, "newest": newest ?? "", "busy": isBusy, "failed": hasFailed]
    }

    func watch() async {
        // The start of the app comes first.
        try? await Task.sleep(for: .seconds(60))
        let hour = 3600, now = ContinuousClock.now
        var nextLook = now, nextTry = now
        while true {
            if nextLook <= .now { nextLook = .now + .seconds(await look() ? 6 * hour : 600) }
            if isOn, newest != nil, !hasFailed, nextTry <= .now, await isCalm(), await take(at: isCalm) != nil {
                nextTry = .now + .seconds(6 * hour)
            }
            try? await Task.sleep(for: .seconds(newest == nil ? 600 : 60), tolerance: .seconds(30))
        }
    }

    /// Asks which version is the latest: its page is where GitHub leads to. False without an answer.
    func look() async -> Bool {
        var request = URLRequest(url: URL(string: releases + "/latest")!, timeoutInterval: 15)
        request.httpMethod = "HEAD"
        guard let page = try? await app.plain.data(for: request).1.url?.lastPathComponent, page.hasPrefix("v") else { return false }
        newest = isNewer(String(page.dropFirst())) ? String(page.dropFirst()) : nil
        app.sendState()
        return true
    }

    func isNewer(_ version: String) -> Bool { version.compare(own, options: .numeric) == .orderedDescending }

    /// Whether nobody would notice: the window is closed, or the owner has left the Mac alone for a while; and as the page
    /// knows, no AI is at work and nobody reads on the phone.
    func isCalm() async -> Bool {
        let isShown = app.window.map { $0.isVisible && $0.occlusionState.contains(.visible) } ?? false
        let away = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
        guard !isShown || away > 300 else { return false }
        // Without a chat there is nothing to disturb, and a new version may bring it back.
        if app.server == nil { return true }
        return await app.callPage("isCalm") as? Bool == true
    }

    /// Fetches the new version, tries whether it can be set up here, and then leaves it to the script to put it in the place of
    /// this one, which quits. Gives what went wrong, in words for the owner.
    @discardableResult
    func take(at isTime: () async -> Bool = { true }) async -> String? {
        guard !isBusy, let newest else { return nil }
        isBusy = true
        app.sendState()
        defer {
            isBusy = false
            app.sendState()
        }
        guard FileManager.default.isWritableFile(atPath: place.path) else {
            return t("This account may not change the app. Use the account that installed it.", "이 계정으로는 앱을 바꿀 수 없어요. 앱을 설치한 계정에서 업데이트하세요.")
        }
        let script = folder.appending(path: "install.sh")
        if fetched != newest {
            if let problem = await fetch(script) { return problem }
            fetched = newest
        }
        let new = place.appending(path: ".\(name).new"), made = folder.appending(path: name), files = FileManager.default
        do {
            try await Task.detached {
                try? files.removeItem(at: new)
                try files.copyItem(at: made, to: new)
            }.value
        } catch { return noPlace(error) }
        defer { try? files.removeItem(at: new) }
        // It took a while, and the owner may be back.
        guard await isTime() else { return nil }
        let window = app.window.map { $0.isMiniaturized ? "small" : !$0.isVisible ? "closed" : NSApp.isActive ? "front" : "behind" } ?? "closed"
        // Done by the app, while it still runs: macOS may stop it here, or ask the owner, and then nothing has changed. A shell
        // that does it later would leave them without a chat.
        let current = place.appending(path: name)
        do {
            try? files.removeItem(at: before)
            if files.fileExists(atPath: current.path) { try files.moveItem(at: current, to: before) }
            do { try files.moveItem(at: new, to: current) } catch {
                try? files.moveItem(at: before, to: current)
                throw error
            }
        } catch { return noPlace(error) }
        let put = Process()
        put.executableURL = URL(filePath: "/bin/sh")
        put.arguments = [script.path, "change", folder.path, place.path, String(ProcessInfo.processInfo.processIdentifier), window]
        put.standardOutput = app.log
        put.standardError = app.log
        do { try put.run() } catch { return error.localizedDescription }
        UserDefaults.standard.set(newest, forKey: "trying")
        app.quit()
        return nil
    }

    private func noPlace(_ error: Error) -> String {
        t("macOS did not let the new version take its place, so all is as it was.", "macOS가 새 버전으로 바꾸는 걸 막아서 그대로 두었어요.")
            + "\n\n" + error.localizedDescription
    }

    private func fetch(_ script: URL) async -> String? {
        let files = FileManager.default
        do {
            try? files.removeItem(at: folder)
            try files.createDirectory(at: folder, withIntermediateDirectories: true)
            // A copy, since the app may be on an external disk, where macOS asks before a shell may read.
            try files.copyItem(at: Bundle.main.resourceURL!.appending(path: "install.sh"), to: script)
            let status = try await app.run(URL(filePath: "/bin/sh"), [script.path, "get", folder.path])
            if status == 3 {
                return t("The new version is not signed by the maker of Agent Chat, so it was not installed.", "새 버전에 만든 사람의 서명이 없어서 설치하지 않았어요.")
            }
            let version = status == 0
                ? Bundle(url: folder.appending(path: "Agent Chat.app"))?.infoDictionary?["CFBundleShortVersionString"] as? String : nil
            guard let version, isNewer(version) else {
                return t("The new version did not arrive. Check the internet and try again.", "새 버전을 받지 못했어요. 인터넷을 확인하고 다시 시도하세요.")
            }
        } catch {
            return error.localizedDescription
        }
        // Set up beside the one that runs: so it has all that it needs once it takes over, or it does not take over at all.
        let resources = folder.appending(path: "Agent Chat.app/Contents/Resources"), trial = folder.appending(path: "trial")
        defer { try? files.removeItem(at: trial) }
        if let problem = await app.runSetup(resources, first: false, in: trial) { return problem }
        return await starts(trial) ? nil : t("The new version does not run on this Mac.", "새 버전이 이 Mac에서 켜지지 않아요.")
    }

    /// Whether the chat of the new version comes up, with a home of its own and on a port that nobody else has.
    private func starts(_ trial: URL) async -> Bool {
        let port = "port = \(Int.random(in: 20_000..<48_000))\n"
        guard (try? port.write(to: trial.appending(path: "config.toml"), atomically: true, encoding: .utf8)) != nil else { return false }
        let hub = Process()
        hub.executableURL = trial.appending(path: "bin/agent-chat")
        hub.arguments = ["--home", trial.path, "serve"]
        hub.standardOutput = app.log
        hub.standardError = app.log
        guard (try? hub.run()) != nil else { return false }
        // It opens this once it serves the page.
        let door = trial.appending(path: "hub.sock").path
        for _ in 0..<300 where hub.isRunning && !FileManager.default.fileExists(atPath: door) { try? await Task.sleep(for: .milliseconds(200)) }
        let isThere = hub.isRunning && FileManager.default.fileExists(atPath: door)
        hub.terminate()
        return isThere
    }
}
