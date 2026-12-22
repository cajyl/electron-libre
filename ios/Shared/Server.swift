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

    static var key: String? {
        for g in [accessGroup, nil] {
            var q = query(group: g)
            q[kSecReturnData as String] = true
            q[kSecMatchLimit as String] = kSecMatchLimitOne
            var out: AnyObject?
            if SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data {
                return String(data: d, encoding: .utf8)
            }
        }
        return nil
    }

    static func setKey(_ value: String?) {
        for g in [accessGroup, nil] { SecItemDelete(query(group: g) as CFDictionary) }
        guard let v = value?.trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty else { return }
        var q = query(group: accessGroup)
        q[kSecValueData as String] = Data(v.utf8)
        // lisible par les widgets écran verrouillé, mais jamais recopiée par une sauvegarde vers un autre iPhone (16/12/2026)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        if SecItemAdd(q as CFDictionary, nil) != errSecSuccess {
            var local = query(group: nil)  // sans groupe partagé (signature locale) : l'appli seule
            local[kSecValueData as String] = Data(v.utf8)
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

    // ---- dernier résumé reçu, pour que les widgets affichent quelque chose tout de suite
    private static let cacheKey = "lastGlance"

    static var cached: Glance? {
        guard let d = shared.data(forKey: cacheKey) else { return nil }
        return try? JSONDecoder().decode(Glance.self, from: d)
    }

    static func cache(_ g: Glance) {
        if let d = try? JSONEncoder().encode(g) { shared.set(d, forKey: cacheKey) }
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
        let d = try await api.send(try api.request("/api/v1/pairing/claim", method: "POST", body: ["code": link.code, "name": name]))
        guard let key = (try? JSONSerialization.jsonObject(with: d) as? [String: Any])?["key"] as? String, key.hasPrefix("el_") else {
            throw APIError.http(0, "Réponse inattendue du serveur.")
        }
        Server.url = link.server
        Server.setKey(key)
    }
}

enum APIError: LocalizedError {
    case badURL, unauthorized, http(Int, String?), offline(String)

    var errorDescription: String? {
        switch self {
        case .badURL: return "Adresse du serveur invalide."
        case .unauthorized: return "Ton serveur ne reconnaît pas cet iPhone. Relie-le de nouveau : appli web, Plus, Appareils."
        // une route que le serveur ne connaît pas (« Not Found », « Method Not Allowed ») : il date d'avant l'appli
        case .http(404, "Not Found"), .http(405, _): return "Ton serveur est plus ancien que l'appli. Mets-le à jour pour faire ça ici."
        case .http(let code, let detail): return detail ?? "Le serveur a répondu \(code)."
        case .offline(let why): return "Serveur injoignable (\(why)). Tailscale est-il actif ?"
        }
    }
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
}

struct API {
    var baseURL = Server.url
    var key = Server.key

    func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) throws -> URLRequest {
        guard let u = URL(string: baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + path) else {
            throw APIError.badURL
        }
        if u.scheme?.lowercased() == "http", !Server.plainHTTPAllowed(host: u.host ?? "") {
            throw APIError.http(0, "Adresse en clair (http) : la clé passerait en clair sur le réseau. Prends l'adresse https du serveur (tailscale serve) ou son adresse Tailscale (100.x.y.z).")
        }
        var r = URLRequest(url: u, timeoutInterval: 20)
        r.httpMethod = method
        if let key, !key.isEmpty { r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        return r
    }

    func send(_ r: URLRequest) async throws -> Data {
        let data: Data, resp: URLResponse
        do { (data, resp) = try await URLSession.shared.data(for: r) } catch {
            throw APIError.offline((error as NSError).localizedDescription)
        }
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
        if demo { return Server.shared.bool(forKey: "demoTrajet") ? .demoDrive : .demo }
        let g = try JSONDecoder().decode(Glance.self, from: try await send(try request("/api/v1/glance")))
        Server.cache(g)
        return g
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

    func settings(pollDriving: Bool? = nil, appLinks: Bool? = nil) async throws -> ServerSettings {
        if demo { return ServerSettings(poll_driving: true, poll_minutes: ["repos": 30, "branchee": 10, "eveillee": 5], awake: false, moving: false, quota_hits: 0) }
        var body: [String: Any] = [:]
        if let pollDriving { body["poll_driving"] = pollDriving }
        if let appLinks { body["app_links"] = appLinks }
        let r = try body.isEmpty ? request("/api/v1/settings") : request("/api/v1/settings", method: "POST", body: body)
        return try JSONDecoder().decode(ServerSettings.self, from: try await send(r))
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
