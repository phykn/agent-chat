import AppKit
import Network

// What the app installs: the command agent-chat, the skill, and the log that both write to.
extension AppDelegate {
    // Lets the user say "join the chat" in any session of Claude Code or Codex.
    func installSkill() {
        guard let source = Bundle.main.url(forResource: "SKILL", withExtension: "md"),
              let data = try? Data(contentsOf: source) else { return }
        // Written also before these programs are installed, so that it is there once they are.
        for folder in [".claude", ".agents"] {
            let target = home.appending(path: "\(folder)/skills/agent-chat/SKILL.md")
            if (try? Data(contentsOf: target)) != data {
                try? FileManager.default.createDirectory(at: target.deletingLastPathComponent(),
                                                         withIntermediateDirectories: true)
                try? data.write(to: target)
            }
        }
    }

    // Installs the agent-chat command with the uv bundled in the app, on first launch and after an update; then the skill, which
    // so always fits the command.
    func installTool() async -> Bool {
        guard let resources = Bundle.main.resourceURL else { return false }
        let version = try? String(contentsOf: resources.appending(path: "version"), encoding: .utf8)
        let first = !hasTool
        if first || version != nil && version != (try? String(contentsOf: stampURL, encoding: .utf8)) {
            showWaiting(t("Setting up Agent Chat", "Agent Chat 준비 중"),
                        first ? t("The first time takes about a minute.", "처음에는 1분쯤 걸려요.")
                            : t("This takes a moment.", "잠깐이면 돼요."), after: 0)
            while let problem = await runSetup(resources, first: first) {
                let again = t("Try Again", "다시 시도"), before = t("Use the version before", "이전 버전으로 열기")
                // Asked anew: a setup that fails late may have taken the command away. The first public version, which had no
                // lock yet, does not tell the app that it is there.
                let works = hasTool && FileManager.default.fileExists(atPath: home.appending(path: ".agent-chat/hub.lock").path)
                let choice = await ask(t("Setup failed", "준비하지 못했어요"), problem,
                                       [again] + (works ? [before] : []) + [t("Quit", "종료")])
                // Nothing is noted down, so the next start tries the update again.
                if choice == before { return true }
                if choice != again {
                    quit()
                    return false
                }
            }
            try? version?.write(to: stampURL, atomically: true, encoding: .utf8)
        }
        installSkill()
        return true
    }

    /// Runs the bundled uv. Gives what went wrong, in words for the owner, or nil. trial: a folder where a version that is not
    /// used yet is set up.
    func runSetup(_ resources: URL, first: Bool, in trial: URL? = nil) async -> String? {
        let files = FileManager.default
        // uv works on a copy on the Mac's own disk. The app may read its own files on an external disk, but for
        // uv macOS asks the owner, and again after every update, while the app waits without a word.
        let copy = files.temporaryDirectory.appending(path: "agent-chat-setup")
        defer { try? files.removeItem(at: copy) }
        do {
            try await Task.detached {
                try? files.removeItem(at: copy)
                try files.createDirectory(at: copy, withIntermediateDirectories: true)
                for name in ["uv", "constraints.txt", "agent-chat"] {
                    try files.copyItem(at: resources.appending(path: name), to: copy.appending(path: name))
                }
            }.value
            openLog()
            // The Python that the chat is tested with, from uv; a Mac's own python3 may only offer to install Xcode's tools.
            // Compiled now, so that the first start after an update is as fast as the others.
            let install = ["tool", "install", "--force", "--managed-python", "--python", "3.14", "--compile-bytecode",
                           "--constraints", copy.appending(path: "constraints.txt").path, copy.appending(path: "agent-chat").path]
            let place = trial.map { ["UV_TOOL_DIR": $0.path, "UV_TOOL_BIN_DIR": $0.appending(path: "bin").path] } ?? [:]
            let status = try await run(copy.appending(path: "uv"), install, place)
            if status == 0 { return nil }
            let said = newLogLines().suffix(6).joined(separator: "\n")
            // Without the internet the packages of the last version are often still in uv's cache.
            if try await run(copy.appending(path: "uv"), install + ["--offline"], place) == 0 { return nil }
            return await explain(said.isEmpty ? "uv: \(status)" : said, first: first)
        } catch {
            return error.localizedDescription
        }
    }

    /// Runs a program to its end, its words go to the log, and gives its status.
    func run(_ program: URL, _ arguments: [String], _ environment: [String: String] = [:]) async throws -> Int32 {
        try await withCheckedThrowingContinuation { ended in
            let process = Process()
            process.executableURL = program
            process.currentDirectoryURL = program.deletingLastPathComponent()
            process.arguments = arguments
            process.environment = ProcessInfo.processInfo.environment.merging(environment) { $1 }
            process.standardOutput = log
            process.standardError = log
            process.terminationHandler = { ended.resume(returning: $0.terminationStatus) }
            do { try process.run() } catch { ended.resume(throwing: error) }
        }
    }

    // Why uv failed: in its own words, unless this Mac is just not connected.
    func explain(_ problem: String, first: Bool) async -> String {
        if await NWPathMonitor().first(where: { _ in true })?.status == .satisfied {
            return t("The installer stopped with this message. More is in ~/.agent-chat/server.log.\n\n",
                     "설치하다가 아래 오류로 멈췄어요. 자세한 기록은 ~/.agent-chat/server.log에 있어요.\n\n") + problem
        }
        return first
            ? t("The first setup downloads some files. Connect this Mac to the internet and try again.",
                "처음 한 번은 인터넷에서 파일을 받아야 해요. 인터넷에 연결하고 다시 시도하세요.")
            : t("This version downloads some new files. Connect this Mac to the internet and try again.",
                "새 버전은 인터넷에서 받을 파일이 있어요. 인터넷에 연결하고 다시 시도하세요.")
    }

    // Two hubs may write for a moment, when another copy of the app still stops; with O_APPEND neither overwrites the other.
    func openLog() {
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(),
                                                 withIntermediateDirectories: true)
        let file = open(logURL.path, O_WRONLY | O_CREAT | O_APPEND, 0o600)
        guard file >= 0 else { return log = nil }
        // An older version left it readable for the other users of this Mac.
        fchmod(file, 0o600)
        logStart = lseek(file, 0, SEEK_END)
        // A fresh log once it passes 5 MB, so it never grows without end.
        if logStart > 5_000_000, ftruncate(file, 0) == 0 { logStart = 0 }
        log = FileHandle(fileDescriptor: file, closeOnDealloc: true)
    }

    /// What was written since the program was started that writes there.
    func newLogLines() -> [String] {
        guard let file = try? FileHandle(forReadingFrom: logURL), (try? file.seek(toOffset: UInt64(logStart))) != nil,
              let data = try? file.readToEnd() else { return [] }
        return String(decoding: data, as: UTF8.self).split(whereSeparator: \.isNewline).map { String($0.prefix(300)) }
    }

    func reinstall() async {
        try? FileManager.default.removeItem(at: stampURL)
        if await installTool() { startServer() }
    }
}
