import Foundation
import WatchConnectivity

/// Le lien avec la montre. La montre n'est pas sur Tailscale : l'iPhone lui donne le dernier résumé et fait pour
/// elle ce qu'elle demande (clim, limite, relevé), puis lui répond avec le résumé à jour.
final class PhoneLink: NSObject, WCSessionDelegate {
    static let shared = PhoneLink()

    func start() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    /// Donne le résumé à la montre ; le système le lui remet dès qu'elle est joignable (seul le dernier compte).
    func send(_ g: Glance) {
        let s = WCSession.default
        guard WCSession.isSupported(), s.activationState == .activated, s.isPaired, s.isWatchAppInstalled,
              let d = try? JSONEncoder().encode(g) else { return }
        let mail = pack(d)
        try? s.updateApplicationContext(mail)
        // la complication de la montre a un petit budget de réveils par jour : réservé à la charge, où le % bouge
        if s.isComplicationEnabled, g.car.charging == true, s.remainingComplicationUserInfoTransfers > 0 {
            s.transferCurrentComplicationUserInfo(mail)
        }
    }

    /// Un résumé, l'heure de l'envoi et celle du dernier changement de serveur : voir `WatchMail`.
    private func pack(_ glance: Data) -> [String: Any] {
        var m: [String: Any] = [WatchKeys.glance: glance, WatchKeys.sent: Date()]
        if let f = forgotten { m[WatchKeys.forgotten] = f }
        return m
    }

    /// Gardée même si la montre n'est pas là : elle l'apprendra avec le prochain résumé.
    private var forgotten: Date? {
        get { UserDefaults.standard.object(forKey: "oubliMontre") as? Date }
        set { UserDefaults.standard.set(newValue, forKey: "oubliMontre") }
    }

    /// Un autre serveur, ou plus aucun : la montre ne garde pas la voiture d'avant, et ce qui l'attendait encore ne part plus.
    func forget() {
        forgotten = .now
        tellForgotten()
    }

    private func tellForgotten() {
        let s = WCSession.default
        guard WCSession.isSupported(), s.activationState == .activated, s.isPaired, s.isWatchAppInstalled else { return }
        for t in s.outstandingUserInfoTransfers { t.cancel() }
        try? s.updateApplicationContext([WatchKeys.forget: true, WatchKeys.forgotten: forgotten ?? .now])
    }

    // ---- WCSessionDelegate
    func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        guard state == .activated else { return }
        if let g = Server.cached { send(g) } else { tellForgotten() }
    }

    func sessionDidBecomeInactive(_ session: WCSession) {}

    func sessionDidDeactivate(_ session: WCSession) { session.activate() }  // changement de montre

    func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                 replyHandler: @escaping ([String: Any]) -> Void) {
        let action = message[WatchKeys.action] as? String
        let pct = message[WatchKeys.pct] as? Int
        Task {
            let api = API.mine
            var reply: [String: Any] = [WatchKeys.ok: true]
            do {
                switch action {
                case WatchKeys.climate: reply[WatchKeys.detail] = "Clim " + (try await api.startClimate())
                case WatchKeys.climateStop: reply[WatchKeys.detail] = "Clim " + (try await api.stopClimate())
                case WatchKeys.lights: reply[WatchKeys.detail] = (try await api.findCar(horn: false)).capitalizedFirstLetter
                case WatchKeys.horn: reply[WatchKeys.detail] = (try await api.findCar(horn: true)).capitalizedFirstLetter
                case WatchKeys.limit: reply[WatchKeys.detail] = "Limite : " + (try await api.setLimit(pct ?? 80))
                default: break
                }
                // la commande est passée : une relève manquée derrière n'en fait pas un échec, sinon on la relance (24/12/2026)
                do {
                    let d = try JSONEncoder().encode(try await api.glance())
                    // un autre serveur ou une autre clé entre-temps : sa voiture n'est plus celle-là
                    if api.isCurrent { reply.merge(pack(d)) { a, _ in a } }
                } catch {
                    if reply[WatchKeys.detail] == nil { throw error }
                }
            } catch {
                reply[WatchKeys.ok] = false
                reply[WatchKeys.detail] = error.localizedDescription
            }
            replyHandler(reply)
        }
    }
}
