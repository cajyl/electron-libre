import ActivityKit
import BackgroundTasks
import Foundation
import UserNotifications
import UIKit
import Observation
import WidgetKit

/// L'état de l'appli : le dernier résumé du serveur, les erreurs, l'activité en direct de la charge.
@MainActor
@Observable
final class Store {
    /// Un seul état pour l'appli, le réveil discret du serveur et les raccourcis.
    static let shared = Store()

    var glance: Glance? = Server.cached
    var error: String?
    var loading = false
    var toast: String?
    var showSettings = false
    /// Change quand on change de serveur ou de clé : les onglets rechargent leurs données.
    var epoch = 0 { didSet { linksAsked = false; trips = nil; months = [:]; stations = nil; notifs = nil; climate = nil; lastPrefetch = .distantPast } }

    // ---- les données des autres onglets, chargées dès l'ouverture (prefetch) : chaque onglet s'affiche aussitôt
    // avec ce qu'il a, puis se met à jour en silence
    var trips: Trips?
    var months: [String: Month] = [:]
    var stations: [Station]?
    var notifs: [Notif]?
    var climate: ClimatePlan?
    /// Un onglet demandé par une ligne du tableau de bord ; une borne à ouvrir sur l'accueil.
    var goTo: AppTab?
    /// Ce que le bouton d'une notification a demandé d'ouvrir en feuille, et le mois du bilan.
    var link: AppLink?
    var showMonth: String?
    private var lastPrefetch = Date.distantPast

    static var thisMonth: String {
        let c = Calendar.current.dateComponents([.year, .month], from: Date())
        return String(format: "%04d-%02d", c.year ?? 2026, c.month ?? 1)
    }

    func loadTrips() async throws { trips = try await API().trips() }
    /// Un trajet ajouté, changé ou retiré : la liste, puis l'accueil et la clim prévue, qui en dépendent.
    func tripsChanged() async {
        try? await loadTrips()
        await refresh()
        try? await loadClimate()
    }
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
            g.addTask { await self.claimLinks() }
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

    /// La relève en cours : à l'ouverture, le lancement et le retour au premier plan la demandent en même temps ;
    /// la seconde attend la première au lieu de partir à côté, et une réponse en retard n'efface plus une réponse
    /// plus récente (10/12/2026 : bandeau d'erreur resté affiché sous des données à jour).
    @ObservationIgnored private var refreshing: Task<Void, Never>?

    func refresh() async {
        guard configured else { return }
        if let running = refreshing { return await running.value }
        let t = Task { await fetchGlance() }
        refreshing = t
        await t.value
        refreshing = nil
    }

    private func fetchGlance() async {
        loading = true
        defer { loading = false }
        do {
            let g = try await API().glance()
            glance = g
            error = nil
            syncLiveActivity(g)
            updateBadge(g)
            WidgetCenter.shared.reloadAllTimelines()
            PhoneLink.shared.send(g)  // la montre reçoit la voiture par l'iPhone
        } catch {
            self.error = error.localizedDescription
        }
    }

    // ---- la pastille de l'icône : le % de la batterie, sans le signe (iOS n'y met que des nombres). Demande
    // d'Augustin du 10/12/2026. Elle suit la voiture quand l'iPhone relève : à l'ouverture, et en arrière-plan quand
    // iOS le permet ; la tenir à jour en continu demandera les notifications d'Apple poussées par le serveur.
    static let badgeKey = "badge"
    static var badgeOn: Bool { UserDefaults.standard.bool(forKey: badgeKey) }

    func updateBadge(_ g: Glance?) {
        guard Self.badgeOn, let soc = g?.car.soc else { return }
        UNUserNotificationCenter.current().setBadgeCount(max(0, Int(soc.rounded())))
    }
    // (appli fermée, c'est le serveur qui pose la pastille par les notifications d'Apple, s'il a sa clé)

    /// Le réglage de Plus : on demande à iOS le droit de poser une pastille (rien d'autre), puis on la pose.
    func badgeChanged(_ on: Bool) async {
        let center = UNUserNotificationCenter.current()
        guard on else { try? await center.setBadgeCount(0); await Push.shared.sync(); return }
        let ok = (try? await center.requestAuthorization(options: [.badge])) ?? false
        guard ok else {
            UserDefaults.standard.set(false, forKey: Self.badgeKey)
            toast = "Pastille refusée par iOS : Réglages, Notifications, Électron libre, Pastilles."
            return
        }
        updateBadge(glance)
        Self.scheduleBackgroundRefresh()
        await Push.shared.sync()  // le serveur la tiendra à jour appli fermée
    }

    // ---- le relevé en arrière-plan : iOS le lance quand il veut (souvent toutes les heures ou moins pour une appli
    // ouverte chaque jour), jamais avant 20 min
    nonisolated static let backgroundTaskID = (Bundle.main.bundleIdentifier ?? "com.cajyl.electronlibre") + ".releve"

    nonisolated static func scheduleBackgroundRefresh() {
        let r = BGAppRefreshTaskRequest(identifier: backgroundTaskID)
        r.earliestBeginDate = Date(timeIntervalSinceNow: 20 * 60)
        try? BGTaskScheduler.shared.submit(r)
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
    /// Face ID n'a pas encore déverrouillé l'appli : rien ne se relie ni ne s'ouvre en attendant.
    var locked = UserDefaults.standard.bool(forKey: "faceid") {
        didSet { if oldValue, !locked, let url = waitingLink { waitingLink = nil; open(url) } }
    }
    /// Le lien touché pendant que l'appli est verrouillée : il s'ouvre après Face ID, pas derrière le verrou.
    @ObservationIgnored private var waitingLink: URL?

    /// Un lien qui arrive de l'extérieur : le bouton d'une notification, ou un QR code d'appairage.
    func open(_ url: URL) {
        guard url.host?.lowercased() == "open" else { return askPair(url) }
        if locked { waitingLink = url; return }
        guard configured, let l = AppLink.parse(url) else { return }
        if Server.isDemo, case .reminder = l { return }
        // une feuille déjà ouverte se ferme d'abord : iOS n'en présente pas deux depuis la même vue
        // (la fenêtre de l'appli, pas celle du verrou qui s'efface encore)
        let root = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows)
            .first { $0.windowLevel == .normal && !$0.isHidden }?.rootViewController
        let show = { [self] in
            switch l {
            case .tab(let t): goTo = t
            case .month(let m): showMonth = m; goTo = .bilan
            case .parking, .reminder: link = l
            }
        }
        if root?.presentedViewController != nil {
            link = nil
            root?.dismiss(animated: false) { DispatchQueue.main.async(execute: show) }
        } else { show() }
    }

    /// Les boutons des notifications ouvrent l'appli dès qu'elle sait le faire ; le réglage de Plus reste au choix.
    @ObservationIgnored private var linksAsked = false
    func claimLinks() async {
        guard configured, !Server.isDemo, !linksAsked else { return }
        guard let st = try? await API().settings() else { return }
        linksAsked = true
        if st.app_links == nil { _ = try? await API().settings(appLinks: true) }
    }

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

    // ---- activités en direct (charge, trajet) : l'appli les ouvre et les tient à jour quand elle relève ; appli
    // fermée, c'est le serveur qui le fait (notifications d'Apple). Chacune se coupe dans Plus.
    private func syncLiveActivity(_ g: Glance) {
        syncCharge(g)
        syncTrip(g)
    }

    private func syncCharge(_ g: Glance) {
        let running = Activity<ChargeAttributes>.activities
        guard Push.liveCharge, let c = g.charge, g.car.charging == true || g.car.plugged == true else {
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
            // avec un jeton : le serveur pourra la tenir à jour appli fermée (sans notifications d'Apple, sans jeton)
            Self.request(ChargeAttributes(station: c.station ?? "Borne", dc: c.dc ?? false), content, kind: "charge")
        }
    }

    private func syncTrip(_ g: Glance) {
        let running = Activity<TripAttributes>.activities
        guard Push.liveTrip, let d = g.drive, g.car.plugged != true else {
            for a in running { Task { await a.end(nil, dismissalPolicy: .default) } }
            return
        }
        let state = TripAttributes.ContentState(d, soc: g.car.soc ?? 0, range: g.car.range_km)
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(20 * 60))
        if let a = running.first {
            Task { await a.update(content) }
        } else if ActivityAuthorizationInfo().areActivitiesEnabled {
            Self.request(TripAttributes(name: g.name, startSOC: d.start_soc ?? state.soc), content, kind: "trip")
        }
    }

    /// Une activité abonnée au canal du serveur (il la tient à jour appli fermée), sinon avec un jeton, sinon sans.
    private static func request<A: ActivityAttributes>(_ attributes: A, _ content: ActivityContent<A.ContentState>,
                                                       kind: String) {
        if !Server.isDemo, let ch = Push.channel(kind),
           (try? Activity.request(attributes: attributes, content: content, pushType: .channel(ch))) != nil { return }
        if !Server.isDemo, (try? Activity.request(attributes: attributes, content: content, pushType: .token)) != nil { return }
        _ = try? Activity.request(attributes: attributes, content: content, pushType: nil)
    }
}
