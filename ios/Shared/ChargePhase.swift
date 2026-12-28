import SwiftUI

/// Où en est la charge : la même réponse partout (Dynamic Island, écran verrouillé, widgets, montre, appli).
///
/// Demande d'Augustin du 22/12/2026, après une borne qui ne donnait rien : « être certain de quand ça marche et quand ça ne
/// marche pas ». D'où une règle : le bleu et l'éclair ne s'allument que si la voiture dit qu'elle charge **et** que la
/// nouvelle est récente. Branchée, c'est une prise blanche ; sans courant, un éclair barré rouge ; sans nouvelle, un point
/// d'interrogation ambre.
enum ChargePhase: String {
    case plugged, waiting, charging, stopped, planned, ended, silent

    /// `status` et `tone` : ce que dit le serveur ; `charging` : le dernier état de la voiture (vieux serveurs) ;
    /// `stale` : l'information est trop vieille pour affirmer que ça charge.
    init(status: String?, tone: String?, charging: Bool, stale: Bool = false) {
        switch status {
        case "charging": self = stale ? .silent : .charging
        case "waiting": self = tone == "wait" ? .waiting : .stopped
        case "error": self = .stopped
        case "planned": self = .planned
        case "ended": self = .ended
        case "silent": self = .silent
        default: self = !charging ? .plugged : stale ? .silent : .charging
        }
    }

    var symbol: String {
        switch self {
        case .plugged, .waiting: "powerplug.fill"
        case .charging: "bolt.fill"
        case .stopped: "bolt.slash.fill"
        case .planned: "clock.fill"
        case .ended: "checkmark.circle.fill"
        case .silent: "questionmark.circle.fill"
        }
    }

    /// La couleur du texte qui l'accompagne : une seule est bleue.
    var color: Color {
        switch self {
        case .charging: Look.chargeIce
        case .stopped: Look.red
        case .silent: Look.doubt
        default: .white
        }
    }

    /// Le courant passe, ou a fini de passer : la voiture et ses cellules sont allumées. L'éclair, lui, ne dit que « en charge ».
    var powered: Bool { self == .charging || self == .ended }

    /// Le pictogramme : la matière de l'énergie quand le courant passe, sinon la couleur du texte.
    var light: AnyShapeStyle { self == .charging ? AnyShapeStyle(Look.energyGlyph) : AnyShapeStyle(color) }

    var title: String {
        switch self {
        case .plugged: "Branchée"
        case .waiting: "Branchée"
        case .charging: "En charge"
        case .stopped: "Ne charge pas"
        case .planned: "Programmée"
        case .ended: "Terminée"
        case .silent: "Sans nouvelle"
        }
    }

    /// Ce qu'il faut savoir ou faire, en une ligne courte.
    func advice(seen: Date?) -> String? {
        switch self {
        case .waiting: "Attend le courant de la borne"
        case .stopped: "Aucun courant : change de prise ou de borne"
        case .planned: "Démarre à l'heure réglée dans la voiture"
        case .ended: "Tu peux la débrancher"
        case .silent: seen.map { "Dernière nouvelle \(Fmt.moment($0)) : à vérifier" } ?? "À vérifier"
        default: nil
        }
    }
}

extension Glance {
    /// Au-delà, un résumé gardé (widget, montre, serveur injoignable) ne peut plus affirmer que ça charge.
    static let chargeStaleAfter: TimeInterval = 40 * 60
    /// Et au-delà, plus rien de son branchement : arrêtée, programmée ou terminée, elle a pu repartir depuis.
    static let plugStaleAfter: TimeInterval = 6 * 3600

    /// Depuis combien de temps ce résumé est arrivé.
    private func waited(at date: Date) -> TimeInterval { Fmt.date(updated_at).map { date.timeIntervalSince($0) } ?? 0 }

    /// Où en est la charge à l'instant `date` ; nil quand la voiture n'est pas branchée.
    func phase(at date: Date = .now) -> ChargePhase? {
        guard car.plugged == true || car.charging == true || charge?.status == "silent" else { return nil }
        let old = waited(at: date)
        if old > Glance.plugStaleAfter { return .silent }
        return ChargePhase(status: charge?.status, tone: charge?.speed_tone, charging: car.charging == true, stale: old > Glance.chargeStaleAfter)
    }

    /// La dernière nouvelle de la voiture, pour « Sans nouvelle depuis ».
    var lastNews: Date? { Fmt.date(charge?.seen) ?? measured ?? Fmt.date(updated_at) }

    /// La grande phrase de l'accueil, telle qu'on peut encore la dire. Le serveur l'écrit pour l'instant où il répond : gardée
    /// quand il ne répond plus, elle affirmait « En charge » neuf heures plus tard (24/12/2026).
    /// `loading` : la suite arrive, on ne fait pas passer un simple retour dans l'appli pour une panne.
    func phrase(at date: Date = .now, loading: Bool = false) -> Brief {
        if waited(at: date) > Glance.chargeStaleAfter {
            if loading { return charge != nil || drive != nil ? Brief(title: "Mise à jour…", detail: nil, tone: "ok") : brief }
            return Brief(title: "Sans nouvelle depuis \(Fmt.since(Fmt.date(updated_at), at: date)).",
                         detail: "Ton serveur ne répond pas : ce que tu vois date de là.", tone: "warn")
        }
        if let d = drive {
            guard let m = measured, date.timeIntervalSince(m) > Drive.staleAfter else { return Brief(title: d.line, detail: d.sub, tone: d.tone) }
            return Brief(title: "Relevé \(Fmt.moment(m, at: date)), rien depuis.", detail: d.lateDetail, tone: "ok")
        }
        return brief
    }
}

extension Glance.Drive {
    /// En roulant, la voiture peut se taire longtemps : au-delà, ses chiffres se disent avec leur heure, et plus d'arrivée prévue.
    static let staleAfter: TimeInterval = 20 * 60

    /// Ce qui reste vrai quand les chiffres ont vieilli : un arrêt conseillé, pas une heure d'arrivée.
    var lateDetail: String { tone == "ok" || arrive_soc != nil ? "La voiture n'envoie plus rien pour l'instant." : line }
}

/// L'alarme posée sur cet iPhone, écrite par l'appli pour l'écran verrouillé et la Dynamic Island (le serveur, lui, ne sait
/// pas quel iPhone sonnera).
enum AlarmNote {
    private static let key = "alarmesPosees"
    static func save(_ dates: [Date]) { Server.shared.set(dates.map(\.timeIntervalSince1970), forKey: key) }
    static var next: Date? {
        (Server.shared.array(forKey: key) as? [Double])?.map(Date.init(timeIntervalSince1970:)).filter { $0 > .now }.min()
    }
}
