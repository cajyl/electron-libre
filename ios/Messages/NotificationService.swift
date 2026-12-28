import AlarmKit
import Foundation
import UserNotifications

/// Lancée par iOS à l'arrivée de chaque message du serveur, même en économie d'énergie et appli fermée (les réveils
/// discrets, eux, sont alors retenus : mesuré le 23/12/2026). Elle fait deux choses : « débranchée » annule l'alarme de
/// débranchement, et le message le dit ; « va la charger » fait sonner l'iPhone (`ring`, seulement si l'utilisateur l'a
/// demandé).
final class NotificationService: UNNotificationServiceExtension {
    private var done: ((UNNotificationContent) -> Void)?
    private var content: UNNotificationContent?

    override func didReceive(_ request: UNNotificationRequest, withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        done = contentHandler
        content = request.content
        let el = request.content.userInfo["el"] as? [String: Any]
        if let ring = el?["ring"] as? [String: Any], let until = ring["until"] as? Double, until > Date().timeIntervalSince1970 {
            Task {
                do {
                    try await ChargeAlarm.ring(ring["title"] as? String ?? request.content.title, quiet: ring["quiet"] as? Bool == true, trial: ring["trial"] as? Bool == true)
                    contentHandler(request.content)
                } catch {  // le message part quand même, avec son bruit habituel
                    let m = request.content.mutableCopy() as? UNMutableNotificationContent
                    m?.body += "\niOS n'a pas laissé sonner l'alarme."
                    contentHandler(m ?? request.content)
                }
            }
            return
        }
        guard el?["unplugged"] as? Bool == true, let m = request.content.mutableCopy() as? UNMutableNotificationContent else {
            contentHandler(request.content)
            return
        }
        var hours: [String] = []
        for a in (try? AlarmManager.shared.alarms) ?? [] where !ChargeAlarm.isMine(a.id) && (try? AlarmManager.shared.cancel(id: a.id)) != nil {
            if case .fixed(let d)? = a.schedule, d > .now { hours.append(Self.hour(d)) }
        }
        let text = hours.first.map { "L'alarme de \($0) est annulée." }
        if el?["alarm"] as? Bool == true {  // envoyé exprès pour l'alarme : son texte disait d'ouvrir l'appli
            m.body = text ?? "L'alarme est annulée."
        } else if let text {
            m.body += (m.body.isEmpty ? "" : "\n") + text
        }
        contentHandler(m)
    }

    /// « 7 h 45 », « 8 h »
    private static func hour(_ d: Date) -> String {
        let c = Calendar.current.dateComponents([.hour, .minute], from: d), m = c.minute ?? 0
        return "\(c.hour ?? 0)\u{00A0}h" + (m == 0 ? "" : String(format: "\u{00A0}%02d", m))
    }

    override func serviceExtensionTimeWillExpire() {
        if let done, let content { done(content) }
    }
}
