import AppKit
import UserNotifications
import WebKit

// The app follows the Mac's language: Korean or English.
let korean = Locale.preferredLanguages.first?.hasPrefix("ko") ?? false
func t(_ en: String, _ ko: String) -> String { korean ? ko : en }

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
    /// What the owner says into the microphone, now or last.
    var listening: Listening?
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
    /// Kept, so it stays in the menu bar when the app's folder is moved or replaced meanwhile.
    lazy var symbol = Bundle.main.image(forResource: "MenuIcon")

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

    @objc func quit() {
        NSApp.terminate(nil)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openChat()
        return false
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
