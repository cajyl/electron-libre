import Foundation

// Les formes des routes v1 que lisent les onglets Bornes, Trajets, Bilan et Plus (docs/API.md du serveur).

struct Station: Codable, Identifiable, Equatable {
    var id_station: String
    var name: String
    var address: String?
    var `operator`: String?
    var lat: Double
    var lon: Double
    var distance_km: Double?
    var dc: Bool
    var max_kw: Double?
    var free: Int?
    var total: Int?
    var eur_kwh: Double?
    var eur: Double?
    var minutes: Int?
    var reliability: Int?
    var reliability_label: String?
    var reasons: [String]
    var favorite_rank: Int?
    var open: Bool?
    var hours: String?

    var id: String { id_station }
}

struct TripItem: Codable, Equatable {
    var title: String
    var depart: String?
    var distance_km: Double?
    var round_trip: Bool
    var leg: String?
    var nights: Int?
    var source: String?
    var soc_needed: Double?
    var verdict: String?
    var headline: String?
    var needs_place: Bool
    // de quoi le changer dans l'appli (serveur du 22/12/2026 ; absents d'un serveur plus ancien)
    /// Un trajet noté dans l'appli.
    var id: Int?
    /// Un événement du calendrier, et le lieu supposé d'après son titre.
    var uid: String?
    var guess: String?
    var place: String?
    var address: String?
    var lat: Double?
    var lon: Double?
    /// Rappelé la veille.
    var reminded: Bool? = nil

    /// Les kilomètres à rouler : l'API donne la distance d'un aller, un aller-retour en fait deux.
    var kmText: String? {
        distance_km.map { "\(Fmt.num($0 * (round_trip ? 2 : 1))) km\(round_trip ? " aller-retour" : "")" }
    }

    /// L'identité d'une ligne : un séjour en a deux (aller et retour).
    var row: String { "\(id ?? 0)|\(title)|\(depart ?? "")|\(leg ?? "")" }
}

struct Forecast: Codable, Equatable {
    struct Point: Codable, Equatable { var t: String; var soc: Double }
    struct Trip: Codable, Equatable { var t: String; var title: String; var soc_before: Double? }
    var pct_per_day: Double?
    var floor: Double?
    var charge_by: String?
    var advise: String?
    var reason: String?
    var basis: String?
    var points: [Point]
    var trips: [Trip]
}

struct Trips: Codable, Equatable {
    var trips: [TripItem]
    var forecast: Forecast?
    var calendar_connected: Bool
    /// Le nom du calendrier relié au serveur : l'appli le retrouve parmi ceux de l'iPhone.
    var calendar_name: String? = nil
    /// Ce qui partira vraiment pour un trajet (serveur du 22/12/2026).
    var alerts: TripAlerts? = nil
}

/// Les rappels d'un trajet, réglages compris : l'appli ne promet que ce que le serveur enverra.
struct TripAlerts: Codable, Equatable {
    var ready: Bool
    /// L'heure du rappel la veille (« 18:00 »), rien s'il est coupé.
    var eve_at: String?
    var battery: Bool

    /// « 18 h », « 18 h 30 ».
    var eveText: String? {
        guard let p = eve_at?.split(separator: ":"), p.count == 2, let h = Int(p[0]), let m = Int(p[1]) else { return nil }
        return m == 0 ? "\(h) h" : "\(h) h \(String(format: "%02d", m))"
    }

    /// Le moment du rappel pour ce départ ; rien s'il est coupé.
    func eve(of depart: Date) -> Date? {
        guard let p = eve_at?.split(separator: ":"), p.count == 2, let h = Int(p[0]), let m = Int(p[1]),
              let d = Calendar.current.date(byAdding: .day, value: -1, to: depart) else { return nil }
        return Calendar.current.date(bySettingHour: h, minute: m, second: 0, of: d)
    }
}

struct ChargeItem: Codable, Identifiable, Equatable {
    var start: String
    var end: String?
    var station: String?
    var kind: String?
    var fast: Bool
    var soc_start: Double?
    var soc_end: Double?
    var kwh: Double?
    var minutes: Double?
    var avg_kw: Double?
    var eur: Double?
    var paid: Bool
    var id_station: String?
    var station_source: String?
    var est_eur: Double?

    var id: String { start }
}

struct Month: Codable, Equatable {
    struct Bar: Codable, Equatable { var label: String; var kwh_100: Double }
    struct Fix: Codable, Equatable { var what: String; var eur: Double? }
    var month: String
    var eur: Double?
    var eur_kwh: Double?
    var kwh: Double
    var charges_count: Int
    var fast_count: Int
    var unpriced: Int
    var km: Double?
    var kwh_100: Double?
    var charges: [ChargeItem]
    var by_temperature: [Bar]
    var good: [String]
    var bad: [Fix]
}

struct Notif: Codable, Identifiable, Equatable {
    var kind: String
    var group: String
    var title: String
    var help: String
    var on: Bool

    var id: String { kind }
}

/// La clim avant les départs (8/12/2026) : le mode auto, ce qui est prévu, les départs notés à la main.
struct ClimatePlan: Codable, Equatable {
    struct Planned: Codable, Equatable, Identifiable {
        var key: String
        var title: String
        var depart: String?
        var start: String
        var why: String?
        var temp: Double?
        var manual: Bool
        var id: String { key }
    }
    struct Departure: Codable, Equatable, Identifiable {
        var id: Int
        var title: String
        var depart: String
    }
    var auto: Bool
    var available: Bool
    var target_temp_c: Double
    var heat_below_c: Double
    var cool_above_c: Double
    var planned: [Planned]
    var departures: [Departure]

    static var demo: ClimatePlan {
        let iso = ISO8601DateFormatter()
        let at = { (h: Double) in iso.string(from: Date().addingTimeInterval(h * 3600)) }
        return ClimatePlan(auto: true, available: true, target_temp_c: 21, heat_below_c: 12, cool_above_c: 26,
                           planned: [Planned(key: "demo", title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendOut),
                                             start: Demo.iso(Demo.weekendOut.addingTimeInterval(-25 * 60)),
                                             why: "-1 °C dehors", temp: 21, manual: false)],
                           departures: [])
    }
}

struct DepartureOut: Codable { var ok: Bool; var detail: String; var plan: ClimatePlan }

extension API {
    func fetch<T: Decodable>(_ type: T.Type, _ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await send(try request(path, method: method, body: body)))
    }

    /// Les bornes autour de la voiture : favorites d'abord, puis les meilleures autres.
    func near(limit: Int = 14) async throws -> [Station] {
        if demo { return DemoBox.stations }
        return try await fetch([Station].self, "/api/v1/chargers/near?limit=\(limit)&radius_km=8")
    }

    /// Les bornes autour d'un autre point (« Chercher ici » sur la carte). Le point ne va qu'à ton serveur.
    func near(lat: Double, lon: Double, radius: Double, limit: Int) async throws -> [Station] {
        if demo { return DemoBox.stations }
        let q = String(format: "lat=%.4f&lon=%.4f&radius_km=%.0f&limit=%d", locale: Locale(identifier: "en_US_POSIX"), lat, lon, radius, limit)
        return try await fetch([Station].self, "/api/v1/chargers/near?" + q)
    }

    func trips() async throws -> Trips {
        if demo { var t = Trips.demo; t.trips = (t.trips + DemoBox.trips).sorted { ($0.depart ?? "") < ($1.depart ?? "") }; return t }
        return try await fetch(Trips.self, "/api/v1/trips")
    }

    func month(_ m: String) async throws -> Month {
        if demo { return .demo(m) }
        return try await fetch(Month.self, "/api/v1/month?m=\(m)")
    }

    func climate() async throws -> ClimatePlan {
        if demo { return .demo }
        return try await fetch(ClimatePlan.self, "/api/v1/climate")
    }

    func setClimateAuto(_ on: Bool) async throws -> ClimatePlan {
        if demo { var p = ClimatePlan.demo; p.auto = on; return p }
        return try await fetch(ClimatePlan.self, "/api/v1/climate/auto", method: "POST", body: ["on": on])
    }

    /// « Je pars à 8 h 10 » : la voiture sera prête (si le temps le demande).
    func addDeparture(_ hhmm: String, temperature: Double) async throws -> DepartureOut {
        if demo { return DepartureOut(ok: true, detail: "Départ de \(hhmm) noté (démo, rien envoyé)", plan: .demo) }
        return try await fetch(DepartureOut.self, "/api/v1/climate/departure", method: "POST",
                                body: ["at": hhmm, "temperature": temperature])
    }

    func removeDeparture(_ id: Int) async throws -> ClimatePlan {
        if demo { return .demo }
        return try await fetch(ClimatePlan.self, "/api/v1/climate/departure/\(id)", method: "DELETE")
    }

    func skipClimate(_ key: String) async throws -> ClimatePlan {
        if demo { var p = ClimatePlan.demo; p.planned.removeAll { $0.key == key }; return p }
        return try await fetch(ClimatePlan.self, "/api/v1/climate/skip", method: "POST", body: ["key": key])
    }

    func notifications() async throws -> [Notif] {
        if demo { return Notif.demo }
        return try await fetch([Notif].self, "/api/v1/notifications")
    }

    func setNotification(_ kind: String, _ on: Bool) async throws -> [Notif] {
        if demo { return Notif.demo.map { var n = $0; if n.kind == kind { n.on = on }; return n } }
        return try await fetch([Notif].self, "/api/v1/notifications", method: "POST", body: [kind: on])
    }
}

// ---- données d'exemple du mode démo : lieux et noms inventés, autour d'une ville quelconque
extension Station {
    static var demo: [Station] {
        let c = Demo.center
        func s(_ id: String, _ name: String, _ dlat: Double, _ dlon: Double, _ km: Double, dc: Bool, kw: Double, free: Int, total: Int,
               price: Double, rank: Int? = nil, rel: Int = 86) -> Station {
            Station(id_station: id, name: name, address: "Adresse d'exemple", operator: "Réseau d'exemple", lat: c.lat + dlat,
                    lon: c.lon + dlon, distance_km: km, dc: dc, max_kw: kw, free: free, total: total, eur_kwh: price,
                    eur: price * 34, minutes: dc ? 38 : 290, reliability: rel, reliability_label: rel >= 70 ? "fiable" : "à vérifier",
                    reasons: ["état temps réel à jour", "aucun retour de panne"], favorite_rank: rank, open: true, hours: nil)
        }
        return [
            s("FRDEMO0000001", "Parking du Marché", 0.002, 0.003, 0.4, dc: true, kw: 50, free: 0, total: 2, price: 0.37, rank: 1),
            s("FRDEMO0000002", "Place de la Gare", -0.006, 0.004, 0.9, dc: false, kw: 22, free: 2, total: 4, price: 0.29, rank: 2),
            s("FRDEMO0000003", "Centre commercial des Halles", 0.011, -0.012, 2.1, dc: true, kw: 150, free: 3, total: 6, price: 0.45),
            s("FRDEMO0000004", "Parc des Expositions", -0.015, -0.006, 2.6, dc: true, kw: 100, free: 1, total: 4, price: 0.42, rel: 62),
            s("FRDEMO0000005", "Rue des Tilleuls", 0.008, 0.016, 1.7, dc: false, kw: 7, free: 1, total: 2, price: 0.32),
        ]
    }
}

extension Trips {
    static var demo: Trips {
        let iso = ISO8601DateFormatter()
        let at = { (h: Double) in iso.string(from: Date().addingTimeInterval(h * 3600)) }
        var pts: [Forecast.Point] = []
        for k in 0...14 { pts.append(.init(t: at(Double(k) * 12), soc: max(8, 64 - Double(k) * 6.2 - (k >= 4 ? 14 : 0)))) }
        return Trips(trips: [
            TripItem(title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendOut), distance_km: 96, round_trip: false, leg: "aller", nights: 2,
                     source: "agenda", soc_needed: 38, verdict: "ok", headline: "Il te faudra 38 % au départ, -2 °C là-haut.",
                     needs_place: false),
            TripItem(title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendBack), distance_km: 96, round_trip: false, leg: "retour", nights: 2,
                     source: "agenda", soc_needed: 34, verdict: "retour", headline: "Recharge sur place conseillée (borne fiable à 600 m).",
                     needs_place: false),
        ], forecast: Forecast(pct_per_day: 12.4, floor: 20, charge_by: at(84), advise: at(72), reason: "sous 20 % pendant le week-end",
                              basis: "à ton rythme des 50 derniers jours (12,4 % par jour)", points: pts,
                              trips: [.init(t: Demo.iso(Demo.weekendOut), title: "Montagne", soc_before: 52)]), calendar_connected: true, calendar_name: "Charge Voiture",
                              alerts: TripAlerts(ready: true, eve_at: "18:00", battery: true))
    }
}

extension Month {
    static func demo(_ m: String) -> Month {
        let c = [
            ChargeItem(start: "\(m)-03T18:12:00Z", end: "\(m)-03T18:51:00Z", station: "Parking du Marché", kind: "rapide", fast: true,
                       soc_start: 18, soc_end: 80, kwh: 54.1, minutes: 39, avg_kw: 83, eur: 20.0, paid: true),
            ChargeItem(start: "\(m)-09T21:05:00Z", end: "\(m)-10T06:40:00Z", station: "Place de la Gare", kind: "lente", fast: false,
                       soc_start: 35, soc_end: 100, kwh: 56.6, minutes: 575, avg_kw: 5.9, eur: 16.4, paid: false),
            ChargeItem(start: "\(m)-17T12:30:00Z", end: "\(m)-17T13:02:00Z", station: "Centre commercial des Halles", kind: "rapide",
                       fast: true, soc_start: 22, soc_end: 78, kwh: 48.7, minutes: 32, avg_kw: 91, eur: 21.9, paid: false),
        ]
        return Month(month: m, eur: 58.3, eur_kwh: 0.36, kwh: 159.4, charges_count: 3, fast_count: 2, unpriced: 0, km: 812,
                     kwh_100: 19.6, charges: c, by_temperature: [.init(label: "0 à 5 °C", kwh_100: 21.8), .init(label: "5 à 10 °C", kwh_100: 18.9)],
                     good: ["≈ 7,10 € économisés par rapport au prix médian des bornes publiques"],
                     bad: [.init(what: "Débranchée 20 min après l'heure limite", eur: 2.0)])
    }
}

extension Notif {
    static let demo: [Notif] = [
        Notif(kind: "soir_dehors", group: "batterie", title: "Rappel du soir, hors de chez toi", help: "Exemple : voiture pas branchée loin de la maison.", on: true),
        Notif(kind: "veille", group: "batterie", title: "Rappel la veille d'un trajet", help: "Exemple : à 18 h, même si la batterie suffit.", on: true),
        Notif(kind: "trajet", group: "batterie", title: "Batterie trop basse pour un trajet", help: "Exemple : de la veille au départ.", on: true),
        Notif(kind: "branchement", group: "charge", title: "Question du branchement", help: "Exemple : 5 min après le branchement.", on: true),
        Notif(kind: "fin_charge", group: "charge", title: "Fin de charge", help: "Exemple : objectif atteint.", on: false),
        Notif(kind: "stationnement", group: "stationnement", title: "Fin de l'abonnement de stationnement", help: "Exemple : quelques jours avant.", on: true),
        Notif(kind: "bilan", group: "voiture", title: "Bilan du mois", help: "Exemple : le 1er du mois.", on: true),
    ]
}
