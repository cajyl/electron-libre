import Foundation

/// Les clés des messages entre l'iPhone et la montre. La montre n'est pas sur Tailscale : l'iPhone lui donne le
/// dernier résumé (contexte d'application) et fait pour elle ce qu'elle demande (message avec réponse).
enum WatchKeys {
    static let glance = "glance"      // Data : Glance en JSON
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
