#if os(iOS)
import ActivityKit
import Foundation

/// L'activité en direct d'une charge : écran verrouillé, Dynamic Island, et CarPlay sur iOS 26.
struct ChargeAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var soc: Double
        var target: Int?
        var etaTarget: Date?
        var unplugBy: Date?
        var powerKW: Double?
        // serveur du 22/12/2026 au soir : ce que fait vraiment la charge, et ce qu'on pense de sa vitesse
        var status: String? = nil
        var speed: String? = nil
        var tone: String? = nil

        // serveur du 22/12/2026, 22 h : le % au branchement, depuis quand le courant passe, la dernière nouvelle de la voiture
        var startSOC: Double? = nil
        var since: Date? = nil
        var seen: Date? = nil

        /// `stale` : iOS n'a plus rien reçu depuis une demi-heure. Un serveur d'avant, sans `status`, n'ouvrait l'activité
        /// qu'en charge.
        func phase(stale: Bool) -> ChargePhase { ChargePhase(status: status, tone: tone, charging: status == nil, stale: stale) }
    }

    var station: String
    var dc: Bool
}
#endif
