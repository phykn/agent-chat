import AppKit
import Network
import ServiceManagement
import UserNotifications
import WebKit

// The app follows the Mac's language: Korean or English.
let korean = Locale.preferredLanguages.first?.hasPrefix("ko") ?? false
func t(_ en: String, _ ko: String) -> String { korean ? ko : en }

/// Lies over the page's top row, so the window can be dragged there and a double-click does what System Settings says.
final class TitleStrip: NSView {
    // As tall as that row, which the window buttons are centered in.
    static let height: CGFloat = 52
    /// Where the page has a button or a field there, from the top left: clicks go through to it. Until the page has said so,
    /// the places where they usually are.
    var holes: [NSRect]?

    override var isFlipped: Bool { true }

    override func hitTest(_ point: NSPoint) -> NSView? {
        let usual = [NSRect(x: bounds.width - 124, y: 0, width: 124, height: Self.height),
                     NSRect(x: 200, y: 10, width: 32, height: 32)]
        let spot = convert(point, from: superview)
        return (holes ?? usual).contains { $0.contains(spot) } ? nil : super.hitTest(point)
    }

    // A window behind others moves at the first press, as with any title bar.
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func mouseDown(with event: NSEvent) {
        guard event.clickCount == 2 else { window?.performDrag(with: event); return }
        switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") {
        case "None": break
        case "Minimize": window?.performMiniaturize(nil)
        default: window?.performZoom(nil)
        }
    }
}

final class PageView: WKWebView {
    // Keys with ⌃⌘ are the Mac's, so they go past the page to the menu: for the page ⌃⌘F, full screen, is also ⌘F, Find.
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        event.modifierFlags.contains([.control, .command]) ? false : super.performKeyEquivalent(with: event)
    }

    // The menu of a right click is that of a browser: here it has no windows to open, nowhere to download to, and no address
    // to share. Where it would have nothing else, the page keeps it closed.
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        super.willOpenMenu(menu, with: event)
        menu.items.removeAll { item in
            ["InNewWindow", "Download", "WithHighlight"].contains { item.identifier?.rawValue.contains($0) == true }
        }
    }
}

/// The paper around the list of agents, as the page has it. It lies under the page, so that the window never stands there as
/// bare material while WebKit has not drawn yet.
final class Paper: NSView {
    /// The list shows only the faces: it is narrow then and begins below the window buttons.
    var folded = false { didSet { needsDisplay = true } }

    override func draw(_ dirtyRect: NSRect) {
        let narrow = folded || bounds.width <= 640
        let list = NSRect(x: 8, y: 8, width: narrow ? 68 : 232, height: bounds.height - (narrow ? 60 : 16))
        let paper = NSBezierPath(rect: bounds)
        paper.append(NSBezierPath(roundedRect: list, xRadius: 18, yRadius: 18))
        paper.windingRule = .evenOdd
        let dark = effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        (dark ? NSColor(srgbRed: 30 / 255, green: 30 / 255, blue: 32 / 255, alpha: 1) : .white).setFill()
        paper.fill()
    }
}

/// A line of the menu above "Chat": a question that waits for the owner or, without an id, who is at work.
struct MenuLine: Equatable {
    let title: String
    var id: Int?
}

func menuLines(_ state: [String: Any]) -> [MenuLine] {
    func short(_ text: String) -> String {
        let line = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return line.count > 48 ? line.prefix(47) + "…" : line
    }
    let questions = (state["questions"] as? [Any] ?? []).compactMap { question -> MenuLine? in
        guard let question = question as? [String: Any], let id = question["id"] as? Int,
              let title = question["title"] as? String else { return nil }
        return MenuLine(title: short(title), id: id)
    }
    let working = (state["working"] as? [Any] ?? []).compactMap { $0 as? String }
    let names = short(working.joined(separator: ", "))
    let atWork = working.count > 3 ? t("\(working.count) AIs working", "AI \(working.count)명 작업 중")
        : t("\(names) working", "\(names) 작업 중")
    return questions.prefix(5) + (working.isEmpty ? [] : [MenuLine(title: atWork)])
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler,
    UNUserNotificationCenterDelegate, NSWindowDelegate, NSMenuDelegate {
    let home = FileManager.default.homeDirectoryForCurrentUser
    var tool: URL { home.appending(path: ".local/bin/agent-chat") }
    var hasTool: Bool { FileManager.default.isExecutableFile(atPath: tool.path) }
    var stampURL: URL { home.appending(path: ".agent-chat/installed-version") }
    var logURL: URL { home.appending(path: ".agent-chat/server.log") }
    var log: FileHandle?
    /// Where in the log the program that was started last began to write.
    var logStart: off_t = 0
    /// Read while the hub starts: it moves to another port when a program holds the chat's.
    var port = 8000
    var chatURL: URL { URL(string: "http://127.0.0.1:\(port)")! }
    /// Shared with the hub and the page alone. Anyone else who finds the port, such as another user of this Mac, can
    /// neither read the chat there nor write as the owner.
    let key = HTTPCookie(properties: [.name: "agent-chat", .value: UUID().uuidString, .domain: "127.0.0.1", .path: "/",
                                      .sameSitePolicy: HTTPCookieStringPolicy.sameSiteStrict, .init("HttpOnly"): "TRUE"])!
    /// Asks whether the hub is there, and keeps nothing of that.
    let plain: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        return URLSession(configuration: config)
    }()
    var server: Process?
    var serverInput: Pipe?
    /// Our own hub answers.
    var hubReady = false
    /// When the hub last stopped and came back by itself.
    var lastStop: ContinuousClock.Instant?
    var wokeAt: ContinuousClock.Instant?
    var quitting = false
    /// The port that the chat's page came from; nil while there is no such page that can be talked to.
    var pagePort: Int?
    var waitingForPage: [CheckedContinuation<Void, Never>] = []
    var lastLoad: ContinuousClock.Instant?
    var nextLoad: Task<Void, Never>?
    /// The last load of the chat's page. The waiting page may still end after that began, when the web view already gives
    /// the chat's address.
    var chatLoad: WKNavigation?
    /// The least number of seconds between two loads, more after each that failed.
    var pause = 5.0
    /// The page that is shown until the chat's is there.
    var waitingPage: String?
    var lastAlert: Task<String, Never>?
    var statusItem: NSStatusItem!
    var lines: [MenuLine] = []
    var shownLines: [MenuLine]?
    var unread = 0 {
        didSet {
            statusItem.button?.image = menuIcon(unread: unread > 0)
            // Not at every 0: one about a session that waits for a yes stands for nothing unread, and stays.
            if unread == 0, oldValue > 0 { UNUserNotificationCenter.current().removeAllDeliveredNotifications() }
        }
    }
    var window: NSWindow?
    var webView: WKWebView?
    var cookies: WKHTTPCookieStore? { webView?.configuration.websiteDataStore.httpCookieStore }
    var titleStrip: TitleStrip?
    let paper = Paper()
    lazy var updates = Updates(app: self)
    /// The page has something over the whole window, also over its top row.
    var sheetOpen = false { didSet { titleStrip?.isHidden = sheetOpen || fullScreen } }
    // Full screen has no window buttons, so it needs no bar for them and nothing to drag.
    var fullScreen = false {
        didSet {
            window?.toolbar?.isVisible = !fullScreen
            titleStrip?.isHidden = sheetOpen || fullScreen
            Task { await callPage("setFullScreen", fullScreen) }
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
        let event = NSAppleEventManager.shared().currentAppleEvent
        let atLogin = event?.eventID == kAEOpenApplication
            && event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
        Task {
            guard await isOnlyCopy() else { return quit() }
            addMenus()
            addAnswerField()
            makeWindow()
            // At login the app starts quietly in the menu bar; the chat keeps running for notifications. After an update its
            // window is as it was before.
            switch CommandLine.arguments.last {
            case "closed": break
            case "behind": window?.orderBack(nil)
            case "small": window?.miniaturize(nil)
            default: if !atLogin { openChat() }
            }
            NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(macWoke),
                                                              name: NSWorkspace.didWakeNotification, object: nil)
            Task { await watchHub() }
            if await installTool() { startServer() }
            await updates.watch()
        }
    }

    // Two copies would install the command over each other and both want the chat, so first the owner says which one stays.
    func isOnlyCopy() async -> Bool {
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .filter { $0 != .current }
        if others.isEmpty { return true }
        let openThis = t("Quit the other one and open this", "그쪽을 끄고 이걸로 열기")
        let choice = await ask(t("Agent Chat is already running", "Agent Chat이 이미 켜져 있어요"),
                               t("The other copy is here:\n", "켜져 있는 앱은 여기에 있어요.\n")
                                   + others.compactMap { $0.bundleURL?.path }.joined(separator: "\n"),
                               [openThis, t("Quit", "종료")])
        guard choice == openThis else { return false }
        others.forEach { $0.terminate() }
        // On its way out it waits for its hub, up to 15 seconds.
        let start = ContinuousClock.now
        while others.contains(where: { !$0.isTerminated }), start.duration(to: .now) < .seconds(20) {
            try? await Task.sleep(for: .milliseconds(100))
        }
        // One that hangs, or an old one with an alert open, does not go by itself. Its hub stops with it.
        others.filter { !$0.isTerminated }.forEach { $0.forceTerminate() }
        return true
    }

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

    /// The one way to load the chat's page. WebKit forgets the key when its network process ends, and without the key the hub
    /// refuses the page; so it is set each time. Calls that come sooner than `pause` after the last load become one.
    func loadChat() {
        // While the hub is away this alone is kept, and waitForHub loads the page.
        pagePort = nil
        guard hubReady, nextLoad == nil else { return }
        let start = lastLoad.map { $0 + .seconds(pause) } ?? .now
        nextLoad = Task {
            try? await Task.sleep(until: start, clock: .continuous)
            await cookies?.setCookie(key)
            nextLoad = nil
            guard hubReady else { return }
            lastLoad = .now
            chatLoad = webView?.load(URLRequest(url: chatURL, cachePolicy: .reloadIgnoringLocalCacheData))
        }
    }

    func loadFailed(_ error: Error? = nil) {
        // Another load took its place.
        if (error as? NSError)?.code == NSURLErrorCancelled { return }
        loadChat()
        pause = min(pause + 2, 10)
    }

    /// Looks like the chat's empty window: paper around the list, where the window's material shows. The ring turns in the middle
    /// of the paper after a moment, since a start is mostly faster. The colors and sizes are the page's.
    func showWaiting(_ title: String, _ detail: String = "", after delay: Double = 0.8) {
        let html = """
        <style>
          :root { color-scheme: light dark; --paper: #fff; --ink: #1d1d1f; --ink-2: #67676d; --line: rgb(0 0 0 / .1); }
          @media (prefers-color-scheme: dark) {
            :root { --paper: #1e1e20; --ink: #f3f3f5; --ink-2: #a5a5ac; --line: rgb(255 255 255 / .12); } }
          body { margin: 0; cursor: default; -webkit-user-select: none; font: 13px/1.45 -apple-system; color: var(--ink-2);
            -webkit-font-smoothing: antialiased; }
          aside { position: fixed; inset: 8px auto 8px 8px; width: 232px; border-radius: 18px;
            box-shadow: inset 0 0 0 .5px var(--line), 0 1px 6px rgb(0 0 0 / .07), 0 0 0 4000px var(--paper); }
          main { position: fixed; inset: 0 0 0 248px; display: grid; place-content: center; justify-items: center;
            text-align: center; animation: appear .3s \(delay)s both; }
          .folded aside { top: 52px; width: 68px; }
          .folded main { left: 84px; }
          @media (max-width: 640px) { aside { top: 52px; width: 68px; } main { left: 84px; } }
          svg { width: 72px; height: 72px; margin-bottom: 20px; animation: turn 2.4s linear infinite; }
          h2 { margin: 0 0 8px; font-size: 17px; font-weight: 600; letter-spacing: -.01em; color: var(--ink); }
          p { margin: 0; min-height: 1.45em; }
          @keyframes appear { from { opacity: 0; } }
          @keyframes turn { to { transform: rotate(360deg); } }
          @media (prefers-reduced-motion: reduce) { svg { animation: none; } }
        </style>
        <body oncontextmenu="return false"\(paper.folded ? " class=folded" : "")><aside></aside><main><svg viewBox="0 0 100 100" fill="none" stroke-width="17" stroke-linecap="round" aria-hidden="true">
          <path stroke="#4fb286" d="M39.4 19.7A32 32 0 0 0 19 56"/><path stroke="#e07a55" d="M60.6 19.7A32 32 0 0 1 81 56"/>
          <path stroke="#5b8def" d="M29.4 74.5A32 32 0 0 0 70.6 74.5"/><circle cx="50" cy="50" r="8" fill="var(--ink)"/>
        </svg><h2>\(title)</h2><p>\(detail)</p></main>
        """
        // Loaded again, the same page would only begin its wait anew.
        if html == waitingPage { return }
        waitingPage = html
        pagePort = nil
        webView?.loadHTMLString(html, baseURL: nil)
    }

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

    func reinstall() async {
        try? FileManager.default.removeItem(at: stampURL)
        if await installTool() { startServer() }
    }

    /// Shows an alert and gives the title of the button that was pressed. One at a time: the next waits for the one before.
    func ask(_ title: String, _ text: String, _ buttons: [String]) async -> String {
        let before = lastAlert
        let this = Task {
            _ = await before?.value
            return await withCheckedContinuation { answer in
                // By the run loop: an alert that a task shows holds up all other tasks until the owner is back.
                RunLoop.main.perform(inModes: [.default]) {
                    MainActor.assumeIsolated { answer.resume(returning: self.runAlert(title, text, buttons)) }
                }
            }
        }
        lastAlert = this
        return await this.value
    }

    func runAlert(_ title: String, _ text: String, _ buttons: [String]) -> String {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        for button in buttons { alert.addButton(withTitle: button) }
        // Else an open alert can keep the Mac from shutting down, and another copy from taking over.
        alert.window.preventsApplicationTerminationWhenModal = false
        NSApp.activate()
        let pressed = alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
        return buttons.indices.contains(pressed) ? buttons[pressed] : ""
    }

    /// Kept, so it stays in the menu bar when the app's folder is moved or replaced meanwhile.
    lazy var symbol = Bundle.main.image(forResource: "MenuIcon")

    /// The app's own symbol (drawn by Muse) as a template, so it follows the menu bar's light or dark look;
    /// a dot at the top right while messages are unread.
    func menuIcon(unread: Bool) -> NSImage? {
        guard let symbol else { return nil }
        let size = NSSize(width: 18, height: 18)
        let image = NSImage(size: size, flipped: false) { rect in
            // The symbol keeps its full size; the dot sits on its top right with a thin gap cut around it.
            symbol.draw(in: rect)
            if unread {
                NSGraphicsContext.current?.compositingOperation = .clear
                NSBezierPath(ovalIn: NSRect(x: 11, y: 11, width: 8, height: 8)).fill()
                NSGraphicsContext.current?.compositingOperation = .sourceOver
                NSColor.black.setFill()
                NSBezierPath(ovalIn: NSRect(x: 12.5, y: 12.5, width: 5.5, height: 5.5)).fill()
            }
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = unread ? t("Agent Chat, unread messages", "Agent Chat, 안 읽은 글 있음") : "Agent Chat"
        return image
    }

    @objc func quit() {
        NSApp.terminate(nil)
    }

    func addMenus() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = menuIcon(unread: false)
        let menu = NSMenu()
        menu.delegate = self
        menuNeedsUpdate(menu)
        statusItem.menu = menu

        // A menu-bar app shows no main menu, but the standard shortcuts (copy, paste, close…) come from it.
        let app = NSMenu()
        app.addItem(withTitle: t("Settings…", "설정…"), action: #selector(openSettings), keyEquivalent: ",")
        app.addItem(withTitle: t("Hide Agent Chat", "Agent Chat 가리기"), action: #selector(NSApplication.hide(_:)),
                    keyEquivalent: "h")
        app.addItem(withTitle: t("Quit Agent Chat", "Agent Chat 종료"), action: #selector(NSApplication.terminate(_:)),
                    keyEquivalent: "q")
        let edit = NSMenu(title: t("Edit", "편집"))
        edit.addItem(withTitle: t("Undo", "실행 취소"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: t("Redo", "실행 복귀"), action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: t("Cut", "오려두기"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: t("Copy", "복사하기"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: t("Paste", "붙여넣기"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: t("Select All", "전체 선택"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        // The page takes these keys itself while it has the focus; then they do not come here.
        let view = NSMenu(title: t("View", "보기"))
        view.addItem(withTitle: t("Find", "찾기"), action: #selector(findInChat), keyEquivalent: "f")
        for (title, key, step) in [(t("Larger", "크게"), "+", 1), (t("Larger", "크게"), "=", 1),
                                   (t("Smaller", "작게"), "-", -1), (t("Actual Size", "실제 크기"), "0", 0)] {
            view.addItem(withTitle: title, action: #selector(changeTextSize), keyEquivalent: key).tag = step
        }
        view.addItem(withTitle: t("Full Screen", "전체 화면"), action: #selector(NSWindow.toggleFullScreen(_:)),
                     keyEquivalent: "f").keyEquivalentModifierMask = [.control, .command]
        let windowMenu = NSMenu(title: t("Window", "윈도우"))
        windowMenu.addItem(withTitle: t("Minimize", "최소화"), action: #selector(NSWindow.performMiniaturize(_:)),
                           keyEquivalent: "m")
        windowMenu.addItem(withTitle: t("Close", "닫기"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.mainMenu = NSMenu()
        for submenu in [app, edit, view, windowMenu] {
            let item = NSMenuItem()
            item.submenu = submenu
            NSApp.mainMenu?.addItem(item)
        }
    }

    // Only as it opens, so that nothing moves under the pointer: the questions, who is at work, and three plain words with their
    // shortcuts, no pictures. macOS puts a gear before an item whose action is named like openSettings, so this one calls showPanel.
    func menuNeedsUpdate(_ menu: NSMenu) {
        guard lines != shownLines else { return }
        shownLines = lines
        menu.removeAllItems()
        for line in lines {
            let item = menu.addItem(withTitle: line.title, action: line.id == nil ? nil : #selector(showQuestion), keyEquivalent: "")
            item.tag = line.id ?? 0
        }
        if !lines.isEmpty { menu.addItem(.separator()) }
        for (title, action, key) in [(t("Chat", "채팅"), #selector(openChat), "o"),
                                     (t("Settings", "설정"), #selector(showPanel), ","),
                                     (t("Quit", "종료"), #selector(quit), "q")] {
            menu.addItem(withTitle: title, action: action, keyEquivalent: key)
        }
    }

    @objc func showQuestion(_ item: NSMenuItem) {
        showNews(item.tag)
    }

    @objc func showPanel() {
        openSettings()
    }

    @objc func openSettings() {
        openChat()
        Task {
            await pageIsThere()
            await callPage("openSettings")
        }
    }

    @objc func findInChat() {
        // The page leaves the key alone then, since the chat is covered.
        if sheetOpen { return }
        openChat()
        Task { await callPage("find") }
    }

    @objc func changeTextSize(_ item: NSMenuItem) {
        Task { await callPage("zoom", item.tag) }
    }

    /// Calls a function of the page's `window.agentChat`. A page that is not there or does not know it does nothing.
    @discardableResult
    func callPage(_ name: String, _ values: Any...) async -> Any? {
        try? await webView?.callAsyncJavaScript("return await window.agentChat?.[name]?.(...values)",
                                                arguments: ["name": name, "values": values], contentWorld: .page)
    }

    func pageIsThere() async {
        if pagePort == nil { await withCheckedContinuation { waitingForPage.append($0) } }
    }

    // Leads from a notification or the menu to the message.
    func showNews(_ id: Int) {
        openChat()
        Task {
            await pageIsThere()
            await callPage("showNews", id)
        }
    }

    // What the owner typed into a notification. If the page cannot post it, it stands in the page's message box.
    func reply(_ id: Int, _ text: String) {
        Task {
            await pageIsThere()
            if await callPage("reply", id, text) as? Bool != true { openChat() }
        }
    }

    func setLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            Task {
                _ = await ask(t("Could not change “Open at Login”", "“로그인할 때 열기”를 바꾸지 못했어요"), error.localizedDescription,
                              [t("OK", "확인")])
            }
        }
        sendState()
    }

    // What the page's settings show of the Mac's: Open at Login, new versions, and whether macOS blocks the notifications.
    func sendState() {
        Task {
            await callPage("setLogin", SMAppService.mainApp.status == .enabled)
            await callPage("setUpdates", updates.state)
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            await callPage("setBlocked", settings.authorizationStatus == .denied)
        }
    }

    func windowDidBecomeKey(_ notification: Notification) { sendState() }

    // The page says a word about its buttons and sheets before it has finished, so what an earlier one said ends here.
    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        pagePort = nil
        titleStrip?.holes = nil
        sheetOpen = false
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        // What the owner types goes to the message box.
        window?.makeFirstResponder(webView)
        guard navigation === chatLoad, let port = webView.url?.port else { return }
        Task {
            // For WebKit a page is finished before its scripts have run.
            let alive = try? await webView.callAsyncJavaScript("""
                if (document.readyState !== "complete") await new Promise((done) => addEventListener("load", done));
                return Boolean(window.agentChat);
                """, contentWorld: .page) as? Bool
            // Without an answer another page has taken its place.
            guard let alive else { return }
            // If one of the scripts did not come, as when the hub stops meanwhile, nothing on the page works.
            if !alive { return loadFailed() }
            pagePort = port
            pause = 5
            waitingPage = nil
            waitingForPage.forEach { $0.resume() }
            waitingForPage = []
            await callPage("setFullScreen", fullScreen)
            sendState()
        }
    }

    // A message of the page can have several keys.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if let text = body["copy"] as? String {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
        }
        if let on = body["login"] as? Bool { setLogin(on) }
        if body["update"] as? Bool == true {
            Task {
                guard let problem = await updates.take() else { return }
                _ = await ask(t("The update did not work", "업데이트하지 못했어요"), problem, [t("OK", "확인")])
            }
        }
        if let holes = body["holes"] as? [Any] {
            titleStrip?.holes = holes.compactMap { $0 as? [Double] }.filter { $0.count == 4 }
                .map { NSRect(x: $0[0], y: $0[1], width: $0[2], height: $0[3]) }
        }
        if let open = body["sheet"] as? Bool { sheetOpen = open }
        if let folded = body["folded"] as? Bool {
            paper.folded = folded
            // For the next start, before the page is there.
            UserDefaults.standard.set(folded, forKey: "folded")
        }
        if let count = body["unread"] as? Int { unread = count }
        if let news = body["news"] as? [String: Any] { notify(news) }
        if let state = body["state"] as? [String: Any] { lines = menuLines(state) }
        if body["reload"] as? Bool == true { loadChat() }
    }

    // Lets the owner answer in the notification.
    func addAnswerField() {
        let answer = UNTextInputNotificationAction(identifier: "answer", title: t("Answer", "답하기"), options: [],
                                                   textInputButtonTitle: t("Send", "보내기"),
                                                   textInputPlaceholder: t("Answer", "답을 쓰세요"))
        UNUserNotificationCenter.current().setNotificationCategories(
            [UNNotificationCategory(identifier: "news", actions: [answer], intentIdentifiers: [])])
    }

    // While the window is in the background, what agents have for the owner becomes a notification.
    func notify(_ news: [String: Any]) {
        guard let id = news["id"] as? Int, let title = news["title"] as? String else { return }
        let count = unread
        Task {
            let center = UNUserNotificationCenter.current()
            // Fewer are unread if the owner has looked at the chat before saying yes to macOS.
            guard (try? await center.requestAuthorization(options: [.alert, .sound])) == true, unread >= count else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = String((news["text"] as? String ?? "").prefix(300))
            content.sound = .default
            content.threadIdentifier = news["sender"] as? String ?? ""
            content.userInfo = ["id": id]
            // Nobody would get an answer to what the chat itself says.
            if news["answer"] as? Bool != false { content.categoryIdentifier = "news" }
            if let name = news["picture"] as? String, let picture = attachment(name) { content.attachments = [picture] }
            // Named after the message, it never shows twice.
            let show = { try await center.add(UNNotificationRequest(identifier: "message-\(id)", content: content, trigger: nil)) }
            do { try await show() } catch {
                // With a picture that it cannot take, macOS shows nothing at all.
                content.attachments = []
                try? await show()
            }
        }
    }

    /// One of the chat's pictures for a notification: a copy, since macOS moves the file away.
    func attachment(_ name: String) -> UNNotificationAttachment? {
        guard name.wholeMatch(of: #/[0-9a-f]{20}(-small)?\.(png|jpg|gif)/#) != nil else { return nil }
        let copy = FileManager.default.temporaryDirectory.appending(path: "\(UUID().uuidString)-\(name)")
        do {
            try FileManager.default.copyItem(at: home.appending(path: ".agent-chat/pictures/\(name)"), to: copy)
            return try UNNotificationAttachment(identifier: name, url: copy)
        } catch {
            return nil
        }
    }

    // Shows the banner also while the app is active but its window is closed.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        let id = response.notification.request.content.userInfo["id"] as? Int
        let text = (response as? UNTextInputNotificationResponse)?.userText.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        Task { @MainActor in
            guard let id else { return self.openChat() }
            if text.isEmpty { self.showNews(id) } else { self.reply(id, text) }
        }
        completionHandler()
    }

    func makeWindow() {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "chat")
        // The page raises the notifications, so it goes on while its window is closed or covered; WebKit would stop it
        // after a few minutes.
        config.preferences.inactiveSchedulingPolicy = .none
        let web = PageView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
                           styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                           backing: .buffered, defer: false)
        win.title = "Agent Chat"
        // The page fills the title bar too, so its header and the window buttons share one row. The empty toolbar
        // only makes that row as tall as the header, with the buttons centered in it.
        win.titlebarAppearsTransparent = true
        win.titleVisibility = .hidden
        win.toolbar = NSToolbar()
        win.toolbarStyle = .unified
        win.titlebarSeparatorStyle = .none
        win.delegate = self
        win.backgroundColor = .windowBackgroundColor
        // An app without a Dock icon gets full screen only if its window asks for it.
        win.collectionBehavior.insert(.fullScreenPrimary)
        // The page is laid out to fit from this size up; smaller would cut the header and the status line.
        win.contentMinSize = NSSize(width: 480, height: 420)
        // Where the page and the paper under it have their hole for the list, the window's own material shows.
        let material = NSVisualEffectView()
        material.material = .sidebar
        // Not in WebKit's public interface; without it the page is only opaque there too.
        if web.responds(to: Selector(("_setDrawsBackground:"))) { web.setValue(false, forKey: "drawsBackground") }
        web.underPageBackgroundColor = .clear
        let container = win.contentView!
        paper.folded = UserDefaults.standard.bool(forKey: "folded")
        for view in [material, paper, web] {
            view.frame = container.bounds
            view.autoresizingMask = [.width, .height]
            container.addSubview(view)
        }
        // Within the page's view, so that scrolling over the strip still scrolls the page.
        let height = TitleStrip.height
        let strip = TitleStrip(frame: NSRect(x: 0, y: web.isFlipped ? 0 : web.bounds.height - height, width: web.bounds.width, height: height))
        strip.autoresizingMask = [.width, web.isFlipped ? .maxYMargin : .minYMargin]
        web.addSubview(strip)
        titleStrip = strip
        webView = web
        win.isReleasedWhenClosed = false
        win.center()
        win.setFrameAutosaveName("AgentChat")
        window = win
        showWaiting(t("Starting the chat", "채팅을 시작하는 중"))
    }

    func windowWillEnterFullScreen(_ notification: Notification) { fullScreen = true }
    func windowWillExitFullScreen(_ notification: Notification) { fullScreen = false }
    func windowDidFailToEnterFullScreen(_ window: NSWindow) { fullScreen = false }
    func windowDidFailToExitFullScreen(_ window: NSWindow) { fullScreen = true }

    @objc func openChat() {
        window?.makeKeyAndOrderFront(nil)
        window?.makeFirstResponder(webView)
        NSApp.activate()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openChat()
        return false
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }

    // A page that the hub refuses has failed too; its error is nothing to show.
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        let status = (response.response as? HTTPURLResponse)?.statusCode ?? 200
        decisionHandler(status == 200 ? .allow : .cancel)
    }

    // Links to other sites (such as the page with Muse's key) open in the browser, not in the chat window.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        // Only loadChat loads the chat: it brings the key, and the app then knows the page.
        if action.navigationType == .reload || action.navigationType == .backForward {
            decisionHandler(.cancel)
            return loadChat()
        }
        // A clicked link always opens in the browser, so the chat itself is never replaced.
        if let url = action.request.url, url.scheme != "about",
           action.navigationType == .linkActivated || url.host != chatURL.host || url.port != chatURL.port {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
    }

    // "Open Link" in the menu of a link asks for a new window.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        waitingPage = nil
        loadChat()
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        guard let server, server.isRunning else { return }
        server.terminate()
        // The hub may be saving a renewed Muse pairing on its way out, which takes up to nine seconds.
        let deadline = Date().addingTimeInterval(15)
        while server.isRunning && Date() < deadline { usleep(50_000) }
        if server.isRunning { kill(server.processIdentifier, SIGKILL) }
    }
}

@main
struct AgentChat {
    @MainActor static func main() {
        let delegate = AppDelegate()
        NSApplication.shared.delegate = delegate
        withExtendedLifetime(delegate) { NSApplication.shared.run() }
    }
}
