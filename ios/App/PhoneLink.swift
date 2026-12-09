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
        try? s.updateApplicationContext([WatchKeys.glance: d])
        // la complication de la montre a un petit budget de réveils par jour : réservé à la charge, où le % bouge
        if s.isComplicationEnabled, g.car.charging == true, s.remainingComplicationUserInfoTransfers > 0 {
            s.transferCurrentComplicationUserInfo([WatchKeys.glance: d])
        }
    }

    // ---- WCSessionDelegate
    func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        if state == .activated, let g = Server.cached { send(g) }
    }

    func sessionDidBecomeInactive(_ session: WCSession) {}

    func sessionDidDeactivate(_ session: WCSession) { session.activate() }  // changement de montre

    func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                 replyHandler: @escaping ([String: Any]) -> Void) {
        let action = message[WatchKeys.action] as? String
        let pct = message[WatchKeys.pct] as? Int
        Task {
            let api = API()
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
                let g = try await api.glance()
                reply[WatchKeys.glance] = try JSONEncoder().encode(g)
            } catch {
                reply[WatchKeys.ok] = false
                reply[WatchKeys.detail] = error.localizedDescription
            }
            replyHandler(reply)
        }
    }
}
