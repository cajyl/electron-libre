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

    /// Le résumé de la voiture à l'écran.
    var glance: Glance? = Server.cached
    /// L'heure de l'écran, avancée à chaque relève : un âge vieillit même quand le serveur ne répond plus (24/12/2026).
    private(set) var now = Date()
    func tick() { now = Date() }
    var error: String?
    var loading = false
    var toast: String?
    var showSettings = false
    /// L'heure d'une alarme de débranchement qu'iOS a refusé de poser : l'interrupteur le dit au lieu de promettre qu'elle sonnera.
    var alarmFailed: Date?
    /// Change quand on change de serveur ou de clé : les onglets rechargent leurs données.
    var epoch = 0 { didSet { linksAsked = false; trips = nil; months = [:]; stations = nil; notifs = nil; climate = nil; programs = nil; lastPrefetch = .distantPast } }

    // ---- plusieurs voitures (23/12/2026) : le garage les montre toutes, puis l'appli ne parle que d'une seule, `car`. Les
    // widgets, l'activité en direct, les alarmes, Siri et la montre suivent `mine`, « ma voiture » sur cet iPhone.
    private(set) var cars: [GarageCar] = Server.cars
    private(set) var car = Server.car
    private(set) var mine = Server.mine
    /// Le premier écran, à plusieurs voitures ; un message touché ouvre directement la sienne.
    var garage = Server.cars.count > 1
    var several: Bool { cars.count > 1 }
    /// Son nom, et la ligne qui le rappelle sous le titre des onglets quand il y en a plusieurs.
    var name: String { cars.first { $0.id == car }?.name ?? glance?.name ?? "Voiture" }
    var subtitle: String { several ? name : "" }
    /// Ce qui se redessine en entier : une autre voiture, ou des prix écrits autrement.
    var screen: String { "\(car)|\(priceEpoch)" }
    /// Ce que l'iPhone sait de « ma voiture », quelle que soit celle qu'on regarde.
    var myGlance: Glance? { car == mine ? glance : Server.cached }

    func loadCars() async throws {
        let at = epoch, got = try await API().cars()
        guard at == epoch else { return }
        cars = got
        if !Server.isDemo { Server.cars = got }
        if !several { garage = false }
        if car != 1, !got.isEmpty, !got.contains(where: { $0.id == car }) { gone(car) }
    }

    /// Passer à une voiture : tout ce qui est à l'écran change d'un coup, sans reste de la précédente.
    func show(_ id: Int) {
        garage = false
        guard id != car else { return }
        car = id
        Server.shown = id
        glance = cars.first { $0.id == id }?.glance ?? (id == mine ? Server.cached : nil)
        error = nil
        showMonth = nil
        epoch += 1
        Task { await refresh(); await prefetch() }
    }

    /// Cet iPhone suit désormais cette voiture ; l'écran, lui, ne change pas.
    func follow(_ id: Int) async {
        guard id != mine else { return }
        Server.shown = car
        mine = id
        Server.mine = id
        UnplugAlarm.clear()   // les alarmes de l'autre s'en vont, sans annoncer « Voiture débranchée » d'après celle-ci
        if let g = cars.first(where: { $0.id == id })?.glance { Server.cache(g); await carry(g) }
        await Push.shared.followed()
        await CarPicture.deposit(id)
    }

    /// Retirée du serveur : on revient à la première, sans rien montrer d'elle sous un autre nom.
    private func gone(_ id: Int) {
        if id == mine { mine = 1; Server.mine = 1; Task { await Push.shared.followed() } }
        cars.removeAll { $0.id == id }
        Server.cars = cars
        guard id == car else { return }
        toast = "Cette voiture n'est plus suivie par ton serveur."
        show(1)
    }

    /// Un autre serveur (ou la démonstration, ou plus rien) : ses voitures ne sont pas celles d'avant. Rien de l'ancienne ne reste,
    /// ni à l'écran, ni sur l'écran verrouillé, ni dans les widgets, ni sur la montre, ni dans les alarmes (24/12/2026).
    private func serverChanged(car id: Int = 1) async {
        servers += 1
        Server.mine = id; Server.shown = nil; Server.cars = []
        Server.forgetCar()
        car = id; mine = id; cars = []; garage = false
        glance = nil
        error = nil
        CarPicture.forget()
        UnplugAlarm.clear()
        CalendarBook.copied = []  // les numéros de trajet sont ceux de l'ancien serveur
        epoch += 1
        carried = nil
        WidgetCenter.shared.reloadAllTimelines()
        ControlCenter.shared.reloadAllControls()
        PhoneLink.shared.forget()
        try? await UNUserNotificationCenter.current().setBadgeCount(0)
        await Push.shared.leave()
    }

    /// Un serveur relié, ou la démonstration : ses données, puis cet iPhone s'y inscrit pour les messages, la pastille et les
    /// activités en direct. Sans cette inscription, rien n'arrivait avant la prochaine ouverture de l'appli (24/12/2026).
    /// `old` : l'ancien serveur, ou l'ancienne clé du même, cesse d'écrire à cet iPhone, s'il répond. Pendant ce temps, pas avant : muet,
    /// il laissait six secondes la photo de sa voiture sur la nouvelle, et pour de bon si l'appli se fermait là (24/12/2026).
    func joined(car id: Int = 1, leaving old: API? = nil) async {
        await serverChanged(car: id)
        async let bye: Void? = old?.quiet()
        await refresh()
        await prefetch()
        await Push.shared.sync()
        await Push.shared.checkAlerts()
        _ = await bye
    }

    /// Voir l'appli avec des données d'exemple, sans rien perdre : le serveur relié attend (`Server.enterDemo`).
    func enterDemo() async {
        Server.enterDemo()
        await joined()
    }

    /// Retour au serveur relié avant la démonstration ; sans lui, l'accueil propose d'en relier un.
    func leaveDemo() async { await joined(car: Server.leaveDemo()) }

    /// La clé s'en va, plus rien de la voiture ne reste, puis le serveur cesse d'écrire à cet iPhone (s'il répond). Dans cet ordre : une
    /// relève encore en route réinscrivait l'iPhone juste après l'adieu (24/12/2026).
    func forgetKey() async {
        let before = API.linked
        Server.setKey(nil)
        await serverChanged()
        async let screen: Void = refresh()   // l'écran dit aussitôt quoi faire, au lieu d'une roue jusqu'à la relève suivante
        await before?.quiet()
        await screen
    }

    // ---- les données des autres onglets, chargées dès l'ouverture (prefetch) : chaque onglet s'affiche aussitôt
    // avec ce qu'il a, puis se met à jour en silence
    var trips: Trips?
    var months: [String: Month] = [:]
    var stations: [Station]?
    var notifs: [Notif]?
    var climate: ClimatePlan?
    var programs: Programs?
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

    /// Une réponse arrivée après un changement de voiture ou de serveur ne s'écrit nulle part.
    private func take<T>(_ get: () async throws -> T, _ put: (T) -> Void) async throws {
        let at = epoch, v = try await get()
        if at == epoch { put(v) }
    }
    func loadTrips() async throws { try await take({ try await API().trips() }) { trips = $0 } }
    /// Un trajet ajouté, changé ou retiré : la liste, puis l'accueil et la clim prévue, qui en dépendent.
    func tripsChanged() async {
        try? await loadTrips()
        await refresh()
        try? await loadClimate()
    }
    func loadMonth(_ m: String) async throws { try await take({ try await API().month(m) }) { months[m] = $0 } }
    func loadStations() async throws { try await take({ try await API().near() }) { stations = $0 } }
    /// L'état des prises relu à la source : hors charge, le serveur ne relit la base nationale que toutes les heures (10 Mo), et
    /// « 1 libre » pouvait dater d'autant (24/12/2026). Au plus une fois par minute, le serveur y veille.
    func freshStations() async throws {
        try await API().rereadPlugs()
        try await loadStations()
        try? await loadFavorites()
    }
    /// Le bouton « Vérifier maintenant », le même partout (28/12/2026 : ne pas se déplacer pour rien). Faux : raté, et c'est dit.
    @discardableResult
    func recheckStations() async -> Bool {
        do { try await freshStations(); return true } catch {
            toast = error.shown
            return false
        }
    }
    /// L'état de mes bornes, redemandé à la base nationale ; jamais écrit sous une autre voiture choisie entre-temps.
    func loadFavorites() async throws { try await take({ try await API().favoritesLive() }) { glance?.favorites = $0 } }
    func loadNotifs() async throws { try await take({ try await API().notifications() }) { notifs = $0 } }
    func loadClimate() async throws { try await take({ try await API().climate() }) { climate = $0 } }
    func loadPrograms() async throws { try await take({ try await API().programs() }) { programs = $0 } }

    /// TTC ou hors taxe vient de changer : ce qui montre un prix se recharge (les phrases du serveur changent aussi).
    func pricesChanged() {
        priceEpoch += 1
        let seen = Array(months.keys)
        Task {
            for m in seen { try? await loadMonth(m) }
            if stations != nil { try? await loadStations() }
            try? await loadTrips()
        }
    }
    /// Les onglets qui montrent un prix se redessinent quand il change (RootView) : leurs chiffres TTC, eux, n'ont pas bougé.
    private(set) var priceEpoch = 0

    /// Dès l'ouverture, en arrière-plan : trajets (le plus long à calculer), bilan du mois, bornes, notifications.
    /// Les erreurs restent silencieuses ici ; chaque onglet les montre s'il les rencontre lui-même.
    func prefetch() async {
        guard configured, Date().timeIntervalSince(lastPrefetch) > 20 else { return }  // lancement : une seule fois
        lastPrefetch = Date()
        await withTaskGroup(of: Void.self) { g in
            g.addTask { try? await self.loadCars() }
            g.addTask { try? await self.loadTrips() }
            g.addTask { try? await self.loadMonth(Store.thisMonth) }
            // demander les bornes fait relire leur état par le serveur : l'accueil, déjà affiché, le reprend aussitôt après
            g.addTask { try? await self.loadStations(); try? await self.loadFavorites() }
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
    @ObservationIgnored private var refreshing: (epoch: Int, task: Task<Void, Never>)?

    func refresh() async {
        guard configured else { return }
        if let running = refreshing, running.epoch == epoch { return await running.task.value }
        let at = epoch, t = Task { await fetchGlance() }
        refreshing = (at, t)
        await t.value
        if refreshing?.epoch == at { refreshing = nil }
    }

    /// Compte les changements de serveur : une réponse de l'ancien, encore en route, ne revient ni sur l'écran verrouillé, ni dans les
    /// widgets, ni dans les alarmes, ni sur la montre (24/12/2026).
    @ObservationIgnored private var servers = 0

    private func fetchGlance() async {
        let id = car, at = epoch, from = servers
        loading = true
        defer { if at == epoch { loading = false }; now = Date() }
        do {
            let g = try await API(car: id).glance()
            if at == epoch {
                if Prices.keep(g.prices) { pricesChanged() }   // changé depuis le web ou un autre appareil
                let old = glance?.car
                glance = g
                error = nil
                // branchée, débranchée ou plus basse : la prochaine recharge et les trajets se recalculent aussi
                let moved = old.map { $0.plugged != g.car.plugged || (!g.charging && abs(($0.soc ?? 0) - (g.car.soc ?? 0)) >= 1) } ?? false
                if moved, trips != nil { Task { try? await loadTrips() } }
            }
            if id == mine, from == servers { await carry(g) }
        } catch let e as APIError where e.carGone {
            if from == servers { gone(id) }
        } catch is CancellationError {
        } catch {
            if at == epoch { self.error = error.shown }
        }
        // on en regarde une autre : la mienne se tient quand même à jour, hors de l'écran
        if id != mine, from == servers {
            let followed = mine
            do {
                let g = try await API.mine.glance()
                if from == servers, followed == mine { await carry(g) }   // « suivre » l'autre, touché pendant l'attente
            } catch let e as APIError where e.carGone { if from == servers, followed == mine { gone(followed) } } catch {}
        }
    }

    /// Ce que l'iPhone montre et fait hors de l'appli, pour « ma voiture » seulement.
    private func carry(_ g: Glance) async {
        let from = servers, id = mine
        syncLiveActivity(g)
        updateBadge(g)
        await UnplugAlarm.sync(g)
        guard from == servers, id == mine else { return }   // un autre serveur, ou une autre voiture suivie, pendant l'attente
        reloadWidgets(g)
        PhoneLink.shared.send(g)  // la montre reçoit la voiture par l'iPhone
    }

    /// Les widgets et les commandes du Centre de contrôle, quand quelque chose a changé ; sinon au plus toutes les 5 min, pour les
    /// heures affichées.
    @ObservationIgnored private var carried: (Glance, Date)?
    private func reloadWidgets(_ g: Glance) {
        var k = g
        k.updated_at = ""; k.car.age_min = nil; k.car.gps_age_min = nil; k.favorites?.age_min = nil; k.health = nil
        if let c = carried, c.0 == k, Date().timeIntervalSince(c.1) < 300 { return }
        carried = (k, Date())
        WidgetCenter.shared.reloadAllTimelines()
        ControlCenter.shared.reloadAllControls()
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
        _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
        guard await center.notificationSettings().badgeSetting == .enabled else {
            UserDefaults.standard.set(false, forKey: Self.badgeKey)
            toast = "Pastille refusée par iOS : Réglages, Notifications, Électron libre, Pastilles."
            return
        }
        updateBadge(myGlance)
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
        do { toast = "Limite : " + (try await API().setLimit(pct)) } catch { toast = error.shown }
        await refresh()
    }

    /// Lancer ou arrêter la clim ; l'état « en marche » s'affiche tout de suite, le prochain relevé le confirmera.
    func startClimate(_ temperature: Double) async {
        do {
            toast = "Clim " + (try await API().startClimate(temperature: temperature)) + " à \(Fmt.num(temperature)) °C"
                + (Server.isDemo ? " (démo, rien envoyé)" : "")
            glance?.car.hvac_state = "starting"
            glance?.car.hvac_label = "lancée à \(Fmt.hm(Self.iso())), pas encore confirmée par la voiture"
        } catch { toast = error.shown }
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
        let id = AppLink.car(url) ?? mine   // un widget ou l'activité en direct : la mienne
        let open = { [self] in
            show(id)
            switch l {
            case .tab(let t): goTo = t
            case .month(let m): showMonth = m; goTo = .bilan
            case .parking, .reminder: link = l
            }
        }
        if root?.presentedViewController != nil {
            link = nil
            root?.dismiss(animated: false) { DispatchQueue.main.async(execute: open) }
        } else { open() }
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
        let before = API.linked
        do {
            try await Pairing.claim(link, name: UIDevice.current.name)
            showSettings = false
            toast = "iPhone relié à ton serveur"
            await joined(leaving: before)
        } catch { toast = error.shown }
    }

    func findCar(horn: Bool) async {
        do {
            let d = try await API().findCar(horn: horn)
            toast = d.capitalizedFirstLetter + " à la voiture" + (Server.isDemo ? " (démo, rien envoyé)" : "")
        } catch { toast = error.shown }
    }

    private static func iso() -> String { ISO8601DateFormatter().string(from: Date()) }

    func stopClimate() async {
        do {
            toast = "Clim : " + (try await API().stopClimate()) + (Server.isDemo ? " (démo, rien envoyé)" : "")
            glance?.car.hvac_state = "stopping"
            glance?.car.hvac_label = "arrêt demandé à \(Fmt.hm(Self.iso())), pas encore confirmé par la voiture"
        } catch { toast = error.shown }
    }

    // ---- activités en direct (charge, trajet) : l'appli les ouvre et les tient à jour quand elle relève ; appli
    // fermée, c'est le serveur qui le fait (notifications d'Apple). Chacune se coupe dans Plus.
    private func syncLiveActivity(_ g: Glance) {
        syncCharge(g)
        syncTrip(g)
    }

    private func syncCharge(_ g: Glance) {
        // une activité terminée reste dans cette liste tant que sa carte est à l'écran : la prendre pour celle en cours, c'était ne
        // plus jamais en ouvrir de neuve après un rebranchement (vu le 22/12/2026 : carte figée à 53 %, plus d'îlot)
        let running = Push.sweep(Activity<ChargeAttributes>.self)
        guard Push.liveCharge, let c = g.charge, g.car.charging == true || g.car.plugged == true else {
            for a in running { Push.close(a) }
            return
        }
        guard let soc = g.car.soc else { return }   // sans batterie connue, rien à montrer : surtout pas « 0 % »
        let state = ChargeAttributes.ContentState(soc: soc, target: c.target_pct,
                                                  etaTarget: Fmt.date(c.eta_target), unplugBy: Fmt.date(c.unplug_by),
                                                  powerKW: c.speed_kw ?? g.car.power_kw, status: c.status, speed: c.speedText,
                                                  tone: c.speed_tone, startSOC: c.start_soc, since: Fmt.date(c.since), seen: Fmt.date(c.seen))
        let phase = g.phase()
        // au bout de ce délai sans nouvelle, l'activité cesse d'elle-même de dire « en charge » (essai en démo : 10 s)
        let life: TimeInterval = Server.isDemo && Server.shared.string(forKey: "demoCharge") == "perime" ? 10 : 30 * 60
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(life))
        if let a = running.first {
            Task { await a.update(content) }
        } else if phase != .ended, ActivityAuthorizationInfo().areActivitiesEnabled {
            // dès le branchement : elle dit « branchée », puis « en charge » quand le courant passe vraiment. Avec un jeton, le
            // serveur la tient à jour appli fermée (sans notifications d'Apple, sans jeton)
            Self.request(ChargeAttributes(station: c.stationName ?? "Borne", dc: c.dc ?? false), content, kind: "charge")
        }
    }

    private func syncTrip(_ g: Glance) {
        let running = Push.sweep(Activity<TripAttributes>.self)
        guard Push.liveTrip, let d = g.drive, g.car.plugged != true else {
            for a in running { Push.close(a) }
            return
        }
        guard let soc = d.soc ?? g.car.soc else { return }
        let state = TripAttributes.ContentState(d, soc: soc, range: g.car.range_km, measured: g.measured)
        // passé ce moment, l'activité dit d'elle-même l'heure de ses chiffres (essai en démo : au bout de 10 s)
        let life = Glance.Drive.staleAfter, due = g.measured?.addingTimeInterval(life) ?? .distantPast
        let end = Server.isDemo && Server.shared.string(forKey: "demoTrajet") == "perime" ? Date().addingTimeInterval(10)
            : due > .now ? due : Date().addingTimeInterval(life)
        let content = ActivityContent(state: state, staleDate: end)
        if let a = running.first {
            Task { await a.update(content) }
        } else if ActivityAuthorizationInfo().areActivitiesEnabled {
            Self.request(TripAttributes(name: g.name, startSOC: d.start_soc ?? state.soc), content, kind: "trip")
        }
    }

    /// Une activité abonnée au canal du serveur (il la tient à jour appli fermée), sinon avec un jeton, sinon sans.
    private static func request<A: ActivityAttributes>(_ attributes: A, _ content: ActivityContent<A.ContentState>,
                                                       kind: String) {
        if !Server.isDemo {
            for type in [Push.channel(kind).map(PushType.channel), PushType.token].compactMap({ $0 }) {
                if let a = try? Activity.request(attributes: attributes, content: content, pushType: type) {
                    UserDefaults.standard.set(a.id, forKey: Push.ownKey(kind))
                    return
                }
            }
        }
        _ = try? Activity.request(attributes: attributes, content: content, pushType: nil)
    }
}
