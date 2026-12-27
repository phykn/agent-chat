import AppKit
import WebKit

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

// The window of the chat.
extension AppDelegate {
    func windowDidBecomeKey(_ notification: Notification) { sendState() }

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
}
