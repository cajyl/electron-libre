import Foundation

/// La réponse de `GET /api/v1/glance` (contrat stable, voir docs/API.md du serveur).
struct Glance: Codable, Equatable {
    struct Car: Codable, Equatable {
        var soc: Double?
        var range_km: Double?
        var plugged: Bool?
        var charging: Bool?
        var power_kw: Double?
        var place: String?
        var age_min: Double?
        var mileage_km: Double?
        var inside_temp: Double?
        var outside_temp: Double?
        var hvac: String?
        var lat: Double?
        var lon: Double?
        /// Âge de la position, en minutes : la voiture l'envoie surtout en se garant (21/12/2026). Absent d'un serveur plus ancien.
        var gps_age_min: Double?
        /// Ce qu'on peut affirmer de la clim (8/12/2026) : on, on_stale, starting, stopping, off ; nil si on ne sait rien.
        var hvac_state: String?
        var hvac_label: String?
        var hvac_ts: String?

        /// La clim tourne ou vient d'être lancée : le bouton s'allume. Serveur plus ancien : le dernier état brut.
        var climateOn: Bool { hvac_state.map { $0 == "on" || $0 == "starting" } ?? (hvac == "on") }
        /// On peut proposer de l'arrêter (ou de renvoyer l'arrêt, pas encore confirmé).
        var climateStoppable: Bool {
            hvac_state.map { ["on", "on_stale", "starting", "stopping"].contains($0) } ?? (hvac == "on")
        }
        /// Le nom du bouton, selon ce qu'on sait.
        var climateTitle: String {
            switch hvac_state {
            case "on": return "Clim en marche"
            case "starting": return "Clim lancée"
            case "stopping": return "Arrêt demandé"
            default: return hvac_state == nil && hvac == "on" ? "Clim en marche" : "Clim"
            }
        }
    }

    struct Charge: Codable, Equatable {
        var station: String?
        var dc: Bool?
        var started: String?
        var start_soc: Double?
        var target_pct: Int?
        var eta_target: String?
        var eta_full: String?
        var unplug_by: String?
        var unplug_reason: String?
        /// Le rappel de débranchement (serveur du 22/12/2026) : la session, le choix fait, l'heure programmée.
        var id: Int?
        var remind: String?
        var remind_at: String?
        /// La vérité sur la charge (serveur du 22/12/2026 au soir) : charging, waiting (branchée, aucun courant),
        /// planned (programmée), ended, error, silent (elle chargeait, plus de nouvelles) ; et sa vitesse, mesurée ou estimée.
        var status: String? = nil
        /// Depuis quand le courant passe, et la dernière nouvelle de la voiture (serveur du 22/12/2026, 22 h).
        var since: String? = nil
        var seen: String? = nil
        var speed_kw: Double? = nil
        var speed_max_kw: Double? = nil
        var expected_kw: Double? = nil
        var speed_label: String? = nil
        var speed_tone: String? = nil
        /// L'heure de rappel proposée : avant l'heure limite, au matin, ou à l'objectif.
        var remind_suggestion: Suggestion? = nil
        /// Quand l'iPhone peut sonner comme un réveil (serveur du 23/12/2026) ; vide une fois la voiture débranchée.
        var alarms: [Alarm]? = nil

        struct Alarm: Codable, Equatable {
            var at: String
            var why: String
        }

        struct Suggestion: Codable, Equatable {
            var at: String
            var label: String
            var query: String
        }

        /// Branchée, mais rien ne passe (les premières minutes, elle attend encore le courant : `ChargePhase.waiting`).
        var stuck: Bool { (status == "waiting" && speed_tone != "wait") || status == "error" }
        /// « 6,8 kW », « < 2,1 kW », « 0 kW ».
        var speedText: String? {
            if stuck { return "0 kW" }
            if let s = status, s != "charging" { return nil }
            if let v = speed_kw { return Self.kw(v) }
            return speed_max_kw.map { "< " + Self.kw($0) }
        }
        /// Ce qu'il faut en penser : « normal pour cette borne », « très lente (7,4 kW attendus) ».
        var speedNote: String? {
            guard let l = speed_label else { return nil }
            guard let i = l.firstIndex(of: ",").map({ l.index($0, offsetBy: 1) }), l.contains("kW,") else { return l.capitalizedFirstLetter }
            // la virgule d'après le nombre, pas celle du nombre (« environ 6,8 kW, normal »)
            let tail = (l.range(of: "kW,").map { String(l[$0.upperBound...]) } ?? String(l[i...])).trimmingCharacters(in: .whitespaces)
            // « environ 5,2 kW, au lieu de 11 kW » : sans le début, il faut un sujet
            if tail.hasPrefix("au lieu de ") { return tail.dropFirst("au lieu de ".count) + " attendus" }
            return tail.capitalizedFirstLetter
        }
        /// Le nom de la borne ; le serveur écrit « borne inconnue » quand il ne l'a pas reconnue.
        var stationName: String? { station == "borne inconnue" ? "Borne inconnue" : station }
        static func kw(_ v: Double) -> String { "\(Fmt.num(v, v < 10 && v != v.rounded() ? 1 : 0)) kW" }
    }

    struct Brief: Codable, Equatable {
        var title: String
        var detail: String?
        var tone: String
    }

    struct Trip: Codable, Equatable {
        var title: String
        var depart: String?
        /// L'heure de `depart` est supposée : elle ne s'affiche pas (serveur du 24/12/2026).
        var all_day: Bool? = nil
        var soc_needed: Double?
        var verdict: String?
        var headline: String?
    }

    struct Favorite: Codable, Equatable, Identifiable {
        var id_station: String
        var name: String
        var rank: Int
        var distance_km: Double?
        var free: Int
        var total: Int
        var eur_kwh: Double?
        /// L'état par type de prise (serveur du 22/12/2026 au soir), la plus rapide d'abord.
        var plugs: [Plug]? = nil
        var id: String { id_station }
    }

    /// « Mes bornes » en une vue : toutes les favorites à portée, et l'âge de leur état.
    struct Favorites: Codable, Equatable {
        var stations: [Favorite]
        var age_min: Double?
        var far: Int?
        /// Quand l'iPhone l'a reçu à part du résumé (bouton « rafraîchir », widget) : l'âge compte à partir de là. Jamais envoyé.
        var received: String? = nil
    }

    /// La météo à la voiture (le serveur l'ajoute depuis le 8/12/2026 ; la voiture ne donne pas la température dehors).
    struct Weather: Codable, Equatable {
        var temp: Double?
        var label: String?
        var icon: String?
        var trend: String?
        var min: Double?
        var max: Double?

        /// Le pictogramme d'Apple pour l'icône du serveur.
        var symbol: String {
            switch icon {
            case "clair": return "sun.max"
            case "lune": return "moon.stars"
            case "nuage-soleil": return "cloud.sun"
            case "brouillard": return "cloud.fog"
            case "pluie": return "cloud.rain"
            case "neige": return "cloud.snow"
            case "orage": return "cloud.bolt"
            default: return "cloud"
            }
        }
    }

    /// La voiture roule (serveur du 10/12/2026) : la ligne la plus utile pour qui conduit, choisie par le serveur
    /// (arrivée prévue, arrêt conseillé, borne la plus proche, de quoi rentrer, autonomie).
    struct Drive: Codable, Equatable {
        var since: String?
        var km: Double?
        var start_soc: Double?
        var soc: Double?
        var range_km: Double?
        var kwh_100: Double?
        var line: String
        var sub: String?
        var tone: String
        var dest: String?
        var arrive_soc: Double?
        var eta: String?
        var source: String?
    }

    /// La voiture est-elle relevée (serveur du 16/12/2026) ? Sinon, quoi faire : compte Renault à relier ou à
    /// reconnecter, Renault en panne ou qui limite les demandes.
    struct Health: Codable, Equatable {
        var vehicle: String
        var text: String?
        var checked_min: Int?
        var needsAttention: Bool { vehicle != "ok" && text != nil }
    }

    var v: Int
    var updated_at: String
    var name: String
    var car: Car
    var limit_pct: Int?
    /// La limite conseillée en ce moment, et pourquoi (serveur du 22/12/2026).
    struct LimitAdvice: Codable, Equatable { var pct: Int; var why: String }
    var limit_advice: LimitAdvice? = nil
    var charge: Charge?
    var brief: Brief
    var next_trip: Trip?
    var favorite: Favorite?
    var favorites: Favorites? = nil
    /// Le courant passe : la seule situation où tout s'allume en bleu.
    var charging: Bool { phase() == .charging }
    var weather: Weather?
    var drive: Drive? = nil
    var health: Health? = nil
    /// Prix TTC ou hors taxe (serveur du 23/12/2026) : voir `Prices`.
    struct Prices: Codable, Equatable { var ht: Bool; var vat_rate: Double }
    var prices: Prices? = nil

    /// Daté de son arrivée, à l'heure de l'iPhone : un serveur dont l'horloge retarde de 40 min affichait « Sans nouvelle » sans fin. Ses
    /// âges sont comptés avec la même horloge : l'écart leur revient. Ses heures restent telles quelles (celle où le tarif change
    /// n'est pas décalée, elle), et l'écart se dit. `asked` : le départ de la demande ; une réponse lente n'accuse pas l'horloge.
    func received(at date: Date = .now, asked: Date? = nil) -> Glance {
        var g = self
        g.updated_at = Self.iso8601(date)
        guard let there = Fmt.date(updated_at) else { return g }
        let gap = date.timeIntervalSince(there) / 60
        guard abs(gap) >= 1 else { return g }
        let real = { (age: Double?) in age.map { max(0, $0 + gap) } }
        g.car.age_min = real(car.age_min)
        g.car.gps_age_min = real(car.gps_age_min)
        g.favorites?.age_min = real(favorites?.age_min)
        if abs(gap) >= 5, health?.needsAttention != true, date.timeIntervalSince(asked ?? date) < 20 {
            g.health = Health(vehicle: "horloge", text: "L'horloge de ton serveur \(gap > 0 ? "retarde" : "avance") de \(Fmt.duration(Int(abs(gap)))) sur "
                              + "celle de cet iPhone : les heures de fin de charge et les alarmes peuvent être fausses.", checked_min: nil)
        }
        return g
    }

    /// Un âge reçu avec le résumé, tel qu'il est à l'instant `date` : celui donné par le serveur, plus le temps écoulé depuis sa
    /// réponse. Un résumé gardé (serveur injoignable, widget) ne prétend plus dater d'il y a 5 min une heure plus tard (10/12/2026) ;
    /// une seule fonction pour tous les âges (24/12/2026).
    func aged(_ minutes: Double?, at date: Date = .now) -> Double? {
        guard let minutes else { return nil }
        guard let sent = Fmt.date(updated_at) else { return minutes }
        return minutes + max(0, date.timeIntervalSince(sent) / 60)
    }
    var ageNow: Double? { aged(car.age_min) }

    /// L'heure de la mesure : quand la voiture a donné ces chiffres, pas quand le serveur les a envoyés.
    var measured: Date? {
        guard let a = car.age_min, let sent = Fmt.date(updated_at) else { return nil }
        return sent.addingTimeInterval(-a * 60)
    }

    /// Quand l'état de mes bornes a été vu.
    var stationsSeen: Date? { favorites?.seen(updated_at) }

    /// Exemple pour les aperçus et les widgets avant le premier relevé.
    static let sample = Glance(
        v: 1, updated_at: "2026-12-07T10:00:00+00:00", name: "Scénic E-Tech",
        car: Car(soc: 62, range_km: 245, plugged: false, charging: false, power_kw: nil, place: "à la maison",
                 age_min: 12, mileage_km: 18420, inside_temp: 14, outside_temp: 3, hvac: "off"),
        limit_pct: 100, charge: nil,
        brief: Brief(title: "Tranquille jusqu'à dimanche soir.", detail: "À ton rythme, tu passeras sous 20 % lundi.", tone: "ok"),
        next_trip: nil,
        favorite: Favorite(id_station: "FRDEMO0000001", name: "Parking du Marché", rank: 1,
                           distance_km: 0.4, free: 1, total: 2, eur_kwh: 0.37),
        favorites: demoFavorites,
        weather: Weather(temp: 3, label: "couvert", icon: "nuage", trend: nil, min: 1, max: 6))

    /// Le mode démo (adresse « demo ») : une charge en cours, pour essayer l'appli sans serveur (et pour la relecture
    /// d'Apple, qui ne peut pas joindre un serveur privé). Heures calculées à partir de maintenant.
    static var demo: Glance {
        let iso = ISO8601DateFormatter()
        let at = { (min: Double) in iso.string(from: Date().addingTimeInterval(min * 60)) }
        return Glance(
            v: 1, updated_at: at(0), name: "Scénic E-Tech",
            car: Car(soc: 64, range_km: 262, plugged: true, charging: true, power_kw: 21.4, place: "à la borne",
                     age_min: 1, mileage_km: 18505, inside_temp: 12, outside_temp: 2, hvac: "off",
                     lat: Demo.center.lat, lon: Demo.center.lon, gps_age_min: 38),
            limit_pct: 80,
            charge: Charge(station: "Parking du Marché", dc: true, started: at(-34), start_soc: 41, target_pct: 80,
                           eta_target: at(26), eta_full: at(118), unplug_by: at(31),
                           unplug_reason: "facturé à la minute : jusqu'à 80 %, au-delà le kWh coûterait \(Fmt.eur(0.39))", id: 1,
                           status: "charging", since: at(-34), seen: at(-1), speed_kw: 21.4, expected_kw: 24, speed_label: "environ 21,4 kW, normal pour cette borne",
                           speed_tone: "ok", remind_suggestion: .init(at: at(26), label: "À \(Fmt.hm(at(26))), quand l'objectif sera atteint", query: "at=target")),
            brief: Brief(title: "En charge, 80 % vers \(Fmt.hm(at(26))).", detail: "Batterie suffisante pour vendredi soir.",
                         tone: "charge"),
            next_trip: Trip(title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendOut), soc_needed: 38, verdict: "ok",
                            headline: "Aller-retour sans recharger, il restera 26 %."),
            favorite: Favorite(id_station: "FRDEMO0000001", name: "Parking du Marché", rank: 1,
                               distance_km: 0.4, free: 0, total: 2, eur_kwh: 0.37),
            favorites: demoFavorites,
            weather: Weather(temp: 2, label: "nuageux", icon: "nuage-soleil", trend: "pluie vers 18 h", min: -1, max: 5))
    }

    private static let demoStart = Date()
    private static func iso8601(_ d: Date) -> String { ISO8601DateFormatter().string(from: d) }

    /// Les autres états de la charge, pour les essais (`demoCharge` : waiting, stopped, silent, planned, ended, pleine, lente ; perime : en charge, puis plus rien ne
    /// parvient à l'activité en direct).
    static func demoCharge(_ state: String?) -> Glance {
        var g = demo
        if let s = Double(Server.shared.string(forKey: "demoAlarme") ?? "") {  // essai de l'alarme : sonner dans n secondes, 0 : débranchée
            // et la débrancher au bout de `demoDebranche` secondes, pour voir l'alarme s'annuler
            if s <= 0 || Double(Server.shared.string(forKey: "demoDebranche") ?? "").map({ -demoStart.timeIntervalSinceNow > $0 }) == true {
                g.charge = nil; g.car.plugged = false; g.car.charging = false; g.car.power_kw = nil
                return g
            }
            // l'heure visée ne bouge pas d'une relève à l'autre
            g.charge?.alarms = [.init(at: iso8601(demoStart.addingTimeInterval(s)), why: "limite")]
        }
        if state == "pleine" { g.car.soc = 100; g.car.range_km = 410; g.charge?.target_pct = 100 }
        guard let state, var c = g.charge, state != "charging", state != "perime" else { return g }
        let iso = ISO8601DateFormatter()
        switch state {
        case "waiting": c.status = "waiting"; c.speed_tone = "wait"; c.speed_label = "attend le courant"
        case "stopped": c.status = "waiting"; c.speed_tone = "bad"; c.speed_label = "aucun courant ne passe"
        case "lente": c.speed_kw = 1.8; c.speed_tone = "bad"; c.speed_label = "environ 1,8 kW, très lente (24 kW attendus)"
        default: c.status = state == "pleine" ? "ended" : state; c.speed_tone = state == "silent" ? "warn" : "ok"; c.speed_label = nil
        }
        if state != "lente" {
            c.speed_kw = nil; c.eta_target = nil; c.eta_full = nil; g.car.charging = false; g.car.power_kw = nil
            g.brief = Brief(title: ["waiting": "Branchée, elle attend le courant.", "stopped": "Branchée, mais elle ne charge pas.",
                                    "silent": "Plus de nouvelles de la charge."][state] ?? "Branchée.", detail: nil,
                            tone: state == "stopped" ? "bad" : state == "silent" ? "warn" : "ok")
        }
        if state == "waiting" || state == "stopped" { c.start_soc = g.car.soc }
        if state == "silent" { c.seen = iso.string(from: Date().addingTimeInterval(-38 * 60)) }
        g.charge = c
        return g
    }

    /// La seconde voiture de la démonstration (`demoDuo`) : débranchée, loin de la maison.
    static var demoSecond: Glance {
        var g = demo
        g.name = "Citadine"
        g.car.soc = 34; g.car.range_km = 96; g.car.plugged = false; g.car.charging = false; g.car.power_kw = nil
        g.car.place = "au bureau"
        g.charge = nil; g.next_trip = nil
        g.brief = Brief(title: "À recharger avant demain matin.", detail: nil, tone: "warn")
        return g
    }

    /// Trois bornes d'exemple, avec les cas à distinguer d'un coup d'œil : libre, occupée, douteuse, sans état.
    static let demoFavorites = Favorites(stations: [
        Favorite(id_station: "FRDEMO0000001", name: "Parking du Marché", rank: 1, distance_km: 0.4, free: 1, total: 4, eur_kwh: 0.37, plugs: [
            Plug(dc: true, kw: 24, text: "24 kW continu", total: 2, free: 1, state: "libre", label: "1 libre sur 2", note: "une autre muette depuis le 23/11", busy: 0, doubt: 1, down: 0),
            Plug(dc: false, kw: 22, text: "22 kW alternatif", total: 2, free: 0, state: "occupe", label: "occupée", note: "une hors service", busy: 1, doubt: 0, down: 1)]),
        Favorite(id_station: "FRDEMO0000002", name: "Place de la Gare", rank: 2, distance_km: 0.9, free: 0, total: 4, eur_kwh: 0.29, plugs: [
            Plug(dc: true, kw: 50, text: "50 kW continu", total: 1, free: 0, state: "douteux", label: "à vérifier, pas utilisée depuis 12 jours", note: nil, busy: 0, doubt: 1, down: 0),
            Plug(dc: false, kw: 22, text: "22 kW alternatif", total: 3, free: 2, state: "libre", label: "2 libres sur 3", note: nil, busy: 1, doubt: 0, down: 0)]),
        Favorite(id_station: "FRDEMO0000005", name: "Rue des Tilleuls", rank: 3, distance_km: 1.7, free: 0, total: 0, eur_kwh: 0.32, plugs: [
            Plug(dc: false, kw: 7, text: "7 kW alternatif", total: 4, free: 0, state: "sans_etat", label: "pas d'état en direct", note: nil, busy: 0, doubt: 0, down: 0)]),
    ], age_min: 3, far: 0)

    /// Le mode démo en route (essais de l'activité du trajet) : la voiture roule vers le week-end à la montagne.
    static var demoDrive: Glance {
        var g = demo
        let iso = ISO8601DateFormatter()
        g.car.plugged = false; g.car.charging = false; g.car.power_kw = nil; g.car.place = "en route"
        g.car.soc = 71; g.car.range_km = 286
        g.charge = nil
        g.brief = Brief(title: "En route vers la montagne.", detail: nil, tone: "ok")
        g.drive = Drive(since: iso.string(from: Date().addingTimeInterval(-25 * 60)), km: 31, start_soc: 78, soc: 71,
                        range_km: 286, kwh_100: 19.6, line: "Arrivée à Chamrousse vers \(Fmt.hm(iso.string(from: Date().addingTimeInterval(40 * 60)))) avec 52 %",
                        sub: "31 km depuis le départ, 19,6 kWh/100", tone: "ok", dest: "Chamrousse",
                        arrive_soc: 52, eta: iso.string(from: Date().addingTimeInterval(40 * 60)), source: "voiture")
        return g
    }
}

extension Glance.Favorites {
    /// Au-delà d'une demi-heure, « libre » ne veut plus rien dire : les pastilles s'éteignent. (Une heure jusqu'au 28/12/2026 : ce
    /// matin-là, « 2 libres » datait de 47 min et une voiture chargeait depuis 37.)
    static let staleAfter: TimeInterval = 30 * 60

    /// L'heure où l'état des prises a été vu ; `sent` : celle du résumé qui l'a apporté.
    func seen(_ sent: String?) -> Date? {
        guard let a = age_min, let d = Fmt.date(received ?? sent) else { return nil }
        return d.addingTimeInterval(-a * 60)
    }
}

/// Une voiture du serveur, dans le garage (23/12/2026).
struct GarageCar: Codable, Identifiable, Equatable {
    var id: Int
    var name: String
    var photo: Bool
    var paint: String
    var glance: Glance

    static var demo: [GarageCar] {
        let a = Glance.demoCharge(Server.shared.string(forKey: "demoCharge")), b = Glance.demoSecond
        return [.init(id: 1, name: a.name, photo: false, paint: "titane", glance: a), .init(id: 2, name: b.name, photo: false, paint: "titane", glance: b)]
    }
}

/// Un type de prise d'une borne : ce qu'il faut savoir avant d'y aller (22/12/2026).
struct Plug: Codable, Equatable, Hashable {
    var dc: Bool
    var kw: Double
    /// « 24 kW continu »
    var text: String
    var total: Int
    var free: Int
    /// libre, occupe, douteux (muette ou plus utilisée depuis des jours), hs, sans_etat (rien de publié)
    var state: String
    /// « 1 libre sur 2 », « occupée », « muette depuis le 23/11 »
    var label: String
    var note: String?
    /// Occupées, douteuses, hors service (absents d'un serveur d'avant le 22/12/2026) ; le reste ne publie pas son état.
    var busy: Int? = nil
    var doubt: Int? = nil
    var down: Int? = nil

    /// « 24 kW », « 3,7 kW » : la puissance comme le serveur l'écrit.
    var short: String { text.range(of: "kW").map { String(text[..<$0.upperBound]) } ?? Glance.Charge.kw(kw) }
}

/// Le lieu fictif du mode démo (une ville quelconque, jamais celle de l'utilisateur).
enum Demo {
    static let center = (lat: 45.1885, lon: 5.7245)

    /// Les trajets d'exemple tombent à des heures rondes : le prochain vendredi 18 h, retour le dimanche 17 h 30.
    static var weekendOut: Date { next(weekday: 6, hour: 18) }
    static var weekendBack: Date { next(weekday: 1, hour: 17, minute: 30, after: weekendOut) }

    static func next(weekday: Int, hour: Int, minute: Int = 0, after: Date = Date()) -> Date {
        var c = DateComponents()
        c.weekday = weekday; c.hour = hour; c.minute = minute
        return Calendar.current.nextDate(after: after, matching: c, matchingPolicy: .nextTime) ?? after
    }

    static func iso(_ d: Date) -> String { ISO8601DateFormatter().string(from: d) }
}
