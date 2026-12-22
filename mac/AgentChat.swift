import AppKit
import ServiceManagement
import UserNotifications
import WebKit

// The app follows the Mac's language: Korean or English.
let korean = Locale.preferredLanguages.first?.hasPrefix("ko") ?? false
func t(_ en: String, _ ko: String) -> String { korean ? ko : en }

/// Lies over the page's top row, so the window can be dragged there and a double-click does what System Settings says.
final class TitleStrip: NSView {
    // The page's own button at the right end of the row (settings) stays clickable.
    static let buttons: CGFloat = 52
    // As tall as the page's header (--size-header), which the window buttons are centered in.
    static let height: CGFloat = 52

    override func hitTest(_ point: NSPoint) -> NSView? {
        convert(point, from: superview).x < bounds.width - Self.buttons ? super.hitTest(point) : nil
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

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate,
    WKScriptMessageHandler, UNUserNotificationCenterDelegate, NSWindowDelegate {
    let home = FileManager.default.homeDirectoryForCurrentUser
    var tool: URL { home.appending(path: ".local/bin/agent-chat") }
    var logURL: URL { home.appending(path: ".agent-chat/server.log") }
    /// Read each time: the hub moves to another port when a program holds the chat's.
    var chatURL: URL { URL(string: "http://127.0.0.1:\(readPort())")! }
    /// Shared with the hub and the page alone. Anyone else who finds the port, such as another user of this Mac, can
    /// neither read the chat there nor write as the owner.
    let key = HTTPCookie(properties: [.name: "agent-chat", .value: UUID().uuidString, .domain: "127.0.0.1", .path: "/",
                                      .sameSitePolicy: HTTPCookieStringPolicy.sameSiteStrict, .init("HttpOnly"): "TRUE"])!
    var server: Process?
    var serverInput: Pipe?
    var lastStop = Date.distantPast
    var quitting = false
    var statusItem: NSStatusItem!
    var window: NSWindow?
    var titleStrip: TitleStrip?
    var sheetOpen = false
    var hubReady = false
    var webView: WKWebView? { window?.contentView as? WKWebView }

    func applicationDidFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
        addMenus()
        makeWindow()
        // At login the app starts quietly in the menu bar; the chat keeps running for notifications.
        let event = NSAppleEventManager.shared().currentAppleEvent
        if event?.eventID != kAEOpenApplication
            || event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue != keyAELaunchedAsLogInItem { openChat() }
        installSkill()
        Task {
            if await installTool() { startServer() }
        }
    }

    // Lets the user say "join the chat" in any Claude Code session.
    func installSkill() {
        // Installed even before Claude Code is, so it is there once Claude Code is installed.
        guard let source = Bundle.main.url(forResource: "SKILL", withExtension: "md"),
              let data = try? Data(contentsOf: source) else { return }
        let target = home.appending(path: ".claude/skills/agent-chat/SKILL.md")
        if (try? Data(contentsOf: target)) != data {
            try? FileManager.default.createDirectory(at: target.deletingLastPathComponent(),
                                                     withIntermediateDirectories: true)
            try? data.write(to: target)
        }
    }

    // Installs the agent-chat command with the uv bundled in the app, on first launch and after an update.
    func installTool() async -> Bool {
        guard let resources = Bundle.main.resourceURL else { return false }
        let stampURL = home.appending(path: ".agent-chat/installed-version")
        let version = try? String(contentsOf: resources.appending(path: "version"), encoding: .utf8)
        if FileManager.default.isExecutableFile(atPath: tool.path),
           version == nil || version == (try? String(contentsOf: stampURL, encoding: .utf8)) { return true }
        showWaiting(t("Setting up Agent Chat", "Agent Chat 준비 중"),
                    t("The first time takes about a minute.", "처음에는 1분쯤 걸려요."))
        let log = openLog()
        let status = await Task.detached {
            // uv works on a copy on the Mac's own disk. The app may read its own files on an external disk, but for
            // uv macOS asks the owner, and again after every update, while the app waits without a word.
            let files = FileManager.default
            let copy = files.temporaryDirectory.appending(path: "agent-chat-setup")
            defer { try? files.removeItem(at: copy) }
            try? files.removeItem(at: copy)
            guard (try? files.createDirectory(at: copy, withIntermediateDirectories: true)) != nil else { return Int32(-1) }
            for name in ["uv", "constraints.txt", "agent-chat"] {
                guard (try? files.copyItem(at: resources.appending(path: name), to: copy.appending(path: name))) != nil
                else { return Int32(-1) }
            }
            let process = Process()
            process.executableURL = copy.appending(path: "uv")
            process.currentDirectoryURL = copy
            // The Python that the chat is tested with, from uv; a Mac's own python3 may only offer to install Xcode's tools.
            process.arguments = ["tool", "install", "--force", "--managed-python", "--python", "3.14",
                                 "--constraints", copy.appending(path: "constraints.txt").path, copy.appending(path: "agent-chat").path]
            process.standardOutput = log
            process.standardError = log
            guard (try? process.run()) != nil else { return Int32(-1) }
            process.waitUntilExit()
            return process.terminationStatus
        }.value
        if status == 0 {
            try? version?.write(to: stampURL, atomically: true, encoding: .utf8)
            return true
        }
        let alert = NSAlert()
        alert.messageText = t("Setup failed", "준비하지 못했어요")
        alert.informativeText = t("The first setup downloads Python and needs the internet. "
            + "Check your connection and try again. Details are in ~/.agent-chat/server.log.",
            "처음 준비할 때 Python을 내려받아서 인터넷이 필요해요. 연결을 확인하고 다시 시도하세요. "
            + "자세한 내용은 ~/.agent-chat/server.log에 있어요.")
        alert.addButton(withTitle: t("Try Again", "다시 시도"))
        alert.addButton(withTitle: t("Quit", "종료"))
        if alert.runModal() == .alertFirstButtonReturn { return await installTool() }
        NSApp.terminate(nil)
        return false
    }

    func openLog() -> FileHandle? {
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(),
                                                 withIntermediateDirectories: true)
        // A fresh log once it passes 5 MB, so it never grows without end.
        let size = (try? FileManager.default.attributesOfItem(atPath: logURL.path)[.size] as? Int) ?? 0
        if size == 0 || size > 5_000_000 {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        let log = try? FileHandle(forWritingTo: logURL)
        log?.seekToEndOfFile()
        return log
    }

    func readPort() -> Int {
        let config = (try? String(contentsOf: home.appending(path: ".agent-chat/config.toml"), encoding: .utf8)) ?? ""
        for line in config.split(separator: "\n") {
            let code = line.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false)[0]
            let parts = code.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            if parts.count == 2, parts[0] == "port", let port = Int(parts[1]) { return port }
        }
        return 8000
    }

    func startServer() {
        let log = openLog()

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
        process.terminationHandler = { _ in
            Task { @MainActor in self.serverStopped() }
        }
        do {
            try process.run()
        } catch {
            return serverStopped(error.localizedDescription)
        }
        server = process
        serverInput = input
        showWaiting(t("Starting the chat", "채팅을 시작하는 중"))
        Task { await waitForHub(process) }
    }

    // Shows the chat only once our own hub answers. Asked without the key, it refuses but gives its process number; so
    // another program on the port gets neither the key nor the window.
    func waitForHub(_ process: Process) async {
        await webView?.configuration.websiteDataStore.httpCookieStore.setCookie(key)
        while process.isRunning {
            if let (_, response) = try? await URLSession.shared.data(from: chatURL.appending(path: "api/agents")),
               (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "X-Agent-Chat") == String(process.processIdentifier) {
                hubReady = true
                webView?.load(URLRequest(url: chatURL, cachePolicy: .reloadIgnoringLocalCacheData))
                return
            }
            try? await Task.sleep(for: .milliseconds(300))
        }
    }

    /// The app's ring, turning, where the empty chat shows it; the colors and sizes are the page's.
    func showWaiting(_ title: String, _ detail: String = "") {
        hubReady = false
        let html = """
        <meta name="color-scheme" content="light dark">
        <style>
          body { margin: 0; height: 100vh; display: grid; place-content: center; justify-items: center; cursor: default; -webkit-user-select: none;
            font: 13px/1.45 -apple-system; color: rgba(0, 0, 0, .6); background: #fcfcfd; -webkit-font-smoothing: antialiased; }
          svg { width: 72px; height: 72px; margin-bottom: 20px; animation: turn 2.4s linear infinite; }
          h2 { margin: 0 0 8px; font-size: 17px; font-weight: 600; letter-spacing: -.01em; color: rgba(0, 0, 0, .85); }
          p { margin: 0; min-height: 1.45em; }
          @keyframes turn { to { transform: rotate(360deg); } }
          @media (prefers-reduced-motion: reduce) { svg { animation: none; } }
          @media (prefers-color-scheme: dark) {
            body { color: rgba(255, 255, 255, .62); background: #19191b; } h2 { color: rgba(255, 255, 255, .85); } }
        </style>
        <svg viewBox="0 0 100 100" fill="none" stroke-width="17" stroke-linecap="round" aria-hidden="true">
          <path stroke="#4fb286" d="M39.4 19.7A32 32 0 0 0 19 56"/><path stroke="#e07a55" d="M60.6 19.7A32 32 0 0 1 81 56"/>
          <path stroke="#5b8def" d="M29.4 74.5A32 32 0 0 0 70.6 74.5"/><circle cx="50" cy="50" r="8" fill="currentColor"/>
        </svg><h2>\(title)</h2><p>\(detail)</p>
        """
        webView?.loadHTMLString(html, baseURL: nil)
    }

    func serverStopped(_ problem: String? = nil) {
        if quitting { return }
        // Agents work on while the owner is away, so the chat comes back by itself. If it stops again soon, the owner decides.
        if hubReady, Date().timeIntervalSince(lastStop) > 600 {
            lastStop = Date()
            return startServer()
        }
        let log = ((try? String(contentsOf: logURL, encoding: .utf8)) ?? "").split(separator: "\n")
        let runsTwice = problem == nil && log.last?.contains("Agent Chat is already running") == true
        let alert = NSAlert()
        alert.messageText = runsTwice ? t("Agent Chat is already running", "Agent Chat이 이미 켜져 있어요") : t("The chat stopped", "채팅이 멈췄어요")
        alert.informativeText = runsTwice
            ? t("Quit the other Agent Chat, then press Restart.", "다른 Agent Chat을 종료하고 다시 시작을 누르세요.")
            : t("Press Restart. If it stops again, press Reinstall to set up the chat command again; "
                + "the chat and its agents are kept.\n\n",
                "다시 시작을 누르세요. 또 멈추면 다시 설치를 눌러 채팅 명령을 새로 설치하세요. "
                + "대화와 에이전트는 그대로 남아요.\n\n")
                + (problem ?? t("Last lines of ~/.agent-chat/server.log:\n", "~/.agent-chat/server.log 마지막 줄:\n")
                    + log.suffix(6).joined(separator: "\n"))
        var choices: [(String, () -> Void)] = [(t("Restart", "다시 시작"), startServer), (t("Quit", "종료"), quit)]
        if !runsTwice { choices.insert((t("Reinstall", "다시 설치"), reinstall), at: 1) }
        for (title, _) in choices { alert.addButton(withTitle: title) }
        NSApp.activate()
        choices[alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue].1()
    }

    func reinstall() {
        try? FileManager.default.removeItem(at: home.appending(path: ".agent-chat/installed-version"))
        Task { if await installTool() { startServer() } }
    }

    func showAlert(_ title: String, _ text: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        NSApp.activate()
        alert.runModal()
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
        image.accessibilityDescription = unread ? t("Agent Chat, unread messages", "Agent Chat, 읽지 않은 메시지 있음") : "Agent Chat"
        return image
    }

    @objc func quit() {
        NSApp.terminate(nil)
    }

    func addMenus() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = menuIcon(unread: false)
        let menu = NSMenu()
        // Three plain words with their shortcuts, no pictures or divider. macOS puts a gear before an item whose
        // action is named like openSettings, so this one calls showPanel.
        for (title, action, key) in [(t("Chat", "채팅"), #selector(openChat), "o"),
                                     (t("Settings", "설정"), #selector(showPanel), ","),
                                     (t("Quit", "종료"), #selector(quit), "q")] {
            menu.addItem(withTitle: title, action: action, keyEquivalent: key)
        }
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
        let windowMenu = NSMenu(title: t("Window", "윈도우"))
        windowMenu.addItem(withTitle: t("Minimize", "최소화"), action: #selector(NSWindow.performMiniaturize(_:)),
                           keyEquivalent: "m")
        windowMenu.addItem(withTitle: t("Close", "닫기"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.mainMenu = NSMenu()
        for submenu in [app, edit, windowMenu] {
            let item = NSMenuItem()
            item.submenu = submenu
            NSApp.mainMenu?.addItem(item)
        }
    }

    @objc func showPanel() {
        openSettings()
    }

    @objc func openSettings() {
        openChat()
        if hubReady { webView?.evaluateJavaScript("window.agentChat && window.agentChat.openSettings()") }
    }

    func setLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            showAlert(t("Could not change Open at Login", "로그인 시 열기를 바꾸지 못했어요"), error.localizedDescription)
        }
        sendState()
    }

    // What the page's settings show of the Mac's: Open at Login, and whether macOS blocks the notifications.
    func sendState() {
        guard hubReady else { return }
        let login = SMAppService.mainApp.status == .enabled
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            let blocked = settings.authorizationStatus == .denied
            Task { @MainActor in
                _ = try? await self.webView?.evaluateJavaScript(
                    "window.agentChat && (window.agentChat.setLogin(\(login)), window.agentChat.setBlocked(\(blocked))); 0")
            }
        }
    }

    func windowDidBecomeKey(_ notification: Notification) { sendState() }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        sheetOpen = false
        fitTitleBar(fullScreen: window?.styleMask.contains(.fullScreen) == true)
        sendState()
    }

    // The page reports agents' results; while the window is in the background they become
    // Mac notifications and a dot on the menu bar icon.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if let text = body["copy"] as? String {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            return
        }
        if let on = body["login"] as? Bool { return setLogin(on) }
        if let open = body["sheet"] as? Bool {
            sheetOpen = open
            titleStrip?.isHidden = open || window?.styleMask.contains(.fullScreen) == true
            return
        }
        let unread = body["unread"] as? Int ?? 0
        statusItem.button?.image = menuIcon(unread: unread > 0)
        guard let sender = body["sender"] as? String, let text = body["text"] as? String else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = sender
            content.body = String(text.prefix(200))
            content.sound = .default
            UNUserNotificationCenter.current().add(
                UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        }
    }

    // Shows the banner also while the app is active but its window is closed.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        Task { @MainActor in
            self.openChat()
            _ = try? await self.webView?.evaluateJavaScript("window.agentChat && window.agentChat.showNews && window.agentChat.showNews(); 0")
        }
        completionHandler()
    }

    // The page asks before it disconnects Muse or clears the chat.
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        // The page sends the question, a unit separator and the name of the action.
        let parts = message.components(separatedBy: "\u{1f}")
        let question = parts[0].components(separatedBy: "? ")
        let alert = NSAlert()
        alert.messageText = question[0] + (question.count > 1 ? "?" : "")
        alert.informativeText = question.dropFirst().joined(separator: "? ")
        // Nothing here can be undone, so Return presses neither button; Escape cancels.
        let action = alert.addButton(withTitle: parts.count > 1 ? parts[1] : t("OK", "확인"))
        action.hasDestructiveAction = true
        action.keyEquivalent = ""
        // AppKit gives Escape only to a button named "Cancel" in English.
        alert.addButton(withTitle: t("Cancel", "취소")).keyEquivalent = "\u{1b}"
        guard let window else { return completionHandler(false) }
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func makeWindow() {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "chat")
        // The page raises the notifications, so it goes on while its window is closed or covered; WebKit would stop it
        // after a few minutes.
        config.preferences.inactiveSchedulingPolicy = .none
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 680),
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
        // The page is laid out to fit from this size up; smaller would cut the header and the status line.
        win.contentMinSize = NSSize(width: 480, height: 420)
        win.contentView = web
        let height = TitleStrip.height
        let strip = TitleStrip(frame: NSRect(x: 0, y: web.isFlipped ? 0 : web.bounds.height - height, width: web.bounds.width, height: height))
        strip.autoresizingMask = [.width, web.isFlipped ? .maxYMargin : .minYMargin]
        web.addSubview(strip)
        titleStrip = strip
        win.isReleasedWhenClosed = false
        win.center()
        win.setFrameAutosaveName("AgentChat")
        window = win
        showWaiting(t("Starting the chat", "채팅을 시작하는 중"))
    }

    // Room for the window buttons above the agents; full screen has none, and no title bar over the page's header.
    func fitTitleBar(fullScreen: Bool) {
        guard let window, let titleStrip else { return }
        window.toolbar?.isVisible = !fullScreen
        titleStrip.isHidden = fullScreen || sheetOpen
        let style = "document.documentElement.style"
        webView?.evaluateJavaScript("\(style).setProperty('--size-titlebar', '\(fullScreen ? 0 : titleStrip.frame.height)px');"
            + "\(style).setProperty('--size-sidebar-compact', '\(fullScreen ? 60 : 84)px')")
    }

    func windowWillEnterFullScreen(_ notification: Notification) { fitTitleBar(fullScreen: true) }
    func windowWillExitFullScreen(_ notification: Notification) { fitTitleBar(fullScreen: false) }

    @objc func openChat() {
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openChat()
        return false
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if hubReady {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { webView.load(URLRequest(url: self.chatURL, cachePolicy: .reloadIgnoringLocalCacheData)) }
        }
    }

    // Links to other sites (such as the page with Muse's key) open in the browser, not in the chat window.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        // A clicked link always opens in the browser, so the chat itself is never replaced.
        if let url = action.request.url, url.scheme != "about",
           action.navigationType == .linkActivated || url.host != chatURL.host || url.port != chatURL.port {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if hubReady { webView.load(URLRequest(url: chatURL, cachePolicy: .reloadIgnoringLocalCacheData)) }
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

MainActor.assumeIsolated {
    let delegate = AppDelegate()
    NSApplication.shared.delegate = delegate
    NSApplication.shared.run()
}
