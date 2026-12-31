import AppKit
import ServiceManagement
import UserNotifications
import WebKit

// The chat's page: how it comes into the window, and what it and the app tell each other.
extension AppDelegate {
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
                _ = await ask(t("Could not change “Open at Login”", "“Mac 켤 때 같이 열기”를 못 바꿨어요"), error.localizedDescription,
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

    // The page says a word about its buttons and sheets before it has finished, so what an earlier one said ends here.
    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        pagePort = nil
        listening?.end("")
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
                _ = await ask(t("The update didn't work", "업데이트를 못 했어요"), problem, [t("OK", "확인")])
            }
        }
        if let holes = body["holes"] as? [Any] {
            titleStrip?.holes = holes.compactMap { $0 as? [Double] }.filter { $0.count == 4 }
                .map { NSRect(x: $0[0], y: $0[1], width: $0[2], height: $0[3]) }
        }
        if let what = body["listen"] { listen(what) }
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
}
