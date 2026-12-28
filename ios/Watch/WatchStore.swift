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
    /// Demandé avant que le lien avec l'iPhone soit ouvert : part dès qu'il l'est.
    @ObservationIgnored private var waiting: (message: [String: Any], quiet: Bool)?

    /// Le lien s'ouvre dès le lancement, écran éteint compris : iOS réveille l'appli de la montre pour lui remettre un résumé, et les
    /// complications suivent (24/12/2026 : il attendait qu'on ouvre l'appli).
    init() {
        // essais au simulateur : lancée avec « -demoCharge stopped », la montre montre cet état
        if Self.trial { showDemo() } else { link.start() }
    }
    private static var trial: Bool { UserDefaults.standard.string(forKey: "demoCharge") != nil }

    /// Une date gardée dans l'avenir ne compte pas : l'heure de l'iPhone, avancée puis remise, aurait fait refuser tous les résumés.
    private static func kept(_ key: String) -> Date {
        let d = UserDefaults.standard.object(forKey: key) as? Date ?? .distantPast
        return d.timeIntervalSinceNow > 60 ? .distantPast : d
    }

    /// Le dernier changement de serveur de l'iPhone, gardé sur la montre : rien d'antérieur n'y revient.
    private var forgotten: Date {
        get { Self.kept("oubli") }
        set { UserDefaults.standard.set(newValue, forKey: "oubli") }
    }

    /// L'envoi du résumé montré, à l'heure de l'iPhone.
    private var sent: Date {
        get { Self.kept("envoi") }
        set { UserDefaults.standard.set(newValue, forKey: "envoi") }
    }

    func activated() {
        guard let w = waiting else { return }
        waiting = nil
        ask(w.message, quiet: w.quiet)
    }

    func receive(_ info: [String: Any]) {
        guard !Self.trial else { return }
        if let at = WatchMail.newForget(info, known: forgotten) {
            forgotten = at
            Server.forgetCar()
            if !demo { glance = nil }
            WidgetCenter.shared.reloadAllTimelines()
        }
        guard let d = info[WatchKeys.glance] as? Data, let g = try? JSONDecoder().decode(Glance.self, from: d),
              WatchMail.isCurrent(info, updated: g.updated_at, forgotten: forgotten) else { return }
        // deux chemins (contexte, réponse) : un résumé en retard n'efface pas le plus récent. C'est l'heure de l'envoi qui compte : la voiture
        // qu'on vient de choisir sur l'iPhone peut avoir un résumé plus ancien que celle qu'elle remplace
        if let at = info[WatchKeys.sent] as? Date {
            if !demo, at < sent { return }
            sent = at
        } else if !demo, let old = Fmt.date(glance?.updated_at), let new = Fmt.date(g.updated_at), new < old { return }
        demo = false  // l'exemple laisse la place à la vraie voiture
        glance = g
        Server.cache(g)
        WidgetCenter.shared.reloadAllTimelines()
    }

    func showDemo() {
        demo = true
        glance = .demoCharge(UserDefaults.standard.string(forKey: "demoCharge"))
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
        guard WCSession.default.activationState == .activated else { waiting = (message, quiet); return }
        guard WCSession.default.isReachable else {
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
        Task { @MainActor [weak store] in if state == .activated { store?.activated() } }
    }

    func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) { forward(context) }

    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) { forward(userInfo) }
}
