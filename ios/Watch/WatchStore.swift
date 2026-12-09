import Foundation
import Observation
import WatchConnectivity
import WidgetKit

/// L'état de la montre : le dernier résumé reçu de l'iPhone, et les commandes qu'elle lui confie.
@MainActor
@Observable
final class WatchStore {
    var glance: Glance? = Server.cached
    var busy = false
    var toast: String?
    var demo = false

    @ObservationIgnored private lazy var link = WatchLink(store: self)

    func start() { link.start() }

    func receive(_ info: [String: Any]) {
        guard !demo, let d = info[WatchKeys.glance] as? Data, let g = try? JSONDecoder().decode(Glance.self, from: d) else { return }
        glance = g
        Server.cache(g)
        WidgetCenter.shared.reloadAllTimelines()
    }

    func showDemo() {
        demo = true
        glance = .demo
    }

    func refresh() { ask([WatchKeys.action: WatchKeys.refresh], quiet: true) }
    func startClimate() { ask([WatchKeys.action: WatchKeys.climate]) }
    func stopClimate() { ask([WatchKeys.action: WatchKeys.climateStop]) }
    func findCar(horn: Bool) { ask([WatchKeys.action: horn ? WatchKeys.horn : WatchKeys.lights]) }
    func setLimit(_ pct: Int) { ask([WatchKeys.action: WatchKeys.limit, WatchKeys.pct: pct]) }

    private func ask(_ message: [String: Any], quiet: Bool = false) {
        if demo {
            if !quiet { toast = "Démo : rien n'est envoyé" }
            return
        }
        guard WCSession.default.activationState == .activated, WCSession.default.isReachable else {
            if !quiet { toast = "iPhone hors de portée" }
            return
        }
        busy = true
        WCSession.default.sendMessage(message, replyHandler: { reply in
            Task { @MainActor in
                self.busy = false
                self.receive(reply)
                if !quiet || reply[WatchKeys.ok] as? Bool == false { self.toast = reply[WatchKeys.detail] as? String }
            }
        }, errorHandler: { error in
            Task { @MainActor in
                self.busy = false
                if !quiet { self.toast = error.localizedDescription }
            }
        })
    }
}

/// Le délégué de la session : il ne fait que transmettre à l'état de la montre.
final class WatchLink: NSObject, WCSessionDelegate {
    private weak var store: WatchStore?

    init(store: WatchStore) { self.store = store }

    func start() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    private func forward(_ info: [String: Any]) {
        Task { @MainActor [weak store] in store?.receive(info) }
    }

    func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        forward(session.receivedApplicationContext)
    }

    func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) { forward(context) }

    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) { forward(userInfo) }
}
