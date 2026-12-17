import AppKit
import ServiceManagement
import UserNotifications
import WebKit

// The app follows the Mac's language: Korean or English.
let korean = Locale.preferredLanguages.first?.hasPrefix("ko") ?? false
func t(_ en: String, _ ko: String) -> String { korean ? ko : en }

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate,
    WKScriptMessageHandler, UNUserNotificationCenterDelegate {
    let home = FileManager.default.homeDirectoryForCurrentUser
    var tool: URL { home.appending(path: ".local/bin/agent-chat") }
    var logURL: URL { home.appending(path: ".agent-chat/server.log") }
    var chatURL = URL(string: "http://127.0.0.1:8000")!
    var server: Process?
    var serverInput: Pipe?
    var quitting = false
    var statusItem: NSStatusItem!
    var window: NSWindow?
    var hubReady = false
    var webView: WKWebView? { window?.contentView as? WKWebView }
    var launchedAtLogin = false

    func applicationWillFinishLaunching(_ notification: Notification) {
        let event = NSAppleEventManager.shared().currentAppleEvent
        launchedAtLogin = event?.eventID == kAEOpenApplication
            && event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        chatURL = URL(string: "http://127.0.0.1:\(readPort())")!
        UNUserNotificationCenter.current().delegate = self
        addMenus()
        makeWindow()
        // At login the app starts quietly in the menu bar; the chat keeps running for notifications.
        if !launchedAtLogin { openChat() }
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
        showWaiting(t("Setting up Agent Chat… The first time, this downloads Python and takes about a minute.",
                      "Agent Chat 준비 중… 처음에는 Python을 내려받느라 1분쯤 걸려요."))
        let log = openLog()
        let status = await Task.detached {
            let process = Process()
            process.executableURL = resources.appending(path: "uv")
            process.arguments = ["tool", "install", "--force", "--constraints",
                                 resources.appending(path: "constraints.txt").path,
                                 resources.appending(path: "agent-chat").path]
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
            showAlert(t("The chat hub could not start", "채팅 허브를 시작하지 못했어요"), error.localizedDescription)
            return
        }
        server = process
        serverInput = input
        showWaiting(t("Starting the chat…", "채팅을 시작하는 중…"))
        Task { await waitForHub(process) }
    }

    // Shows the chat only once our hub answers, never another program that happens to use the port.
    func waitForHub(_ process: Process) async {
        let probe = chatURL.appending(path: "api/agents")
        while process.isRunning {
            if let (data, response) = try? await URLSession.shared.data(from: probe),
               (response as? HTTPURLResponse)?.statusCode == 200,
               (try? JSONSerialization.jsonObject(with: data)) is [Any] {
                hubReady = true
                webView?.load(URLRequest(url: chatURL))
                return
            }
            try? await Task.sleep(for: .milliseconds(300))
        }
    }

    func showWaiting(_ text: String) {
        hubReady = false
        let html = "<meta name='color-scheme' content='light dark'>"
            + "<body style='font:15px -apple-system;color:#8a867d;display:grid;place-items:center;"
            + "height:90vh;margin:0'><p style='max-width:420px;text-align:center'>\(text)</p></body>"
        webView?.loadHTMLString(html, baseURL: nil)
    }

    func serverStopped() {
        if quitting { return }
        let log = (try? String(contentsOf: logURL, encoding: .utf8)) ?? ""
        let tail = log.split(separator: "\n").suffix(6).joined(separator: "\n")
        let alert = NSAlert()
        alert.messageText = t("The chat hub stopped", "채팅 허브가 멈췄어요")
        let port = chatURL.port ?? 8000
        alert.informativeText = tail.contains("address already in use")
            ? t("Another program is using port \(port). Quit that program and press Restart, or put a free port "
                + "such as `port = 8100` in ~/.agent-chat/config.toml and reopen Agent Chat.",
                "다른 프로그램이 \(port)번 포트를 쓰고 있어요. 그 프로그램을 끄고 다시 시작을 누르거나, "
                + "~/.agent-chat/config.toml에 `port = 8100`처럼 빈 포트를 적고 Agent Chat을 다시 여세요.")
            : t("Press Restart. If it stops again, press Reinstall to set up the chat command again; "
                + "the chat and its agents are kept.\n\nLast lines of ~/.agent-chat/server.log:\n",
                "다시 시작을 누르세요. 또 멈추면 다시 설치를 눌러 채팅 명령을 새로 설치하세요. "
                + "대화와 에이전트는 그대로 남아요.\n\n~/.agent-chat/server.log 마지막 줄:\n") + tail
        alert.addButton(withTitle: t("Restart", "다시 시작"))
        alert.addButton(withTitle: t("Reinstall", "다시 설치"))
        alert.addButton(withTitle: t("Quit", "종료"))
        NSApp.activate()
        switch alert.runModal() {
        case .alertFirstButtonReturn:
            startServer()
        case .alertSecondButtonReturn:
            try? FileManager.default.removeItem(at: home.appending(path: ".agent-chat/installed-version"))
            Task { if await installTool() { startServer() } }
        default:
            NSApp.terminate(nil)
        }
    }

    func showAlert(_ title: String, _ text: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        NSApp.activate()
        alert.runModal()
    }

    func addMenus() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(systemSymbolName: "bubble.left.and.bubble.right",
                                           accessibilityDescription: "Agent Chat")
        let menu = NSMenu()
        menu.addItem(withTitle: t("Open Chat", "채팅 열기"), action: #selector(openChat), keyEquivalent: "o")
        let login = menu.addItem(withTitle: t("Open at Login", "로그인 시 열기"), action: #selector(toggleLogin(_:)),
                                 keyEquivalent: "")
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(.separator())
        menu.addItem(withTitle: t("Quit Agent Chat", "Agent Chat 종료"), action: #selector(NSApplication.terminate(_:)),
                     keyEquivalent: "q")
        statusItem.menu = menu

        // A menu-bar app has no visible main menu, but these shortcuts still need one.
        let app = NSMenu()
        app.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        app.addItem(withTitle: "Quit Agent Chat", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        NSApp.mainMenu = NSMenu()
        for submenu in [app, edit] {
            let item = NSMenuItem()
            item.submenu = submenu
            NSApp.mainMenu?.addItem(item)
        }
    }

    @objc func toggleLogin(_ item: NSMenuItem) {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            showAlert(t("Could not change Open at Login", "로그인 시 열기를 바꾸지 못했어요"), error.localizedDescription)
        }
        item.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }

    // The page reports agents' results; while the window is in the background they become
    // Mac notifications and a dot on the menu bar icon.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        let unread = body["unread"] as? Int ?? 0
        statusItem.button?.image = NSImage(systemSymbolName: unread > 0 ? "bubble.left.and.bubble.right.fill"
                                                                         : "bubble.left.and.bubble.right",
                                           accessibilityDescription: "Agent Chat")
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
        Task { @MainActor in self.openChat() }
        completionHandler()
    }

    // The page asks before making a new Muse key or disconnecting it.
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: t("Cancel", "취소"))
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func makeWindow() {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "chat")
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 680),
                           styleMask: [.titled, .closable, .miniaturizable, .resizable],
                           backing: .buffered, defer: false)
        win.title = "Agent Chat"
        win.contentView = web
        win.isReleasedWhenClosed = false
        win.center()
        win.setFrameAutosaveName("AgentChat")
        window = win
        showWaiting(t("Starting the chat…", "채팅을 시작하는 중…"))
    }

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
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { webView.load(URLRequest(url: self.chatURL)) }
        }
    }

    // Links to other sites (such as Tailscale's approval page) open in the browser, not in the chat window.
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
        if hubReady { webView.load(URLRequest(url: chatURL)) }
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        guard let server, server.isRunning else { return }
        server.terminate()
        // The hub turns the public Muse address off on its way out, which takes a few seconds.
        let deadline = Date().addingTimeInterval(8)
        while server.isRunning && Date() < deadline { usleep(50_000) }
        if server.isRunning { kill(server.processIdentifier, SIGKILL) }
    }
}

MainActor.assumeIsolated {
    let delegate = AppDelegate()
    NSApplication.shared.delegate = delegate
    NSApplication.shared.run()
}
