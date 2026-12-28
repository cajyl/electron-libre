import Foundation

// Les formes des routes v1 que lisent les onglets Bornes, Trajets, Bilan et Plus (docs/API.md du serveur).

struct Station: Codable, Identifiable, Equatable {
    /// Un prix sous condition (une appli, un abonnement, une heure), écrit par le serveur : il s'ajoute au prix affiché, sans le changer.
    struct Offer: Codable, Equatable, Identifiable {
        var label: String
        var text: String
        var now: Bool
        var url: String?
        var id: String { label + text }
    }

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
    /// L'état par type de prise (serveur du 22/12/2026 au soir).
    var plugs: [Plug]? = nil
    /// L'âge de l'état des prises, en minutes (serveur du 24/12/2026 ; absent d'un serveur plus ancien).
    var state_age_min: Double? = nil
    /// Les offres, l'assistance et les avis (serveur du 24/12/2026).
    var offers: [Offer]? = nil
    var phone: String? = nil
    var phone_label: String? = nil
    var reviews_url: String? = nil
    /// L'heure de cet état, comptée à la réception : le serveur ne l'envoie pas.
    var seen: Date? = nil
    /// Telle qu'on peut encore la dire : passé une demi-heure, ses prises ne sont plus ni libres ni occupées.
    func known(at date: Date) -> Station {
        guard let seen, date.timeIntervalSince(seen) > Glance.Favorites.staleAfter else { return self }
        var s = self
        s.free = nil
        s.plugs = plugs?.map(\.forgotten)
        return s
    }
    /// « état d'il y a 3 h » : dit quand il a plus d'une demi-heure, et qu'il ne dit donc plus rien.
    func oldState(at date: Date) -> String? {
        guard let seen, date.timeIntervalSince(seen) > Glance.Favorites.staleAfter else { return nil }
        return "état d'il y a \(Age.text(date.timeIntervalSince(seen) / 60))".unbreakable
    }

    /// Ces adresses viennent de la base nationale : seuls un vrai numéro et une page en https s'ouvrent.
    var call: URL? {
        guard let phone, phone.wholeMatch(of: /\+?[0-9]{3,15}/) != nil else { return nil }
        return URL(string: "tel:\(phone)")
    }
    var reviews: URL? { Self.web(reviews_url) }
    static func web(_ s: String?) -> URL? {
        guard let s, let u = URL(string: s), u.scheme?.lowercased() == "https", u.host?.isEmpty == false else { return nil }
        return u
    }

    var dated: Station {
        var s = self
        s.seen = state_age_min.map { Date().addingTimeInterval(-$0 * 60) }
        return s
    }

    var id: String { id_station }

    /// La prise utile : la plus puissante qui est libre, sinon la plus puissante.
    var best: Plug? { plugs?.first { $0.state == "libre" } ?? plugs?.first }

    /// Ce que dit le point de la borne : le meilleur de ses prises.
    var state: String {
        if let plugs, !plugs.isEmpty {
            for x in ["libre", "occupe", "douteux", "hs"] where plugs.contains(where: { $0.state == x }) { return x }
            return "sans_etat"
        }
        guard let f = free, let t = total, t > 0 else { return "sans_etat" }
        return f > 0 ? "libre" : "occupe"
    }
}

struct TripItem: Codable, Equatable {
    var title: String
    var depart: String?
    /// Un événement « journée entière » : l'heure de `depart` est supposée, elle ne s'affiche pas (serveur du 24/12/2026).
    var all_day: Bool? = nil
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
    /// Noté par une IA reliée au serveur (23/12/2026).
    var by_ai: Bool? = nil
    /// Prévus au départ et à l'arrivée, une fois retirés les trajets d'avant (serveur du 23/12/2026).
    var soc_before: Double? = nil
    var soc_after: Double? = nil
    /// Les trajets d'avant, déjà retirés de la batterie au départ.
    var counted: [String]? = nil
    /// « Si tu es juste » : seulement sur un trajet serré (serveur du 24/12/2026).
    var tight: Tight? = nil

    /// Ce que rapporte chaque geste, au plus bas des mesures.
    struct Tight: Codable, Equatable {
        struct Gesture: Codable, Equatable, Identifiable {
            var key: String
            var title: String
            var detail: String?
            var points: Double
            var minutes: Int?
            var id: String { key }
            var note: String? {
                let parts = [detail, (minutes ?? 0) > 0 ? "\(minutes ?? 0) min de plus" : nil].compactMap { $0 }
                return parts.isEmpty ? nil : parts.joined(separator: ", ")
            }
        }
        var arrival: Double
        var arrival_with: Double
        var enough: Bool
        var gestures: [Gesture]
        var text: String
        var total: Double { gestures.reduce(0) { $0 + $1.points } }
    }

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
    /// Les mêmes kilomètres avec une voiture à essence (serveur du 24/12/2026) ; pas d'écart quand une recharge est sans prix.
    struct Fuel: Codable, Equatable { var eur: Double; var saved_eur: Double?; var text: String; var mine: String? }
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
    var fuel: Fuel? = nil
    /// L'énergie mesurée en route, au prix moyen payé à la borne (serveur du 24/12/2026).
    var eur_100km: Double? = nil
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
        return ClimatePlan(auto: true, available: true, target_temp_c: 21, heat_below_c: 12, cool_above_c: 26,
                           planned: [Planned(key: "demo", title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendOut),
                                             start: Demo.iso(Demo.weekendOut.addingTimeInterval(-25 * 60)),
                                             why: "-1 °C dehors", temp: 21, manual: false)],
                           departures: [])
    }
}

struct DepartureOut: Codable { var ok: Bool; var detail: String; var plan: ClimatePlan }

/// Une source de données du serveur et sa licence (page « Sources et licences »).
struct DataSource: Codable, Equatable, Identifiable {
    var name: String
    var what: String
    var url: String? = nil
    var licence: String? = nil
    var licence_url: String? = nil
    /// Quand le serveur l'a relevée pour la dernière fois ; nil pour ce qu'il interroge à la demande.
    var updated: String? = nil
    var id: String { name }

    static var demo: [DataSource] {
        let open = "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"
        return [
            DataSource(name: "Base nationale des bornes (IRVE)", what: "Bornes de recharge, publiées par les opérateurs sur data.gouv.fr",
                       url: "https://www.data.gouv.fr/datasets/685965d0ab901919e14a4a1b", licence: "Licence Ouverte 2.0", licence_url: open, updated: Demo.iso(.now)),
            DataSource(name: "Open-Meteo", what: "Météo à la voiture et aux départs", url: "https://open-meteo.com",
                       licence: "CC BY 4.0", licence_url: "https://creativecommons.org/licenses/by/4.0/deed.fr"),
            DataSource(name: "OpenStreetMap", what: "Routes des itinéraires", url: "https://www.openstreetmap.org",
                       licence: "ODbL", licence_url: "https://www.openstreetmap.org/copyright/fr"),
        ]
    }
}

/// Tes recharges ou tes trajets, pour un tableur (serveur du 24/12/2026).
enum Export: String, Identifiable, CaseIterable {
    case recharges, trajets
    var id: String { rawValue }
    var title: String { rawValue.capitalizedFirst }

    /// Le temps du partage : effacé dès que la feuille se ferme, et avant le partage suivant si l'appli a été coupée entre les deux.
    static let folder = FileManager.default.temporaryDirectory.appending(path: "export", directoryHint: .isDirectory)
    static func clean() { try? FileManager.default.removeItem(at: folder) }

    func file(_ data: Data) throws -> URL {
        Self.clean()
        try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
        let day = Date.now.formatted(Date.ISO8601FormatStyle(timeZone: .current).year().month().day())   // le jour d'ici, pas celui de Greenwich
        let url = Self.folder.appending(path: "\(rawValue)-\(day).csv")
        try data.write(to: url, options: [.atomic, .completeFileProtectionUnlessOpen])
        return url
    }
}

extension API {
    func export(_ what: Export) async throws -> URL {
        if demo {
            let rows = what == .recharges
                ? "Début;Fin;Borne;Type;% avant;% après;kWh;Minutes;Payé (€ TTC);Estimé (€ TTC);Note\r\n03/12/2030 19:12;03/12/2030 19:51;Parking du Marché;rapide;18;80;54,1;39;20,00;;\r\n"
                : "Départ;Arrivée;km;kWh;kWh/100 km;% au départ;% à l'arrivée;Vitesse moyenne (km/h);Température (°C)\r\n04/12/2030 08:10;04/12/2030 08:52;34;6,4;18,8;80;72;49;3\r\n"
            return try what.file(Data(("\u{FEFF}" + rows).utf8))
        }
        return try what.file(try await send(try request("/api/v1/export/\(what.rawValue).csv")))
    }

    func fetch<T: Decodable>(_ type: T.Type, _ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await send(try request(path, method: method, body: body)))
    }

    /// Les bornes autour de la voiture : favorites d'abord, puis les meilleures autres.
    func near(limit: Int = 14) async throws -> [Station] {
        if demo { return DemoBox.stations }
        return try await fetch([Station].self, "/api/v1/chargers/near?limit=\(limit)&radius_km=8").map(\.dated)
    }

    /// « Vérifier maintenant » : l'état des prises relu à la source, à une minute près ; une erreur si la base nationale ne répond pas.
    func rereadPlugs() async throws {
        if demo { return }
        struct Reply: Decodable { var refreshed: Bool }
        do { _ = try await fetch(Reply.self, "/api/v1/chargers/refresh", method: "POST") }
        catch APIError.http(404, _) {   // un serveur d'avant le 28/12/2026 : « libre maintenant » l'y oblige, à 5 min près
            _ = try await fetch([Station].self, "/api/v1/chargers/near?free=true&limit=1&radius_km=1")
        }
    }

    /// Une recherche : autour de la voiture ou d'un autre point de la carte (« Chercher ici »), par puissance, prix et
    /// disponibilité (22/12/2026). Le point ne va qu'à ton serveur.
    func near(_ q: StationQuery, lat: Double? = nil, lon: Double? = nil, radius: Double, limit: Int) async throws -> [Station] {
        if demo { return DemoBox.stations.filter(q.keeps) }
        let posix = Locale(identifier: "en_US_POSIX")
        var items = [String(format: "radius_km=%.0f&limit=%d", locale: posix, radius, limit)] + q.params
        if let lat, let lon { items.append(String(format: "lat=%.4f&lon=%.4f", locale: posix, lat, lon)) }
        return try await fetch([Station].self, "/api/v1/chargers/near?" + items.joined(separator: "&")).map(\.dated).filter(q.keeps)
    }

    func trips() async throws -> Trips {
        if demo { var t = Trips.demo; t.trips = (t.trips + DemoBox.trips).sorted { ($0.depart ?? "") < ($1.depart ?? "") }; return t }
        return try await fetch(Trips.self, "/api/v1/trips")
    }

    /// D'où viennent les données, et leurs licences ; un serveur plus ancien ne le dit pas encore.
    func sources() async throws -> [DataSource] {
        if demo { return DataSource.demo }
        struct Reply: Decodable { var sources: [DataSource] }
        do { return try await fetch(Reply.self, "/api/v1/sources").sources }
        catch APIError.http(404, "Not Found") { throw APIError.http(0, "Pour voir cette page, mets ton serveur à jour.") }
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
               price: Double, rank: Int? = nil, rel: Int = 86, plugs: [Plug]? = nil, offers: [Offer]? = nil) -> Station {
            Station(id_station: id, name: name, address: "Adresse d'exemple", operator: "Réseau d'exemple", lat: c.lat + dlat,
                    lon: c.lon + dlon, distance_km: km, dc: dc, max_kw: kw, free: free, total: total, eur_kwh: price,
                    eur: price * 34, minutes: dc ? 38 : 290, reliability: rel, reliability_label: rel >= 70 ? "fiable" : "à vérifier",
                    reasons: ["état temps réel à jour", "aucun retour de panne"], favorite_rank: rank, open: true, hours: nil,
                    plugs: plugs ?? Glance.demoFavorites.stations.first { $0.id_station == id }?.plugs, offers: offers,
                    phone: "+33400000000", phone_label: "04 00 00 00 00",
                    reviews_url: "https://www.google.com/maps/search/?api=1&query=borne%20de%20recharge")
        }
        let night = Calendar.current.component(.hour, from: .now)
        let offers = [
            Offer(label: "Appli d'exemple", text: "\(Fmt.eur(0.29))/kWh de 22 h à 8 h par l'appli d'exemple, jusqu'au 31/12/2030", now: night >= 22 || night < 8),
            Offer(label: "Abonnement d'exemple", text: "\(Fmt.eur(0.33))/kWh avec l'abonnement d'exemple (\(Fmt.eur(14, 0)) par an)", now: true),
        ]
        return [
            s("FRDEMO0000001", "Parking du Marché", 0.002, 0.003, 0.4, dc: true, kw: 24, free: 1, total: 4, price: 0.37, rank: 1),
            s("FRDEMO0000002", "Place de la Gare", -0.006, 0.004, 0.9, dc: false, kw: 22, free: 2, total: 4, price: 0.29, rank: 2),
            s("FRDEMO0000003", "Centre commercial des Halles", 0.011, -0.012, 2.1, dc: true, kw: 150, free: 3, total: 6, price: 0.45, plugs: [
                Plug(dc: true, kw: 150, text: "150 kW continu", total: 6, free: 3, state: "libre", label: "3 libres sur 6", note: "une hors service", busy: 2, doubt: 0, down: 1)],
              offers: offers),
            s("FRDEMO0000004", "Parc des Expositions", -0.015, -0.006, 2.6, dc: true, kw: 100, free: 0, total: 4, price: 0.42, rel: 62, plugs: [
                Plug(dc: true, kw: 100, text: "100 kW continu", total: 4, free: 0, state: "occupe", label: "toutes occupées", note: nil, busy: 4, doubt: 0, down: 0)]),
            s("FRDEMO0000005", "Rue des Tilleuls", 0.008, 0.016, 1.7, dc: false, kw: 7, free: 0, total: 0, price: 0.32, rank: 3),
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
                     source: "agenda", soc_needed: 38, verdict: "ok", headline: "Batterie suffisante : il te faut 38 %, \u{2212}2 °C prévus.",
                     needs_place: false, soc_before: 52, soc_after: 29),
            TripItem(title: "Week-end à la montagne", depart: Demo.iso(Demo.weekendBack), distance_km: 96, round_trip: false, leg: "retour", nights: 2,
                     source: "agenda", soc_needed: 34, verdict: "charge_before", headline: "Pour rentrer, il te faudra 34 % au départ : prévois une recharge sur place.",
                     needs_place: false, soc_before: 24,
                     tight: .init(arrival: 4, arrival_with: 13, enough: true, gestures: [
                         .init(key: "vitesse", title: "110 km/h sur autoroute", detail: "au lieu de 130", points: 6.2, minutes: 7),
                         .init(key: "chauffage", title: "Chauffage à 19 °C", detail: "sièges chauffants allumés", points: 2.8, minutes: nil),
                     ], text: "Avec ces deux gestes, tu arrives avec 13 % au lieu de 4 %.")),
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
                     good: ["≈ \(Fmt.eur(7.1)) économisés par rapport au prix médian des bornes publiques"],
                     bad: [.init(what: "Débranchée 20 min après l'heure limite", eur: 2.0)],
                     fuel: .init(eur: 96.3, saved_eur: 39, text: "Une voiture à essence : environ \(Fmt.eur(96.3, 0)) pour ces 812 km (6,7 L aux 100, \(Fmt.eur(1.77)) le litre)",
                                 mine: "La tienne : \(Fmt.eur(57.3, 0)), soit \(Fmt.eur(39, 0)) de moins"),
                     eur_100km: 7.06)
    }
}

extension Notif {
    static let demo: [Notif] = [
        Notif(kind: "soir_dehors", group: "batterie", title: "Rappel du soir, hors de chez toi", help: "Exemple : voiture pas branchée loin de la maison.", on: true),
        Notif(kind: "veille", group: "batterie", title: "Rappel la veille d'un trajet", help: "Exemple : à 18 h, même si la batterie suffit.", on: true),
        Notif(kind: "trajet", group: "batterie", title: "Batterie trop basse pour un trajet", help: "Exemple : de la veille au départ.", on: true),
        Notif(kind: "branchement", group: "charge", title: "Question du branchement", help: "Exemple : 2 min après le branchement.", on: true),
        Notif(kind: "fin_charge", group: "charge", title: "Fin de charge", help: "Exemple : objectif atteint.", on: false),
        Notif(kind: "stationnement", group: "stationnement", title: "Fin de l'abonnement de stationnement", help: "Exemple : quelques jours avant.", on: true),
        Notif(kind: "bilan", group: "voiture", title: "Bilan du mois", help: "Exemple : le 1er du mois.", on: true),
    ]
}
