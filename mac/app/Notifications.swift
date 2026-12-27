import AppKit
import UserNotifications

// What the owner is told while the window is in the background.
extension AppDelegate {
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
}
