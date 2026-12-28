import Foundation
import Security

/// Où est le serveur et avec quelle clé. L'adresse vit dans le groupe d'applis (l'appli et ses widgets la lisent),
/// la clé dans le trousseau partagé ; jamais dans le code ni dans une adresse.
enum Server {
    /// Groupe d'applis partagé (appli, widgets, montre), tiré de l'identifiant de l'appli (`EL_BUNDLE_ID`).
    static let group: String = {
        if let g = Bundle.main.object(forInfoDictionaryKey: "ELAppGroup") as? String, !g.hasPrefix("$(") { return g }
        return "group.com.cajyl.electronlibre"
    }()
    static let defaultURL = ""  // rien par défaut : le QR code du serveur (ou la saisie) le donne
    private static let urlKey = "serverURL"
    private static let account = "api-key"
    private static let service: String = {
        // même nom pour l'appli et ses widgets : l'identifiant de base, sans le suffixe de l'extension
        let id = Bundle.main.bundleIdentifier ?? "com.cajyl.electronlibre"
        return id.replacingOccurrences(of: ".widgets", with: "").replacingOccurrences(of: ".watchkitapp", with: "")
    }()

    /// Une adresse en clair (http) n'est acceptée que vers l'iPhone lui-même (développement) ou une adresse
    /// Tailscale (100.64.0.0/10, déjà chiffrée par WireGuard) : ailleurs, la clé passerait en clair sur le réseau.
    static func plainHTTPAllowed(host: String) -> Bool {
        let h = host.lowercased()
        if h == "localhost" || h == "127.0.0.1" || h == "::1" { return true }
        let p = h.split(separator: ".").compactMap { Int($0) }
        return p.count == 4 && p[0] == 100 && (64...127).contains(p[1])
    }

    /// Adresse spéciale : données d'exemple, aucun appel réseau.
    static let demoURL = "demo"
    static var isDemo: Bool { url.lowercased() == demoURL }

    static var shared: UserDefaults { UserDefaults(suiteName: group) ?? .standard }

    static var url: String {
        get { shared.string(forKey: urlKey) ?? defaultURL }
        set { shared.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: urlKey) }
    }

    // ---- la démonstration ne coûte rien (24/12/2026) : l'adresse du serveur relié attend ici, sa clé reste dans le trousseau, et
    // rien ne part pendant ce temps (chaque appel s'arrête avant le réseau). « Quitter la démo » remet tout en place.
    private static let asideKey = "serveurGarde"
    private static let asideCarKey = "voitureGardee"
    static var aside: String? { shared.string(forKey: asideKey).flatMap { $0.isEmpty ? nil : $0 } }
    /// L'adresse du serveur relié, démo ou pas ; vide s'il n'y en a jamais eu.
    static var linkedURL: String { isDemo ? aside ?? "" : url }

    static func enterDemo() {
        if !isDemo, !url.isEmpty {
            shared.set(url, forKey: asideKey)
            shared.set(mine, forKey: asideCarKey)
        }
        url = demoURL
    }

    /// Rend l'adresse d'avant la démo, et la voiture que cet iPhone suivait.
    static func leaveDemo() -> Int {
        let car = max(1, shared.integer(forKey: asideCarKey))
        url = aside ?? ""
        dropAside()
        return car
    }

    static func dropAside() {
        shared.removeObject(forKey: asideKey)
        shared.removeObject(forKey: asideCarKey)
    }

    // ---- clé dans le trousseau (partagé avec les widgets quand la signature le permet)
    private static var accessGroup: String? {
        guard let g = Bundle.main.object(forInfoDictionaryKey: "ELKeychainGroup") as? String,
              !g.hasPrefix("$(") else { return nil }
        return g
    }

    private static func query(group: String?) -> [String: Any] {
        var q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: account]
        if let group { q[kSecAttrAccessGroup as String] = group }
        return q
    }

    /// Une clé et le serveur qui l'a donnée, rangés ensemble (24/12/2026) : `API.request` ne l'envoie à aucun autre, même si l'adresse
    /// change pendant qu'une demande se prépare, dans l'appli ou dans un widget.
    struct Secret: Equatable { let value: String; let home: String }

    /// Ce qui fait un serveur : protocole, nom et port. Deux ports du même hôte sont deux serveurs.
    static func home(_ url: String) -> String? {
        guard let u = URL(string: url.trimmingCharacters(in: .whitespacesAndNewlines)), let s = u.scheme?.lowercased(),
              let h = u.host()?.lowercased(), !h.isEmpty else { return nil }
        return "\(s)://\(h):\(u.port ?? (s == "https" ? 443 : 80))"
    }

    static var secret: Secret? {
        for g in [accessGroup, nil] {
            var q = query(group: g)
            q[kSecReturnData as String] = true
            q[kSecReturnAttributes as String] = true
            q[kSecMatchLimit as String] = kSecMatchLimitOne
            var out: AnyObject?
            if SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let item = out as? [String: Any],
               let d = item[kSecValueData as String] as? Data, let v = String(data: d, encoding: .utf8) {
                // rangée avant le 24/12/2026, elle ne dit pas d'où elle vient : c'est celle du serveur relié
                let from = (item[kSecAttrGeneric as String] as? Data).flatMap { String(data: $0, encoding: .utf8) }
                return Secret(value: v, home: from ?? home(linkedURL) ?? "")
            }
        }
        return nil
    }
    static var key: String? { secret?.value }

    /// Relier un serveur, ou n'en garder aucun. Dans cet ordre : l'ancienne clé s'en va, l'adresse change, la nouvelle arrive.
    static func link(_ address: String, key value: String?) {
        setKey(nil)
        url = address
        dropAside()
        setKey(value)
    }

    /// La clé du serveur relié ; nil l'efface.
    static func setKey(_ value: String?) {
        for g in [accessGroup, nil] { SecItemDelete(query(group: g) as CFDictionary) }
        guard let v = value?.trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty, let from = home(linkedURL) else { return }
        var q = query(group: accessGroup)
        q[kSecValueData as String] = Data(v.utf8)
        q[kSecAttrGeneric as String] = Data(from.utf8)
        // lisible par les widgets écran verrouillé, mais jamais recopiée par une sauvegarde vers un autre iPhone (16/12/2026)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        if SecItemAdd(q as CFDictionary, nil) != errSecSuccess {
            var local = query(group: nil)  // sans groupe partagé (signature locale) : l'appli seule
            local[kSecValueData as String] = Data(v.utf8)
            local[kSecAttrGeneric as String] = Data(from.utf8)
            local[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            SecItemAdd(local as CFDictionary, nil)
        }
    }

    /// Une clé rangée avant le 16/12/2026 suivait les sauvegardes chiffrées vers un autre iPhone : elle reste où elle
    /// est (pas d'effacement), seule son accessibilité change, une fois.
    static func keepKeyOnThisDevice() {
        let flag = "keyThisDeviceOnly"
        guard !shared.bool(forKey: flag) else { return }
        for g in [accessGroup, nil] {
            let attrs = [kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
            SecItemUpdate(query(group: g) as CFDictionary, attrs as CFDictionary)
        }
        shared.set(true, forKey: flag)
    }

    /// Une clé d'avant le 24/12/2026 apprend, une fois, de quel serveur elle vient.
    static func nameKeyHome() {
        let flag = "keyHome"
        guard !shared.bool(forKey: flag), let from = home(linkedURL) else { return }
        for g in [accessGroup, nil] { SecItemUpdate(query(group: g) as CFDictionary, [kSecAttrGeneric as String: Data(from.utf8)] as CFDictionary) }
        shared.set(true, forKey: flag)
    }

    // ---- plusieurs voitures (23/12/2026)
    /// « Ma voiture » sur cet iPhone : celle des widgets, de l'activité en direct, des alarmes, de Siri et de la montre.
    static var mine: Int {
        get { max(1, shared.integer(forKey: "maVoiture")) }
        set { shared.set(newValue, forKey: "maVoiture") }
    }
    /// La voiture à l'écran de l'appli, choisie dans le garage ; les widgets et Siri ne la connaissent pas.
    static var shown: Int?
    static var car: Int { shown ?? mine }

    /// Les voitures du serveur, gardées pour ouvrir l'appli sur le garage sans attendre.
    static var cars: [GarageCar] {
        get { isDemo ? (shared.bool(forKey: "demoDuo") ? GarageCar.demo : []) : shared.data(forKey: "voitures").flatMap { try? JSONDecoder().decode([GarageCar].self, from: $0) } ?? [] }
        set { shared.set(try? JSONEncoder().encode(newValue), forKey: "voitures") }
    }

    // ---- dernier résumé reçu (de ma voiture), pour que les widgets affichent quelque chose tout de suite
    private static let cacheKey = "lastGlance"

    static var cached: Glance? {
        guard let d = shared.data(forKey: cacheKey) else { return nil }
        return try? JSONDecoder().decode(Glance.self, from: d)
    }

    static func cache(_ g: Glance) {
        if let d = try? JSONEncoder().encode(g) { shared.set(d, forKey: cacheKey) }
    }

    /// Le résumé gardé, s'il vient d'arriver : chaque relève de l'appli réveille tous les widgets, qui n'ont pas à redemander
    /// au serveur ce qu'elle vient de recevoir.
    static var fresh: Glance? {
        guard !isDemo, let g = cached, let sent = Fmt.date(g.updated_at), (-20...20).contains(sent.timeIntervalSinceNow) else { return nil }
        return g
    }

    /// Un autre serveur, ou la clé oubliée : plus rien de la voiture d'avant.
    static func forgetCar() { shared.removeObject(forKey: cacheKey) }
}

/// Le réseau de l'appli et de ses widgets : aucune réponse ne s'écrit sur l'iPhone (24/12/2026). La session ordinaire d'iOS les gardait
/// dans un fichier, avec la clé envoyée, la plaque, la position et les trajets.
enum Net {
    static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.urlCache = nil
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.httpShouldSetCookies = false
        return URLSession(configuration: c)
    }()

    /// Efface ce que les versions d'avant ont laissé. L'appli et ses widgets ont chacun leur dossier : chacun vide le sien.
    static func wipeOldCache() {
        let fm = FileManager.default
        guard let id = Bundle.main.bundleIdentifier, let caches = fm.urls(for: .cachesDirectory, in: .userDomainMask).first else { return }
        let dir = caches.appendingPathComponent(id)
        for f in ["Cache.db", "Cache.db-wal", "Cache.db-shm", "fsCachedData"] { try? fm.removeItem(at: dir.appendingPathComponent(f)) }
    }
}

/// Relier cet iPhone à un serveur : son QR code (electronlibre://pair?s=<serveur>&c=<code>) s'échange contre la clé
/// de cet appareil, rangée dans le trousseau. Rien à taper, rien à copier (8/12/2026).
enum Pairing {
    struct Link: Equatable { let server: String; let code: String }

    /// Lit un lien d'appairage ; refuse un serveur en clair hors de la machine elle-même (la clé n'y passerait pas
    /// chiffrée).
    static func parse(_ url: URL) -> Link? {
        guard url.scheme?.lowercased() == "electronlibre", url.host?.lowercased() == "pair",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
              let s = items.first(where: { $0.name == "s" })?.value,
              let c = items.first(where: { $0.name == "c" })?.value, !c.isEmpty, c.count <= 100,
              let su = URL(string: s), let host = su.host?.lowercased() else { return nil }
        guard su.scheme == "https" || (su.scheme == "http" && Server.plainHTTPAllowed(host: host)) else { return nil }
        return Link(server: s, code: c)
    }

    static func claim(_ link: Link, name: String) async throws {
        var api = API()
        api.baseURL = link.server
        api.key = nil
        api.car = 1
        let d = try await api.send(try api.request("/api/v1/pairing/claim", method: "POST", body: ["code": link.code, "name": name]))
        guard let key = (try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["key"] as? String, key.hasPrefix("el_") else {
            throw APIError.http(0, "Réponse inattendue du serveur.")
        }
        Server.link(link.server, key: key)
    }
}

enum APIError: LocalizedError {
    case badURL, unauthorized, http(Int, String?), offline(String)

    /// Pourquoi le serveur ne répond pas, et où regarder : dit par l'appli, parce qu'iOS le dit parfois en anglais.
    static func network(_ e: Error) -> APIError {
        let why: String
        switch (e as? URLError)?.code {
        case .notConnectedToInternet?, .dataNotAllowed?: return .offline("Cet iPhone n'a pas de réseau.")
        case .appTransportSecurityRequiresSecureConnection?:
            return .offline("iOS refuse cette adresse en clair (http). Prends l'adresse https de ton serveur.")
        case .timedOut?: why = "pas de réponse"
        case .cannotFindHost?, .dnsLookupFailed?: why = "adresse introuvable"
        case .cannotConnectToHost?: why = "connexion refusée"
        case .networkConnectionLost?: why = "connexion coupée"
        case .secureConnectionFailed?, .serverCertificateUntrusted?, .serverCertificateHasBadDate?, .serverCertificateNotYetValid?,
             .serverCertificateHasUnknownRoot?: why = "certificat refusé"
        default: why = (e as NSError).localizedDescription
        }
        return .offline("Serveur injoignable (\(why)). Tailscale est-il actif ?")
    }

    var errorDescription: String? {
        switch self {
        case .badURL: return "Adresse du serveur invalide."
        case .unauthorized: return "Ton serveur ne reconnaît pas cet iPhone. Relie-le de nouveau : appli web, Plus, Appareils."
        // une route que le serveur ne connaît pas (« Not Found », « Method Not Allowed ») : il date d'avant l'appli
        case .http(404, "Not Found"), .http(405, _): return "Ton serveur est plus ancien que l'appli. Mets-le à jour pour faire ça ici."
        case .http(let code, let detail): return detail?.capitalizedFirstLetter ?? "Le serveur a répondu \(code)."
        case .offline(let text): return text
        }
    }

    /// Cette voiture a été retirée du serveur : il refuse, plutôt que de répondre pour une autre.
    var carGone: Bool { if case .http(404, let d?) = self { return d.hasPrefix("cette voiture n'est plus suivie") }; return false }
}

extension Error {
    /// Ce qu'on en montre ; une demande annulée (onglet quitté, voiture changée) n'est pas une panne.
    var shown: String? { self is CancellationError || (self as? URLError)?.code == .cancelled ? nil : localizedDescription }
}

/// Le client de l'API v1. Toutes les routes exigent la clé (en-tête Authorization).
struct PushStatus: Codable, Equatable {
    var ready: Bool
    var prefs: [String: Bool]
    var devices: Int
    var last_ok: String?
    var last_error: String?
    /// Les canaux de diffusion des activités (trip, charge) : le serveur les met à jour par là (10/12/2026).
    var channels: [String: String]? = nil
}

struct ServerSettings: Codable, Equatable {
    var poll_driving: Bool
    var poll_minutes: [String: Double]
    var awake: Bool
    var moving: Bool
    var quota_hits: Int
    /// Les boutons des notifications ouvrent l'appli (nil : jamais choisi, ou serveur plus ancien).
    var app_links: Bool? = nil
    /// Prix TTC ou hors taxe (nil : serveur plus ancien, le réglage ne se montre pas).
    var prices: Glance.Prices? = nil
    /// Le rappel du soir et l'alarme pour aller charger, « 20:00 » (nil : serveur plus ancien).
    var evening_time: String? = nil
}

struct API {
    var baseURL = Server.url
    var key = Server.secret
    /// La voiture dont on parle : celle de l'écran, sauf mention contraire.
    var car = Server.car

    /// Pour tout ce qui vit hors de l'écran (widgets, activité en direct, alarmes, Siri, montre).
    static var mine: API { API(car: Server.mine) }
    /// Le serveur relié, démonstration en cours ou pas ; nil s'il n'y en a jamais eu.
    static var linked: API? { Server.linkedURL.isEmpty ? nil : API(baseURL: Server.linkedURL, car: 1) }

    func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) throws -> URLRequest {
        guard let u = URL(string: baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + path) else {
            throw APIError.badURL
        }
        if u.scheme?.lowercased() == "http", !Server.plainHTTPAllowed(host: u.host ?? "") {
            throw APIError.http(0, "Adresse en clair (http) : la clé passerait en clair sur le réseau. Prends l'adresse https du serveur (tailscale serve) ou son adresse Tailscale (100.x.y.z).")
        }
        var r = URLRequest(url: u, timeoutInterval: 20)
        r.httpMethod = method
        if let key, !key.value.isEmpty {
            guard key.home == Server.home(baseURL) else { throw APIError.unauthorized }   // la clé d'un autre serveur ne part jamais
            r.setValue("Bearer \(key.value)", forHTTPHeaderField: "Authorization")
        }
        if car > 1 { r.setValue("\(car)", forHTTPHeaderField: "X-Voiture") }
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        return r
    }

    /// Cette demande porte-t-elle encore l'adresse et la clé de cet iPhone ? La clé compte autant que l'adresse : retirée ou changée
    /// pendant que la réponse est en route, elle ne laisse rien revenir (24/12/2026).
    var isCurrent: Bool { baseURL == Server.url && key == Server.secret }

    func send(_ r: URLRequest) async throws -> Data {
        // un autre serveur ou une autre clé pendant la demande : sa réponse ne va nulle part (écran, widgets, montre, activités, photo).
        // Un serveur qu'on essaie avant de le relier, ou l'ancien qu'on fait taire, n'est pas celui de l'iPhone : rien à comparer
        let ours = isCurrent
        let data: Data, resp: URLResponse
        do { (data, resp) = try await Net.session.data(for: r) } catch {
            if (error as? URLError)?.code == .cancelled { throw CancellationError() }  // un écran quitté n'est pas une panne
            throw APIError.network(error)
        }
        if ours, !isCurrent { throw CancellationError() }
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 { throw APIError.unauthorized }
        guard (200..<300).contains(code) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
            throw APIError.http(code, detail)
        }
        return data
    }

    var demo: Bool { baseURL.lowercased() == Server.demoURL }

    func glance() async throws -> Glance {
        if demo { return car == 2 ? .demoSecond : Server.shared.string(forKey: "demoTrajet").map({ $0 != "0" }) == true ? .demoDrive : .demoCharge(Server.shared.string(forKey: "demoCharge")) }
        let asked = Date()
        let g = try JSONDecoder().decode(Glance.self, from: try await send(try request("/api/v1/glance"))).received(asked: asked)
        if car == Server.mine, isCurrent {
            Server.cache(g)
            if !isCurrent { Server.forgetCar(); throw CancellationError() }   // retirée pendant l'écriture
        }
        return g
    }

    /// Les voitures du serveur, chacune avec son résumé ; aucune si le serveur est plus ancien.
    func cars() async throws -> [GarageCar] {
        if demo { return Server.shared.bool(forKey: "demoDuo") ? GarageCar.demo : [] }
        struct Reply: Decodable { var cars: [GarageCar] }
        do {
            let asked = Date()
            return try JSONDecoder().decode(Reply.self, from: try await send(try request("/api/v1/cars"))).cars
                .map { var c = $0; c.glance = c.glance.received(asked: asked); return c }
        }
        catch APIError.http(404, "Not Found") { return [] }
    }

    /// L'état de mes bornes, redemandé à la base nationale s'il a plus de 5 min (appli et widget « Mes bornes »).
    func favoritesLive() async throws -> Glance.Favorites {
        if demo { var f = Glance.demoFavorites; f.age_min = 0; f.received = Demo.iso(.now); return f }
        var f = try JSONDecoder().decode(Glance.Favorites.self, from: try await send(try request("/api/v1/favorites/live")))
        f.received = Demo.iso(.now)
        return f
    }

    /// Le rendu officiel de la voiture gardé sur le serveur (vues : droite, gauche, avant, dessus, trois_quarts).
    func image(_ view: String = "droite") async throws -> Data {
        if demo { throw APIError.http(404, "pas de photo en démo") }
        return try await send(try request("/api/vehicle/image/\(view)"))
    }

    @discardableResult
    func setLimit(_ pct: Int) async throws -> String {
        if demo { return "\(pct) % (démo, rien envoyé)" }
        let d = try await send(try request("/api/v1/charge/limit", method: "POST", body: ["pct": pct]))
        return ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "limite à \(pct) %"
    }

    /// La clim de la voiture (Renault « hvac-start ») : elle chauffe ou refroidit l'habitacle jusqu'à la température.
    @discardableResult
    func startClimate(temperature: Double? = nil) async throws -> String {
        if demo { return "lancée" }
        let body: [String: Any] = temperature.map { ["temperature": $0] } ?? [:]
        let d = try await send(try request("/api/v1/climate/start", method: "POST", body: body))
        let detail = ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "lancé"
        return detail == "lancé" ? "lancée" : detail
    }

    /// Le bouton d'un message : le serveur a donné le chemin de l'action, l'iPhone l'appelle avec sa propre clé.
    func press(_ path: String) async throws {
        if demo { return }
        _ = try await send(try request(path, method: "POST"))
    }

    /// Retrouver la voiture : faire clignoter les feux, ou klaxonner (Renault « lights-start », « horn-start »).
    @discardableResult
    func findCar(horn: Bool) async throws -> String {
        if demo { return horn ? "klaxon demandé" : "feux demandés" }
        let d = try await send(try request(horn ? "/api/v1/vehicle/horn" : "/api/v1/vehicle/lights", method: "POST", body: [:]))
        return ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "demandé"
    }

    // ---- notifications d'Apple et réglages du serveur (10/12/2026)

    /// Ce que cet iPhone envoie à chaque lancement : ses jetons et ses envies (champ absent : inchangé).
    @discardableResult
    func registerPush(_ body: [String: Any]) async throws -> PushStatus {
        if demo { return PushStatus(ready: false, prefs: [:], devices: 0, last_ok: nil, last_error: nil) }
        return try JSONDecoder().decode(PushStatus.self, from: try await send(try request("/api/v1/push", method: "POST", body: body)))
    }

    #if os(iOS)
    /// Avant d'oublier la clé ou de changer de serveur : celui-ci n'envoie plus rien à cet iPhone. S'il ne répond pas, tant pis.
    func quiet() async {
        guard !demo, let key, !key.value.isEmpty else { return }
        let off = ["badge", "live_charge", "live_trip", "alerts", "evening_alarm", "other_cars"].reduce(into: [String: Bool]()) { $0[$1] = false }
        guard var r = try? request("/api/v1/push", method: "POST", body: ["bundle": PushEnv.appBundle, "env": PushEnv.current, "prefs": off]) else { return }
        r.timeoutInterval = 6
        _ = try? await send(r)
    }
    #endif

    /// Le serveur fait sonner cet iPhone, comme le soir.
    func testAlarm() async throws { _ = try await send(try request("/api/v1/push/alarm-test", method: "POST")) }

    func pushStatus() async throws -> PushStatus {
        if demo { return PushStatus(ready: false, prefs: [:], devices: 0, last_ok: nil, last_error: nil) }
        return try JSONDecoder().decode(PushStatus.self, from: try await send(try request("/api/v1/push")))
    }

    /// Le jeton d'une activité en direct en cours ; nil quand elle s'est terminée sur l'iPhone.
    func pushActivity(kind: String, id: String, token: String?) async throws {
        if demo { return }
        var body: [String: Any] = ["kind": kind, "activity_id": id]
        if let token { body["token"] = token }
        _ = try await send(try request("/api/v1/push/activity", method: "POST", body: body))
    }

    func settings(pollDriving: Bool? = nil, appLinks: Bool? = nil, pricesHT: Bool? = nil, evening: String? = nil) async throws -> ServerSettings {
        if demo {
            return ServerSettings(poll_driving: true, poll_minutes: ["repos": 30, "branchee": 10, "eveillee": 5], awake: false, moving: false, quota_hits: 0,
                                  prices: .init(ht: pricesHT ?? Prices.ht, vat_rate: 20), evening_time: evening ?? "20:00")
        }
        var body: [String: Any] = [:]
        if let pollDriving { body["poll_driving"] = pollDriving }
        if let appLinks { body["app_links"] = appLinks }
        if let pricesHT { body["prices_ht"] = pricesHT }
        if let evening { body["evening_time"] = evening }
        let r = try body.isEmpty ? request("/api/v1/settings") : request("/api/v1/settings", method: "POST", body: body)
        return try JSONDecoder().decode(ServerSettings.self, from: try await send(r))
    }

    /// « Est-ce que ça charge ? » : le serveur demande à Renault tout de suite et répond en une phrase.
    func chargeCheck() async throws -> String {
        if demo { return "Oui, ça charge : environ 21,4 kW. \(Fmt.num(Glance.demo.car.soc)) %." }
        let d = try await send(try request("/api/v1/vehicle/check", method: "POST"))
        return ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "Je ne sais pas."
    }

    /// « Je prends la voiture » : le serveur relève de près pendant 30 min.
    @discardableResult
    func carAwake(minutes: Int = 30) async throws -> String {
        if demo { return "relevés serrés (démo)" }
        let d = try await send(try request("/api/v1/vehicle/awake", method: "POST", body: ["minutes": minutes]))
        return ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "noté"
    }

    @discardableResult
    func stopClimate() async throws -> String {
        if demo { return "arrêtée" }
        let d = try await send(try request("/api/v1/climate/stop", method: "POST", body: [:]))
        return ((try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["detail"] as? String) ?? "arrêtée"
    }
}
