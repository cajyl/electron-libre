import Foundation

/// Les clés des messages entre l'iPhone et la montre. La montre n'est pas sur Tailscale : l'iPhone lui donne le
/// dernier résumé (contexte d'application) et fait pour elle ce qu'elle demande (message avec réponse).
enum WatchKeys {
    static let glance = "glance"      // Data : Glance en JSON
    static let forget = "forget"      // Bool : l'iPhone n'a plus de serveur, ou un autre
    static let forgotten = "forgotten"  // Date : quand il a quitté l'ancien, à l'heure de l'iPhone ; jointe à chaque résumé
    static let sent = "sent"          // Date : quand l'iPhone a envoyé ce résumé
    static let action = "action"      // String : climate, limit, refresh
    static let pct = "pct"            // Int : nouvelle limite de charge
    static let ok = "ok"              // Bool
    static let detail = "detail"      // String : ce qui s'est passé, en clair
    static let climate = "climate"
    static let climateStop = "climateStop"
    static let lights = "lights"
    static let horn = "horn"
    static let limit = "limit"
    static let refresh = "refresh"
}

/// Ce que la montre retient d'un message de l'iPhone. iOS garde les envois en attente et ne remet que le dernier contexte : un résumé
/// de l'ancien serveur peut arriver après l'oubli, et l'oubli lui-même être remplacé par le premier résumé du nouveau. L'heure de
/// l'oubli voyage donc avec chaque résumé, et la montre la garde (24/12/2026).
enum WatchMail {
    /// L'heure d'un oubli que la montre ne connaît pas encore.
    static func newForget(_ info: [String: Any], known: Date, now: Date = .now) -> Date? {
        guard let at = info[WatchKeys.forgotten] as? Date ?? (info[WatchKeys.forget] as? Bool == true ? now : nil), at > known else { return nil }
        return at
    }

    /// Faux : ce résumé date d'avant l'oubli. Sans heure d'envoi (appli iPhone plus ancienne), c'est l'heure du serveur qui compte.
    static func isCurrent(_ info: [String: Any], updated: String?, forgotten: Date) -> Bool {
        (info[WatchKeys.sent] as? Date ?? Fmt.date(updated) ?? .distantPast) > forgotten
    }
}
