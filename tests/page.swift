// The chat's page in this Mac's WebKit, as the app has it, in a window that nobody sees. test_page.py drives it: a line of JSON
// comes in, one goes out. usage: page URL SCRIPT [app], where SCRIPT runs before the page's own.
import AppKit
import WebKit

/// WebKit draws nothing for a window that is out of sight, and asks the window itself.
final class Unseen: NSWindow {
    override var occlusionState: NSWindow.OcclusionState { .visible }
}

@MainActor
final class Page: NSObject, NSApplicationDelegate, WKScriptMessageHandler {
    let window = Unseen(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800), styleMask: .borderless,
                        backing: .buffered, defer: false)
    var web: WKWebView!
    /// What the page has said to the app.
    var told: [Any] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        let given = CommandLine.arguments
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.inactiveSchedulingPolicy = .none
        config.userContentController.addUserScript(
            WKUserScript(source: given[2], injectionTime: .atDocumentStart, forMainFrameOnly: true))
        if given.contains("app") { config.userContentController.add(self, name: "chat") }
        web = WKWebView(frame: window.contentView!.bounds, configuration: config)
        web.autoresizingMask = [.width, .height]
        window.contentView!.addSubview(web)
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        window.orderFrontRegardless()
        web.load(URLRequest(url: URL(string: given[1])!))
        Thread.detachNewThread {
            while let line = readLine() {
                let asked = try! JSONSerialization.jsonObject(with: Data(line.utf8)) as! [String: Any]
                nonisolated(unsafe) let work = asked
                Task { @MainActor in await self.answer(work) }
            }
            exit(0)
        }
    }

    func answer(_ asked: [String: Any]) async {
        var answer: [String: Any] = [:]
        if let code = asked["js"] as? String {
            do {
                answer["is"] = try await web.callAsyncJavaScript(code, contentWorld: .page) ?? NSNull()
            } catch {
                answer["error"] = (error as NSError).userInfo["WKJavaScriptExceptionMessage"] ?? error.localizedDescription
            }
        } else if let size = asked["size"] as? [Double] {
            window.setContentSize(NSSize(width: size[0], height: size[1]))
        } else if asked["reload"] != nil {
            web.reload()
        } else {
            answer["is"] = told
        }
        if !JSONSerialization.isValidJSONObject(answer) { answer = ["error": "not for JSON: \(answer)"] }
        print(String(decoding: try! JSONSerialization.data(withJSONObject: answer), as: UTF8.self))
        fflush(stdout)
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        told.append(message.body)
    }
}

MainActor.assumeIsolated {
    let page = Page()
    NSApplication.shared.setActivationPolicy(.prohibited)
    NSApplication.shared.delegate = page
    NSApplication.shared.run()
}
