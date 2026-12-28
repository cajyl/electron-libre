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
        /// L'envoi, puis la mesure : la voiture peut se taire des heures en roulant, et le serveur envoyer quand même (24/12/2026).
        /// `measured` manque sur un serveur plus ancien.
        var updated: Date?
        var measured: Date? = nil
    }

    var name: String
    var startSOC: Double
}

extension TripAttributes.ContentState {
    init(_ d: Glance.Drive, soc: Double, range: Double?, measured: Date?) {
        self.init(soc: d.soc ?? soc, rangeKM: d.range_km ?? range, line: d.line, sub: d.sub, tone: d.tone,
                  arriveSOC: d.arrive_soc, eta: Fmt.date(d.eta), updated: Date(), measured: measured)
    }

    /// Des chiffres trop vieux pour être dits comme si on venait de les mesurer : iOS n'a plus rien reçu (`stale`), ou la voiture n'a
    /// rien donné depuis un moment. Rend alors quoi dire à la place de la prévision.
    func late(stale: Bool, at now: Date = .now) -> (title: String, detail: String)? {
        guard stale || measured.map({ now.timeIntervalSince($0) > Glance.Drive.staleAfter }) == true else { return nil }
        let title = measured.map { "Relevé \(Fmt.moment($0, at: now))" } ?? updated.map { "Sans nouvelle depuis \(Fmt.since($0, at: now))" } ?? "Sans nouvelle"
        // un arrêt conseillé reste utile, une arrivée prévue avec un % ne l'est plus
        return (title, tone == "ok" || arriveSOC != nil ? "La voiture n'envoie plus rien pour l'instant" : line)
    }
}
#endif
