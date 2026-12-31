import AppKit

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
    let atWork = working.count > 3 ? t("\(working.count) AIs working", "AI \(working.count)명 일하는 중")
        : t("\(names) working", "\(names) 일하는 중")
    return questions.prefix(5) + (working.isEmpty ? [] : [MenuLine(title: atWork)])
}

// The menu in the menu bar, and the keys.
extension AppDelegate {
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
}
