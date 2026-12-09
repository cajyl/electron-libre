import ActivityKit
import Foundation
import UIKit
import Observation
import WidgetKit

/// L'état de l'appli : le dernier résumé du serveur, les erreurs, l'activité en direct de la charge.
@MainActor
@Observable
final class Store {
    var glance: Glance? = Server.cached
    var error: String?
    var loading = false
    var toast: String?
    var showSettings = false
    /// Change quand on change de serveur ou de clé : les onglets rechargent leurs données.
    var epoch = 0 { didSet { trips = nil; months = [:]; stations = nil; notifs = nil; climate = nil; lastPrefetch = .distantPast } }

    // ---- les données des autres onglets, chargées dès l'ouverture (prefetch) : chaque onglet s'affiche aussitôt
    // avec ce qu'il a, puis se met à jour en silence
    var trips: Trips?
    var months: [String: Month] = [:]
    var stations: [Station]?
    var notifs: [Notif]?
    var climate: ClimatePlan?
    /// Un onglet demandé par une ligne du tableau de bord ; une borne à ouvrir sur l'accueil.
    var goTo: AppTab?
    private var lastPrefetch = Date.distantPast

    static var thisMonth: String {
        let c = Calendar.current.dateComponents([.year, .month], from: Date())
        return String(format: "%04d-%02d", c.year ?? 2026, c.month ?? 1)
    }

    func loadTrips() async throws { trips = try await API().trips() }
    func loadMonth(_ m: String) async throws { months[m] = try await API().month(m) }
    func loadStations() async throws { stations = try await API().near() }
    func loadNotifs() async throws { notifs = try await API().notifications() }
    func loadClimate() async throws { climate = try await API().climate() }

    /// Dès l'ouverture, en arrière-plan : trajets (le plus long à calculer), bilan du mois, bornes, notifications.
    /// Les erreurs restent silencieuses ici ; chaque onglet les montre s'il les rencontre lui-même.
    func prefetch() async {
        guard configured, Date().timeIntervalSince(lastPrefetch) > 20 else { return }  // lancement : une seule fois
        lastPrefetch = Date()
        await withTaskGroup(of: Void.self) { g in
            g.addTask { try? await self.loadTrips() }
            g.addTask { try? await self.loadMonth(Store.thisMonth) }
            g.addTask { try? await self.loadStations() }
            g.addTask { try? await self.loadNotifs() }
            g.addTask { try? await self.loadClimate() }
        }
    }

    /// Une session de charge est ouverte (voiture branchée) : le bandeau au-dessus des onglets s'affiche.
    var inCharge: Bool {
        guard let g = glance, g.charge != nil else { return false }
        return g.car.charging == true || g.car.plugged == true
    }

    /// Une adresse et de quoi s'y présenter. Le trousseau survit à la désinstallation de l'appli, pas l'adresse :
    /// après une réinstallation, une vieille clé sans adresse ne compte pas (on repasse par l'accueil).
    var configured: Bool {
        if Server.isDemo { return true }
        let url = Server.url
        guard !url.isEmpty else { return false }
        return !(Server.key ?? "").isEmpty || url.contains("localhost") || url.contains("127.0.0.1")
    }

    func refresh() async {
        guard configured else { return }
        loading = true
        defer { loading = false }
        do {
            let g = try await API().glance()
            glance = g
            error = nil
            syncLiveActivity(g)
            WidgetCenter.shared.reloadAllTimelines()
            PhoneLink.shared.send(g)  // la montre reçoit la voiture par l'iPhone
        } catch {
            self.error = error.localizedDescription
        }
    }

    func setLimit(_ pct: Int) async {
        do { toast = "Limite : " + (try await API().setLimit(pct)) } catch { toast = error.localizedDescription }
        await refresh()
    }

    /// Lancer ou arrêter la clim ; l'état « en marche » s'affiche tout de suite, le prochain relevé le confirmera.
    func startClimate(_ temperature: Double) async {
        do {
            toast = "Clim " + (try await API().startClimate(temperature: temperature)) + " à \(Fmt.num(temperature)) °C"
                + (Server.isDemo ? " (démo, rien envoyé)" : "")
            glance?.car.hvac_state = "starting"
            glance?.car.hvac_label = "lancée à \(Fmt.hm(Self.iso())), pas encore confirmée par la voiture"
        } catch { toast = error.localizedDescription }
    }

    /// Un QR code lu (appareil photo ou appli) : on demande d'abord confirmation en nommant le serveur, pour qu'un
    /// code piégé ne fasse pas basculer l'appli vers le serveur de quelqu'un d'autre (revue de sécurité du 8/12/2026).
    var pendingPair: Pairing.Link?
    /// Face ID n'a pas encore déverrouillé l'appli : rien ne se relie en attendant.
    var locked = false

    func askPair(_ url: URL) {
        guard let link = Pairing.parse(url) else {
            toast = "Ce QR code ne vient pas d'un serveur Électron libre (ou son adresse n'est pas chiffrée)."
            return
        }
        pendingPair = link
    }

    func pair(_ link: Pairing.Link) async {
        pendingPair = nil
        do {
            try await Pairing.claim(link, name: UIDevice.current.name)
            showSettings = false
            epoch += 1
            toast = "iPhone relié à ton serveur"
            await refresh()
            await prefetch()
        } catch { toast = error.localizedDescription }
    }

    func findCar(horn: Bool) async {
        do {
            let d = try await API().findCar(horn: horn)
            toast = d.capitalizedFirstLetter + " à la voiture" + (Server.isDemo ? " (démo, rien envoyé)" : "")
        } catch { toast = error.localizedDescription }
    }

    private static func iso() -> String { ISO8601DateFormatter().string(from: Date()) }

    func stopClimate() async {
        do {
            toast = "Clim : " + (try await API().stopClimate()) + (Server.isDemo ? " (démo, rien envoyé)" : "")
            glance?.car.hvac_state = "stopping"
            glance?.car.hvac_label = "arrêt demandé à \(Fmt.hm(Self.iso())), pas encore confirmé par la voiture"
        } catch { toast = error.localizedDescription }
    }

    // ---- activité en direct : démarrée et tenue à jour tant que l'appli est ouverte ; la mise à jour poussée par
    // le serveur (notifications Apple) viendra ensuite
    private func syncLiveActivity(_ g: Glance) {
        let running = Activity<ChargeAttributes>.activities
        guard let c = g.charge, g.car.charging == true || g.car.plugged == true else {
            for a in running { Task { await a.end(nil, dismissalPolicy: .default) } }
            return
        }
        let state = ChargeAttributes.ContentState(soc: g.car.soc ?? 0, target: c.target_pct,
                                                  etaTarget: Fmt.date(c.eta_target), unplugBy: Fmt.date(c.unplug_by),
                                                  powerKW: g.car.power_kw)
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(30 * 60))
        if let a = running.first {
            Task { await a.update(content) }
        } else if ActivityAuthorizationInfo().areActivitiesEnabled {
            _ = try? Activity.request(attributes: ChargeAttributes(station: c.station ?? "Borne", dc: c.dc ?? false),
                                      content: content)
        }
    }
}
