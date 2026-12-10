#if os(iOS)
import ActivityKit
import Foundation

/// Le trajet en direct (10/12/2026) : écran verrouillé, Dynamic Island, la montre (Smart Stack) et CarPlay sur iOS 26.
/// Le serveur le démarre quand il voit la voiture rouler, le tient à jour et le clôt ; l'appli peut aussi le démarrer
/// elle-même (ouverte en roulant, ou par le raccourci « Je prends la voiture »).
/// Les noms des champs sont ceux que le serveur envoie (chargeplan/push.py, `trip_view`) : ne pas les renommer.
struct TripAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var soc: Double
        var rangeKM: Double?
        /// La ligne utile, choisie par le serveur : « Arrivée à Chamrousse vers 18 h 40 avec 42 % », « Arrêt conseillé... »
        var line: String
        var sub: String?
        /// ok, warn ou bad
        var tone: String
        var arriveSOC: Double?
        var eta: Date?
        var updated: Date?
    }

    var name: String
    var startSOC: Double
}

extension TripAttributes.ContentState {
    init(_ d: Glance.Drive, soc: Double, range: Double?) {
        self.init(soc: d.soc ?? soc, rangeKM: d.range_km ?? range, line: d.line, sub: d.sub, tone: d.tone,
                  arriveSOC: d.arrive_soc, eta: Fmt.date(d.eta), updated: Date())
    }
}
#endif
