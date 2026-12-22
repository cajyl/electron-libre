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
    }

    struct Brief: Codable, Equatable {
        var title: String
        var detail: String?
        var tone: String
    }

    struct Trip: Codable, Equatable {
        var title: String
        var depart: String?
        var soc_needed: Double?
        var verdict: String?
        var headline: String?
    }

    struct Favorite: Codable, Equatable {
        var id_station: String
        var name: String
        var rank: Int
        var distance_km: Double?
        var free: Int
        var total: Int
        var eur_kwh: Double?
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
    var charge: Charge?
    var brief: Brief
    var next_trip: Trip?
    var favorite: Favorite?
    var weather: Weather?
    var drive: Drive? = nil
    var health: Health? = nil

    /// L'âge du relevé maintenant, en minutes : celui donné par le serveur, plus le temps écoulé depuis sa réponse.
    /// Un résumé gardé (serveur injoignable, widget) ne prétend plus dater d'il y a 5 min une heure plus tard (10/12/2026).
    var ageNow: Double? {
        guard let a = car.age_min else { return nil }
        guard let sent = Fmt.date(updated_at) else { return a }
        return a + max(0, Date().timeIntervalSince(sent) / 60)
    }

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
                           unplug_reason: "facturé à la minute : jusqu'à 80 %, au-delà le kWh coûterait 0,39 €", id: 1),
            brief: Brief(title: "En charge, 80 % vers \(Fmt.hm(at(26))).", detail: "Tu pars vendredi soir : largement assez.",
                         tone: "charge"),
            next_trip: Trip(title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendOut), soc_needed: 38, verdict: "ok",
                            headline: "Aller-retour sans recharger, il restera 26 %."),
            favorite: Favorite(id_station: "FRDEMO0000001", name: "Parking du Marché", rank: 1,
                               distance_km: 0.4, free: 0, total: 2, eur_kwh: 0.37),
            weather: Weather(temp: 2, label: "nuageux", icon: "nuage-soleil", trend: "pluie vers 18 h", min: -1, max: 5))
    }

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
