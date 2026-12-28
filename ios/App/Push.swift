import ActivityKit
import Observation
import UIKit
import UserNotifications
import WidgetKit

/// Le relais des notifications d'Apple côté iPhone (10/12/2026). Il donne au serveur, à chaque lancement :
/// - le jeton de l'appareil (pastille de l'icône, réveil discret pour relever et passer la voiture à la montre) ;
/// - les jetons de démarrage des activités en direct (le serveur ouvre la charge ou le trajet tout seul) ;
/// - le jeton de chaque activité en cours (pour la tenir à jour), et sa fin ;
/// - ce que tu veux recevoir (Plus, Cet iPhone) : rien n'est imposé ;
/// - si iOS laisse l'appli afficher des messages : alors ils arrivent ici, et l'appli ntfy se tait (22/12/2026).
/// Le serveur n'envoie que s'il a sa clé APNs ; sans elle, tout s'enregistre et attend.
@MainActor
@Observable
final class Push {
    static let shared = Push()

    var deviceToken: String?
    var startTokens: [String: String] = [:]
    var status: PushStatus?
    @ObservationIgnored private var observed = Set<String>()
    @ObservationIgnored private var started = false

    static let channelsKey = "pushChannels"
    /// Le canal de diffusion d'un type d'activité, s'il est connu (sinon l'activité prend un jeton).
    static func channel(_ kind: String) -> String? {
        (UserDefaults.standard.dictionary(forKey: channelsKey) as? [String: String])?[kind]
    }

    /// La dernière activité ouverte par l'appli elle-même : une autre vient du serveur (diagnostic).
    static func ownKey(_ kind: String) -> String { "ouverteParAppli.\(kind)" }

    static let liveChargeKey = "liveCharge"
    static let liveTripKey = "liveTrip"
    static let alertsKey = "alerts"
    /// À plusieurs voitures : recevoir aussi les messages de celles que cet iPhone ne suit pas.
    static let othersKey = "otherCars"
    static var others: Bool { UserDefaults.standard.object(forKey: othersKey) as? Bool ?? true }
    /// Les messages de l'appli (rappels, alertes) : allumés d'avance, iOS demande ton accord la première fois.
    static var alertsOn: Bool { UserDefaults.standard.object(forKey: alertsKey) as? Bool ?? true }
    static var liveCharge: Bool { UserDefaults.standard.object(forKey: liveChargeKey) as? Bool ?? true }
    static var liveTrip: Bool { UserDefaults.standard.object(forKey: liveTripKey) as? Bool ?? true }

    /// Au lancement : écoute les jetons d'ActivityKit et les activités qui naissent (de l'appli ou du serveur).
    func start() {
        guard !started else { return }
        started = true
        noteShown()
        Task {
            for await t in Activity<ChargeAttributes>.pushToStartTokenUpdates {
                startTokens["charge"] = t.hex
                await sync()
            }
        }
        Task {
            for await t in Activity<TripAttributes>.pushToStartTokenUpdates {
                startTokens["trip"] = t.hex
                await sync()
            }
        }
        Task { for await a in Activity<ChargeAttributes>.activityUpdates { observe(a, kind: "charge") } }
        Task { for await a in Activity<TripAttributes>.activityUpdates { observe(a, kind: "trip") } }
        Activity<ChargeAttributes>.activities.forEach { observe($0, kind: "charge") }
        Activity<TripAttributes>.activities.forEach { observe($0, kind: "trip") }
    }

    private func observe<A: ActivityAttributes>(_ a: Activity<A>, kind: String) {
        guard observed.insert(a.id).inserted else { return }
        // une activité ouverte par le serveur réveille l'appli quelques secondes : on demande à iOS jusqu'à 25 s
        // d'éveil, le temps que son jeton de mise à jour arrive et parte (sans quoi l'appli se rendort avant)
        let waiter = Wake(name: "jeton d'activité", seconds: 25)
        Task {
            if let t = a.pushToken {
                await Self.post(kind: kind, id: a.id, token: t.hex)
                waiter.end()
            }
            for await t in a.pushTokenUpdates {
                await Self.post(kind: kind, id: a.id, token: t.hex)
                waiter.end()
            }
        }
        Task {
            for await s in a.activityStateUpdates where s == .ended || s == .dismissed {
                await Self.post(kind: kind, id: a.id, token: nil)
                break
            }
        }
    }

    /// Une activité ouverte par le serveur réveille l'appli quelques secondes, en arrière-plan : on demande à iOS le
    /// temps de finir l'envoi du jeton (10/12/2026 : l'appli se rendormait avant, le serveur ne pouvait plus ni
    /// mettre à jour ni fermer l'activité).
    private static func post(kind: String, id: String, token: String?) async {
        let app = UIApplication.shared
        let bg = app.beginBackgroundTask(withName: "jeton d'activité")
        defer { if bg != .invalid { app.endBackgroundTask(bg) } }
        try? await API.mine.pushActivity(kind: kind, id: id, token: token)
    }

    private static func live<A: ActivityAttributes>(_ a: Activity<A>) -> Bool { a.activityState == .active || a.activityState == .stale }

    /// Ferme une activité et retire sa carte tout de suite. Avec le réglage d'origine d'Apple, elle restait jusqu'à 4 h sur
    /// l'écran verrouillé, figée sur son dernier chiffre.
    static func close<A: ActivityAttributes & Sendable>(_ a: Activity<A>) { Task { await a.end(nil, dismissalPolicy: .immediate) } }

    /// Les activités vraiment en cours ; les cartes mortes encore à l'écran sont retirées au passage.
    static func sweep<A: ActivityAttributes & Sendable>(_ type: Activity<A>.Type) -> [Activity<A>] {
        for a in type.activities where a.activityState == .ended { close(a) }
        return type.activities.filter(live)
    }

    /// Le % que montrait l'activité de charge au réveil, avant que l'appli ne la mette à jour elle-même, et l'âge de ce
    /// chiffre : la seule façon de savoir si les mises à jour du serveur arrivent jusqu'à l'écran.
    @ObservationIgnored private var shown: [String: Int] = [:]
    func noteShown() {
        guard let a = Activity<ChargeAttributes>.activities.last(where: Self.live) else { shown = [:]; return }
        shown = ["charge_vue": Int(a.content.state.soc.rounded())]
        if let stale = a.content.staleDate { shown["charge_age_min"] = max(0, Int(30 - stale.timeIntervalSinceNow / 60)) }
    }

    private func tidyActivities() async {
        let now = Date()
        // jamais deux charges à la fois : l'appli et le serveur ont pu rouvrir la même en même temps
        for a in Activity<ChargeAttributes>.activities.filter(Self.live).dropLast() { await a.end(nil, dismissalPolicy: .immediate) }
        // une heure de grâce, comme la charge : passé son échéance, le trajet affiche l'heure de ses chiffres au lieu de mentir
        for a in Self.sweep(Activity<TripAttributes>.self) {
            if let stale = a.content.staleDate, stale < now.addingTimeInterval(-3600) { await a.end(nil, dismissalPolicy: .immediate) }
            else { observe(a, kind: "trip") }
        }
        for a in Self.sweep(Activity<ChargeAttributes>.self) {
            if let stale = a.content.staleDate, stale < now.addingTimeInterval(-3600) { await a.end(nil, dismissalPolicy: .immediate) }
            else { observe(a, kind: "charge") }
        }
    }

    /// À chaque réveil : les jetons des activités en cours repartent (au cas où un envoi précédent n'aurait pas abouti).
    private func resendActivityTokens() async {
        for a in Activity<ChargeAttributes>.activities {
            if let t = a.pushToken { await Self.post(kind: "charge", id: a.id, token: t.hex) }
        }
        for a in Activity<TripAttributes>.activities {
            if let t = a.pushToken { await Self.post(kind: "trip", id: a.id, token: t.hex) }
        }
    }

    /// Envoie au serveur les jetons et les envies de cet iPhone (sans rien demander à l'utilisateur).
    func sync() async {
        guard Store.shared.configured, !Server.isDemo else { return }
        let alerts = await Self.alertsAllowed()
        sentAlerts = alerts
        var body: [String: Any] = [
            "bundle": PushEnv.appBundle, "env": PushEnv.current,
            "prefs": ["badge": Store.badgeOn, "live_charge": Self.liveCharge, "live_trip": Self.liveTrip, "alerts": alerts,
                      "evening_alarm": ChargeAlarmToggle.on && UnplugAlarm.allowed, "other_cars": Self.others],
        ]
        if let deviceToken { body["device_token"] = deviceToken }
        // iOS n'annonce ces jetons qu'une fois, parfois jamais après une mise à jour : on relit donc à chaque réveil celui
        // qu'il garde. Sans cela, un jeton oublié par le serveur ne revenait plus (trajet : du 16 au 22/12/2026)
        if let t = Activity<ChargeAttributes>.pushToStartToken { startTokens["charge"] = t.hex }
        if let t = Activity<TripAttributes>.pushToStartToken { startTokens["trip"] = t.hex }
        if !startTokens.isEmpty { body["start_tokens"] = startTokens }
        if let w = await WidgetCenter.shared.currentPushInfo?.token.hex ?? Server.shared.string(forKey: PushEnv.widgetsTokenKey) {
            body["widgets_token"] = w
        }
        // à chaque réveil : suivre toutes les activités ouvertes (une activité ouverte par le serveur pendant que
        // l'appli dormait n'arrive pas toujours par `activityUpdates`), et fermer celles qui sont périmées
        await tidyActivities()
        // pour le diagnostic du serveur (`doctor --trajet`) : activités permises par iOS, ouvertes, et avec jeton
        let trips = Activity<TripAttributes>.activities, charges = Activity<ChargeAttributes>.activities
        body["activities_enabled"] = ActivityAuthorizationInfo().areActivitiesEnabled
        // change à chaque installation : iOS vient alors de fermer nos activités, le serveur les rouvre
        body["install"] = Bundle.main.bundleURL.deletingLastPathComponent().lastPathComponent
        body["activities"] = ["trip": trips.filter(Self.live).count, "charge": charges.filter(Self.live).count,
                              "trip_jeton": trips.filter { $0.pushToken != nil }.count,
                              "charge_jeton": charges.filter { $0.pushToken != nil }.count,
                              // ce qu'iOS permet en ce moment : sans jeton de départ, seule l'appli ouverte lance une activité ;
                              // sans widget posé, pas de jeton de widget ; en économie d'énergie, tout arrive plus tard
                              "depart_charge": Activity<ChargeAttributes>.pushToStartToken == nil ? 0 : 1,
                              "depart_trajet": Activity<TripAttributes>.pushToStartToken == nil ? 0 : 1,
                              "charge_serveur": charges.filter(Self.live).filter { $0.id != UserDefaults.standard.string(forKey: Self.ownKey("charge")) }.count,
                              "alarme_soir": ChargeAlarm.sweep(),
                              "alarme": UnplugAlarm.on ? 1 : 0, "alarmes": UnplugAlarm.on ? UnplugAlarm.count : 0,
                              "widgets": (try? await WidgetCenter.shared.currentConfigurations())?.count ?? -1,
                              "economie": ProcessInfo.processInfo.isLowPowerModeEnabled ? 1 : 0].merging(shown) { a, _ in a }
        let bg = UIApplication.shared.beginBackgroundTask(withName: "jetons d'Apple")
        defer { if bg != .invalid { UIApplication.shared.endBackgroundTask(bg) } }
        if let s = try? await API.mine.registerPush(body) {
            status = s
            if let c = s.channels { UserDefaults.standard.set(c, forKey: Self.channelsKey) }
        }
        await resendActivityTokens()
    }

    // ---- les messages (22/12/2026) : le serveur les envoie par Apple à l'appli, avec les mêmes boutons que ntfy

    /// Ce que le serveur sait de l'accord d'iOS : on ne le lui redit que s'il a changé (Réglages de l'iPhone).
    @ObservationIgnored private var sentAlerts: Bool?

    /// Allumés dans Plus, et iOS les affiche vraiment (bannière, écran verrouillé ou centre de notifications).
    static func alertsAllowed() async -> Bool {
        guard alertsOn else { return false }
        let s = await UNUserNotificationCenter.current().notificationSettings()
        guard s.authorizationStatus == .authorized || s.authorizationStatus == .provisional else { return false }
        return s.alertSetting == .enabled || s.lockScreenSetting == .enabled || s.notificationCenterSetting == .enabled
    }

    /// Demande l'accord d'iOS (il ne le demande qu'une fois). Faux : refusé, à changer dans Réglages.
    @discardableResult
    func askAlerts() async -> Bool {
        _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
        let ok = await Self.alertsAllowed()
        await sync()
        return ok
    }

    /// À l'ouverture : la question d'iOS, une seule fois et seulement si le serveur peut envoyer ; ensuite, un
    /// changement fait dans Réglages repart vers le serveur (sans quoi plus rien n'arriverait nulle part).
    func checkAlerts() async {
        guard Store.shared.configured, !Server.isDemo, status?.ready == true else { return }
        let s = await UNUserNotificationCenter.current().notificationSettings()
        if Self.alertsOn, s.authorizationStatus == .notDetermined || (s.alertSetting != .enabled && !UserDefaults.standard.bool(forKey: "alertsAsked")) {
            UserDefaults.standard.set(true, forKey: "alertsAsked")
            await askAlerts()
        } else if await Self.alertsAllowed() != sentAlerts { await sync() }
    }

    /// Les boutons que le serveur sait nommer (`push.CATEGORIES`) : même nom, même ordre. Un essai compare les deux.
    static func registerCategories() {
        func a(_ i: Int, _ title: String, opens: Bool = false, secure: Bool = false) -> UNNotificationAction {
            UNNotificationAction(identifier: "a\(i)", title: title, options: opens ? .foreground : secure ? .authenticationRequired : [])
        }
        let sets: [(String, [UNNotificationAction])] = [
            ("soir", [a(0, "Dans 1 h"), a(1, "Autre heure…", opens: true), a(2, "Pas ce soir")]),
            ("branchement", [a(0, "Oui, rappelle-moi"), a(1, "Autre heure…", opens: true), a(2, "Non merci")]),
            ("debrancher", [a(0, "Dans 15 min"), a(1, "Autre heure…", opens: true), a(2, "C'est fait")]),
            ("semaine", [a(0, "Répondre", opens: true), a(1, "Rien de prévu"), a(2, "Dans 3 h")]),
            ("stationnement", [a(0, "C'est payé…", opens: true), a(1, "Dans 1 semaine"), a(2, "Autre choix…", opens: true)]),
            // la clim part vraiment : iPhone déverrouillé, comme la commande de Siri
            ("clim", [a(0, "Pas cette fois"), a(1, "Lancer maintenant", secure: true)]),
            ("clim_marche", [a(0, "Arrêter", secure: true)]),
            ("bilan", [a(0, "Voir le bilan", opens: true)]),
            ("essai", [a(0, "Tester le bouton"), a(1, "Ouvrir la carte", opens: true)]),
        ]
        UNUserNotificationCenter.current().setNotificationCategories(Set(sets.map {
            UNNotificationCategory(identifier: $0.0, actions: $0.1, intentIdentifiers: [], options: [])
        }))
    }

    /// Un message touché, ou un de ses boutons : une action du serveur part avec la clé de cet iPhone ; un écran
    /// s'ouvre dans l'appli. Ce qui n'est pas passé se dit, par un message.
    /// `car` : la voiture dont parle le message, qui n'est pas forcément celle de l'écran.
    func answer(_ path: String, car: Int?) async {
        guard path.hasPrefix("/"), !path.hasPrefix("//") else { return }
        let id = AppLink.car(path) ?? car ?? Server.mine
        guard path.hasPrefix("/api/") else {
            var c = URLComponents()
            c.scheme = "electronlibre"; c.host = "open"
            c.queryItems = [URLQueryItem(name: "path", value: path), URLQueryItem(name: "voiture", value: "\(id)")]
            if let u = c.url { Store.shared.open(u) }
            return
        }
        let wake = Wake(name: "réponse à un message", seconds: 25)
        defer { wake.end() }
        do {
            try await API(car: id).press(path)
            await Store.shared.refresh()
        } catch {
            let m = UNMutableNotificationContent()
            m.title = "Ta réponse n'est pas passée"
            m.body = error.localizedDescription
            m.sound = .default
            try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "reponse", content: m, trigger: nil))
        }
    }

    /// Cet iPhone suit une autre voiture : ce qu'il montrait de la première s'en va, le serveur ouvrira la suite.
    func followed() async {
        await leave()
        await sync()
    }

    /// Plus rien de la voiture ou du serveur d'avant : ses activités se ferment, ses canaux s'oublient.
    func leave() async {
        UserDefaults.standard.removeObject(forKey: Self.channelsKey)
        status = nil
        sentAlerts = nil
        for a in Activity<ChargeAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) }
        for a in Activity<TripAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) }
    }

    /// Un réglage de Plus a changé : le serveur le sait tout de suite ; une activité coupée se ferme.
    func prefsChanged() async {
        if !Self.liveCharge { for a in Activity<ChargeAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) } }
        if !Self.liveTrip { for a in Activity<TripAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) } }
        await sync()
    }
}

/// Un temps d'éveil demandé à iOS, rendu dès que le travail est fait ou au bout de `seconds`.
@MainActor
final class Wake {
    private var id: UIBackgroundTaskIdentifier = .invalid

    init(name: String, seconds: Double) {
        id = UIApplication.shared.beginBackgroundTask(withName: name) { [weak self] in self?.end() }
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            self?.end()
        }
    }

    func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}

/// Les rappels d'UIKit que SwiftUI ne donne pas : le jeton de l'appareil et le réveil discret.
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self  // avant la fin du lancement, sinon le toucher se perd
        Push.registerCategories()
        application.registerForRemoteNotifications()  // le jeton ne demande aucune autorisation ; la pastille, si
        Task { @MainActor in Push.shared.start() }
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        let hex = deviceToken.hex
        Task { @MainActor in
            Push.shared.deviceToken = hex
            await Push.shared.sync()
        }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        print("APNs : pas de jeton (\(error.localizedDescription))")
    }

    /// Le réveil discret du serveur (dès que l'état change, sinon au plus tous les quarts d'heure quand le % a bougé) : on relève, ce qui met à
    /// jour la pastille, les widgets, l'activité en cours et la montre.
    /// iOS donne 30 s et retient les applis qui les dépassent ou qui annoncent des nouvelles sans en avoir : on répond à 25 s au plus
    /// tard, et ce qui s'est vraiment passé.
    func application(_ application: UIApplication, didReceiveRemoteNotification userInfo: [AnyHashable: Any],
                     fetchCompletionHandler done: @escaping (UIBackgroundFetchResult) -> Void) {
        let answer = Once(done)
        Task { try? await Task.sleep(for: .seconds(25)); answer(.failed) }
        Task {
            Push.shared.noteShown()
            let before = Server.cached
            await Store.shared.refresh()
            let after = Server.cached
            await Push.shared.sync()  // dit au serveur ce que l'écran montrait : il rouvre ce qui s'est perdu
            answer(after?.updated_at == before?.updated_at ? .failed : after?.car == before?.car && after?.charge == before?.charge ? .noData : .newData)
        }
    }

    /// Une seule réponse à iOS, quel que soit le premier arrivé.
    private final class Once {
        private var done: ((UIBackgroundFetchResult) -> Void)?
        init(_ done: @escaping (UIBackgroundFetchResult) -> Void) { self.done = done }
        func callAsFunction(_ r: UIBackgroundFetchResult) { done?(r); done = nil }
    }
}

/// Les messages : montrés même appli ouverte, et leurs boutons.
extension AppDelegate: UNUserNotificationCenterDelegate {
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list, .sound])
        Task { @MainActor in await Store.shared.refresh() }  // l'écran suit ce que le message vient de dire
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let el = response.notification.request.content.userInfo["el"] as? [String: Any]
        let paths = el?["actions"] as? [Any] ?? []
        var path: String?
        switch response.actionIdentifier {
        case UNNotificationDefaultActionIdentifier: path = el?["open"] as? String ?? "/"
        case let id where id.hasPrefix("a"):
            if let i = Int(id.dropFirst()), paths.indices.contains(i) { path = paths[i] as? String }
        default: break  // effacé
        }
        Task { @MainActor in
            if let path { await Push.shared.answer(path, car: el?["car"] as? Int) }
            done()
        }
    }
}
