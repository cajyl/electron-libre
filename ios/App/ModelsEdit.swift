import Foundation

// Ce que l'appli note et règle elle-même (22/12/2026 : « je veux tout faire dans l'app ») : trajets, lieux, tarifs,
// stationnement, fiche de la voiture, recharges, rappels. En démo, tout reste dans l'iPhone et rien ne part.

/// Un endroit choisi : un lieu enregistré, un résultat de Plans (avec ses coordonnées), ou un texte que le serveur cherchera.
struct Spot: Equatable, Hashable {
    var name: String
    var address: String?
    var lat: Double?
    var lon: Double?
    /// Déjà dans « Mes lieux » : rien à proposer de garder.
    var saved = false

    /// L'adresse sous le nom, si elle dit autre chose.
    var sub: String? { address.flatMap { $0 == name ? nil : $0 } }
}

struct Place: Codable, Identifiable, Equatable {
    var name: String
    var address: String?
    var lat: Double
    var lon: Double
    /// Les autres noms du lieu, gardés tels que le serveur les range (une liste en JSON).
    var aliases: String?

    var id: String { name }
    var spot: Spot { Spot(name: name, address: address, lat: lat, lon: lon, saved: true) }
    var aliasList: [String] { aliases.flatMap { try? JSONDecoder().decode([String].self, from: Data($0.utf8)) } ?? [] }
}

/// Mon tarif sur une borne : ce qu'affiche la borne ou son appli.
struct Tariff: Codable, Equatable {
    var eur_kwh: Double?
    var eur_min: Double?
    var time_from: String?
    var time_to: String?
    var idle_eur_min: Double?
    var idle_from: String?
    var idle_to: String?
    var session_eur: Double?
    var note: String?

    /// « 0,35 €/kWh, 0,02 €/min de 08:00 à 20:00 »
    var summary: String {
        var p: [String] = []
        if let k = eur_kwh { p.append("\(Fmt.eur(k))/kWh") }
        if let m = eur_min {
            p.append("\(Fmt.eur(m))/min" + (time_from.flatMap { f in time_to.map { " de \(f) à \($0)" } } ?? ""))
        }
        if let s = session_eur { p.append("\(Fmt.eur(s)) par charge") }
        if let i = idle_eur_min { p.append("occupation \(Fmt.eur(i))/min") }
        return p.joined(separator: ", ")
    }

    var body: [String: Any] {
        let all: [String: Any?] = ["eur_kwh": eur_kwh, "eur_min": eur_min, "time_from": time_from, "time_to": time_to,
                                   "idle_eur_min": idle_eur_min, "idle_from": idle_from, "idle_to": idle_to,
                                   "session_eur": session_eur, "note": note]
        return all.compactMapValues { $0 }
    }
}

struct MyTariff: Codable, Identifiable, Equatable {
    var id_station: String
    var name: String
    var address: String?
    var form: Tariff?
    var id: String { id_station }
}

struct Parking: Codable, Equatable {
    struct Settings: Codable, Equatable { var lead_days: Int; var hour: String; var daily: Bool }
    var end: String?
    var zone: String?
    var price_eur: Double?
    var source: String?
    var days_left: Double?
    var paused: Bool
    var snooze_until: String?
    var next_reminder: String?
    var settings: Settings
}

struct Prefs: Codable, Equatable {
    var nickname: String?
    var owned_since: String?
    var owned_km: Double?
}

/// La fiche Renault : gardée sur le serveur, jamais dans l'iPhone (la plaque et le numéro de série n'y sont pas rangés).
struct CarInfo: Codable, Equatable {
    var plate: String?
    var vin: String?
    var delivery_date: String?
    var first_registration: String?
    var fetched: String?
}

struct Milestones: Codable, Equatable {
    struct Step: Codable, Equatable, Identifiable { var soc: Double; var at: String; var id: Double { soc } }
    var kw: Double?
    var steps: [Step]?
    var car: Step?
}

struct ChargeCurve: Codable, Equatable {
    struct Point: Codable, Equatable { var t: String; var soc: Double; var kw: Double? }
    var target: Double
    var plan: [Point]
    var real: [Point]
}

/// Un rappel arrivé en notification, ouvert dans l'appli par son bouton « Autre heure… ».
struct Reminder: Codable, Equatable, Identifiable {
    var key: String
    var title: String
    var body: String?
    var kind: String
    var sid: Int?
    var open: Bool?
    var target_soc: Double?
    var eta_target: String?
    var suggestion: Glance.Charge.Suggestion? = nil
    var id: String { key }
}

struct Remind: Codable { var remind: String?; var at: String? }

/// Le jour et l'heure tels que le serveur les attend, à l'heure de l'iPhone (celle de la voiture).
enum Clock {
    /// Fabriqués une fois chacun, comme ceux de `Fmt`.
    private static func f(_ p: String) -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = p
        return f
    }
    private static let ymd = f("yyyy-MM-dd"), hhmm = f("HH:mm"), full = f("yyyy-MM-dd'T'HH:mmXXXXX"), bare = f("yyyy-MM-dd'T'HH:mm")
    static func day(_ d: Date) -> String { ymd.string(from: d) }
    static func hm(_ d: Date) -> String { hhmm.string(from: d) }
    static func iso(_ d: Date) -> String { full.string(from: d) }
    static func time(_ s: String?, or: String = "08:00") -> Date { hhmm.date(from: s ?? or) ?? hhmm.date(from: or)! }
    /// « 2027-03-05T20:00 » (sans fuseau) ou une date seule.
    static func local(_ s: String?) -> Date? {
        guard let s else { return nil }
        return bare.date(from: String(s.prefix(16))) ?? ymd.date(from: String(s.prefix(10)))
    }
    static func long(_ d: Date, time: Bool = false) -> String {
        Fmt.longDate(d, year: !time) + (time ? " à " + Fmt.clock(d) : "")
    }
}

/// Les chiffres tapés à la française : « 0,35 » comme « 0.35 ».
enum Amount {
    static func parse(_ s: String) -> Double? {
        Double(s.replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: "\u{202F}", with: "")
            .replacingOccurrences(of: "\u{00A0}", with: "").replacingOccurrences(of: " ", with: ""))
    }
    static func text(_ v: Double?) -> String {
        guard let v else { return "" }
        let f = NumberFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.numberStyle = .decimal
        f.usesGroupingSeparator = false
        f.maximumFractionDigits = 4
        return f.string(from: NSNumber(value: v)) ?? ""
    }
}

extension API {
    private func post(_ path: String, _ body: [String: Any]? = nil, method: String = "POST") async throws {
        _ = try await send(try request(path, method: method, body: body))
    }

    private func esc(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_.~"))) ?? s
    }

    // ---- trajets

    /// Note un trajet, ou remplace celui qui porte ce numéro. Rend son numéro.
    @discardableResult
    func saveTrip(id: Int?, to s: Spot, depart: Date, roundTrip: Bool) async throws -> Int? {
        struct Saved: Codable { var id: Int? }
        if demo { DemoBox.saveTrip(id: id, to: s, depart: depart, roundTrip: roundTrip); return id }
        var b: [String: Any] = ["where": s.name, "day": Clock.day(depart), "time": Clock.hm(depart), "round_trip": roundTrip]
        if let a = s.address { b["address"] = a }
        if let la = s.lat, let lo = s.lon { b["lat"] = la; b["lon"] = lo }
        return try await fetch(Saved.self, "/api/v1/planned" + (id.map { "/\($0)" } ?? ""), method: id == nil ? "POST" : "PUT", body: b).id
    }

    func deleteTrip(_ id: Int) async throws {
        if demo { DemoBox.trips.removeAll { $0.id == id }; return }
        try await post("/api/v1/planned/\(id)", method: "DELETE")
    }

    /// Un événement du calendrier : l'adresse exacte, « c'est bien là », ou « pas un trajet » (rien).
    func setEventPlace(_ uid: String, _ s: Spot?) async throws {
        if demo { return }
        guard let s else { return try await post("/api/v1/agenda/place", ["uid": uid, "ignore": true]) }
        var b: [String: Any] = ["uid": uid, "where": s.name]
        if let la = s.lat, let lo = s.lon { b["where"] = "\(la),\(lo)"; b["address"] = s.address ?? s.name }
        try await post("/api/v1/agenda/place", b)
    }

    // ---- lieux

    func places() async throws -> [Place] {
        if demo { return DemoBox.places }
        return try await fetch([Place].self, "/api/v1/places")
    }

    func savePlace(_ name: String, _ s: Spot, aliases: [String] = []) async throws {
        if demo {
            DemoBox.places.removeAll { $0.name == name }
            DemoBox.places.append(Place(name: name, address: s.address ?? s.name, lat: s.lat ?? 0, lon: s.lon ?? 0))
            return
        }
        var b: [String: Any] = ["name": name, "address": s.address ?? s.name, "aliases": aliases]
        if let la = s.lat, let lo = s.lon { b["lat"] = la; b["lon"] = lo }
        try await post("/api/v1/places", b)
    }

    func deletePlace(_ name: String) async throws {
        if demo { DemoBox.places.removeAll { $0.name == name }; return }
        try await post("/api/v1/places/" + esc(name), method: "DELETE")
    }

    // ---- tarifs et bornes

    func myTariffs() async throws -> [MyTariff] {
        if demo { return DemoBox.tariffs }
        return try await fetch([MyTariff].self, "/api/v1/my-tariffs")
    }

    func tariff(_ station: String) async throws -> Tariff? {
        if demo { return DemoBox.tariffs.first { $0.id_station == station }?.form }
        return try await fetch(Tariff?.self, "/api/v1/my-tariff/" + esc(station))
    }

    func setTariff(_ station: String, name: String, _ t: Tariff?) async throws {
        if demo {
            DemoBox.tariffs.removeAll { $0.id_station == station }
            if let t { DemoBox.tariffs.append(MyTariff(id_station: station, name: name, form: t)) }
            return
        }
        try await post("/api/v1/my-tariff/" + esc(station), t?.body, method: t == nil ? "DELETE" : "POST")
    }

    /// Le rang d'une borne favorite (1 à 3), ou rien pour la retirer. Rend tous les rangs : les autres glissent.
    func setFavorite(_ station: String, rank: Int?) async throws -> [String: Int] {
        if demo { DemoBox.rank(station, rank); return DemoBox.ranks }
        return rank == nil
            ? try await fetch([String: Int].self, "/api/v1/favorites/" + esc(station), method: "DELETE")
            : try await fetch([String: Int].self, "/api/v1/favorites", method: "POST", body: ["id_station": station, "rank": rank!])
    }

    /// Ce que tu as constaté sur place : ok, degrade, ko, absent.
    func checkin(_ station: String, _ status: String, kw: Double? = nil) async throws {
        if demo { return }
        var b: [String: Any] = ["id_station": station, "status": status]
        if let kw { b["observed_kw"] = kw }
        try await post("/api/v1/checkins", b)
    }

    /// Toutes tes favorites, même loin de la voiture.
    func favorites() async throws -> [Glance.Favorite] {
        if demo {
            return DemoBox.stations.filter { $0.favorite_rank != nil }
                .map { .init(id_station: $0.id, name: $0.name, rank: $0.favorite_rank!, free: 0, total: 0) }
        }
        return try await fetch([Glance.Favorite].self, "/api/v1/favorites?radius_km=2000")
    }

    /// Une recharge du Bilan : où, et le prix payé (champ absent : inchangé).
    func annotate(_ start: String, station: String? = nil, clear: Bool = false, paid: Double? = nil, clearPaid: Bool = false) async throws {
        if demo { return }
        var b: [String: Any] = ["start_ts": start]
        if let station { b["id_station"] = station }
        if clear { b["clear_station"] = true }
        if clearPaid { b["paid_eur"] = -1 } else if let paid { b["paid_eur"] = paid }
        try await post("/api/v1/charges/annotate", b)
    }

    // ---- stationnement

    /// `path` : rien pour lire, « pause », « resume », « snooze?days=7 », « snooze?until=2026-12-31 ».
    func parking(_ path: String? = nil) async throws -> Parking {
        if demo { return DemoBox.parking(path) }
        return try await fetch(Parking.self, "/api/v1/parking" + (path.map { "/" + $0 } ?? ""), method: path == nil ? "GET" : "POST")
    }

    func setParking(end: Date?, zone: String? = nil, price: Double? = nil) async throws -> Parking {
        if demo { DemoBox.parkingEnd = end; return DemoBox.parking(nil) }
        var b: [String: Any] = [:]
        if let end { b["end"] = Clock.day(end) + "T" + Clock.hm(end) }
        if let zone { b["zone"] = zone }
        if let price { b["price_eur"] = price }
        return try await fetch(Parking.self, "/api/v1/parking", method: "POST", body: b)
    }

    func setParkingRule(_ change: [String: Any]) async throws {
        if demo { return }
        try await post("/api/v1/parking/settings", change)
    }

    // ---- la voiture

    func prefs() async throws -> Prefs {
        if demo { return DemoBox.prefs }
        return try await fetch(Prefs.self, "/api/v1/prefs")
    }

    func setPrefs(nickname: String, since: Date?, km: Double?) async throws -> Prefs {
        if demo {
            DemoBox.prefs = Prefs(nickname: nickname.isEmpty ? nil : nickname, owned_since: since.map(Clock.day), owned_km: km)
            return DemoBox.prefs
        }
        return try await fetch(Prefs.self, "/api/v1/prefs", method: "POST",
                               body: ["nickname": nickname, "owned_since": since.map(Clock.day) ?? "", "owned_km": km ?? -1])
    }

    func carInfo(refresh: Bool = false) async throws -> CarInfo {
        if demo { return CarInfo(plate: "AB-123-CD", vin: "VF1EXEMPLE0000000", delivery_date: "2025-03-14", first_registration: "2025-03-10") }
        return refresh ? try await fetch(CarInfo.self, "/api/v1/vehicle/info/refresh", method: "POST")
            : try await fetch(CarInfo.self, "/api/v1/vehicle/info")
    }

    // ---- la charge en cours et les rappels

    func milestones() async throws -> Milestones {
        if demo {
            let at = { (m: Double) in Clock.iso(Date().addingTimeInterval(m * 60)) }
            return Milestones(kw: 21, steps: [.init(soc: 80, at: at(26)), .init(soc: 90, at: at(60)), .init(soc: 100, at: at(118))])
        }
        return try await fetch(Milestones.self, "/api/v1/session/milestones")
    }

    func chargeCurve() async throws -> ChargeCurve {
        if demo {
            let at = { (m: Double) in Clock.iso(Date().addingTimeInterval(m * 60)) }
            let line = { (p: [(Double, Double)]) in p.map { ChargeCurve.Point(t: at($0.0), soc: $0.1) } }
            return ChargeCurve(target: 80, plan: line([(-34, 41), (0, 64), (26, 80), (60, 90), (118, 100)]),
                               real: line([(-34, 41), (-22, 50), (-11, 57), (0, 64)]))
        }
        return try await fetch(ChargeCurve.self, "/api/v1/session/curve")
    }

    /// Le rappel de débranchement : « soc=90 », « minutes=60 », « until=… », « at=target » ou « off=1 ».
    func remindUnplug(_ sid: Int, _ choice: String) async throws -> Remind {
        if demo { return Remind(remind: choice == "off=1" ? "off" : "time", at: Clock.iso(Date().addingTimeInterval(3600))) }
        return try await fetch(Remind.self, "/api/v1/session/remind?sid=\(sid)&\(choice)", method: "POST")
    }

    func reminder(_ key: String) async throws -> Reminder { try await fetch(Reminder.self, "/api/v1/reminders?key=" + esc(key)) }

    func snoozeReminder(_ key: String, _ choice: String) async throws -> Remind {
        try await fetch(Remind.self, "/api/v1/reminders/snooze?key=" + esc(key) + "&" + choice, method: "POST")
    }

    func stopReminder(_ key: String) async throws { try await post("/api/v1/reminders/off?key=" + esc(key)) }

    /// Une date dans une adresse : le « + » du fuseau s'y lirait comme une espace.
    func until(_ d: Date) -> String { "until=" + esc(Clock.iso(d)) }
}

/// La mémoire du mode démo : ce qu'on y ajoute s'affiche comme en vrai, jusqu'à la fermeture de l'appli.
enum DemoBox {
    nonisolated(unsafe) static var trips: [TripItem] = []
    nonisolated(unsafe) static var places: [Place] = [
        Place(name: "Chalet", address: "Chamrousse", lat: 45.109, lon: 5.874),
        Place(name: "Chez Camille", address: "Voiron", lat: 45.364, lon: 5.592),
    ]
    nonisolated(unsafe) static var tariffs: [MyTariff] = [
        MyTariff(id_station: "FRDEMO0000001", name: "Parking du Marché", form: Tariff(eur_kwh: 0.37)),
    ]
    nonisolated(unsafe) static var prefs = Prefs(owned_since: "2025-03-14", owned_km: 12)
    nonisolated(unsafe) static var parkingEnd: Date? = Calendar.current.date(byAdding: .day, value: 9, to: .now)
    nonisolated(unsafe) static var paused = false

    nonisolated(unsafe) static var ranks: [String: Int] = Dictionary(uniqueKeysWithValues: Station.demo.compactMap { s in s.favorite_rank.map { (s.id, $0) } })

    private static let started = Date()
    static var stations: [Station] { Station.demo.map { var s = $0; s.favorite_rank = ranks[s.id]; s.seen = started; return s } }

    /// Comme le serveur : les autres favorites glissent, sans trou.
    static func rank(_ id: String, _ r: Int?) {
        var o = ranks.filter { $0.key != id }.sorted { $0.value < $1.value }.map(\.key)
        if let r { o.insert(id, at: min(o.count, r - 1)) }
        ranks = Dictionary(uniqueKeysWithValues: o.enumerated().map { ($1, $0 + 1) })
    }

    static func saveTrip(id: Int?, to s: Spot, depart: Date, roundTrip: Bool) {
        trips.removeAll { $0.id == id }
        trips.append(TripItem(title: s.name, depart: Clock.iso(depart), round_trip: roundTrip, source: "semaine", verdict: "prevoir",
                              headline: "En démo, rien n'est calculé : ton serveur dira combien de batterie il te faudra.",
                              needs_place: false, id: id ?? Int.random(in: 1...99_999), place: s.name, address: s.address,
                              lat: s.lat, lon: s.lon))
    }

    static func parking(_ path: String?) -> Parking {
        if path == "pause" { paused = true } else if path != nil { paused = false }
        let end = parkingEnd
        let next = end.map { Clock.iso($0.addingTimeInterval(-2 * 86400)) }
        return Parking(end: end.map { Clock.day($0) + "T" + Clock.hm($0) }, zone: "Centre", price_eur: 20, source: "appli",
                       days_left: end.map { $0.timeIntervalSinceNow / 86400 }, paused: paused, next_reminder: paused ? nil : next,
                       settings: .init(lead_days: 2, hour: "19:00", daily: true))
    }
}
