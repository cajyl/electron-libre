import ActivityKit
import Observation
import UIKit
import UserNotifications

/// Le relais des notifications d'Apple côté iPhone (10/12/2026). Il donne au serveur, à chaque lancement :
/// - le jeton de l'appareil (pastille de l'icône, réveil discret pour relever et passer la voiture à la montre) ;
/// - les jetons de démarrage des activités en direct (le serveur ouvre la charge ou le trajet tout seul) ;
/// - le jeton de chaque activité en cours (pour la tenir à jour), et sa fin ;
/// - ce que tu veux recevoir (Plus, Cet iPhone) : rien n'est imposé.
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

    static let liveChargeKey = "liveCharge"
    static let liveTripKey = "liveTrip"
    static var liveCharge: Bool { UserDefaults.standard.object(forKey: liveChargeKey) as? Bool ?? true }
    static var liveTrip: Bool { UserDefaults.standard.object(forKey: liveTripKey) as? Bool ?? true }

    /// Au lancement : écoute les jetons d'ActivityKit et les activités qui naissent (de l'appli ou du serveur).
    func start() {
        guard !started else { return }
        started = true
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
        try? await API().pushActivity(kind: kind, id: id, token: token)
    }

    private func tidyActivities() async {
        let now = Date()
        for a in Activity<TripAttributes>.activities {
            if let stale = a.content.staleDate, stale < now { await a.end(nil, dismissalPolicy: .immediate) }
            else { observe(a, kind: "trip") }
        }
        for a in Activity<ChargeAttributes>.activities {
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
        var body: [String: Any] = [
            "bundle": PushEnv.appBundle, "env": PushEnv.current,
            "prefs": ["badge": Store.badgeOn, "live_charge": Self.liveCharge, "live_trip": Self.liveTrip],
        ]
        if let deviceToken { body["device_token"] = deviceToken }
        if !startTokens.isEmpty { body["start_tokens"] = startTokens }
        if let w = Server.shared.string(forKey: PushEnv.widgetsTokenKey) { body["widgets_token"] = w }
        // à chaque réveil : suivre toutes les activités ouvertes (une activité ouverte par le serveur pendant que
        // l'appli dormait n'arrive pas toujours par `activityUpdates`), et fermer celles qui sont périmées
        await tidyActivities()
        // pour le diagnostic du serveur (`doctor --trajet`) : activités permises par iOS, ouvertes, et avec jeton
        let trips = Activity<TripAttributes>.activities, charges = Activity<ChargeAttributes>.activities
        body["activities_enabled"] = ActivityAuthorizationInfo().areActivitiesEnabled
        body["activities"] = ["trip": trips.count, "charge": charges.count,
                              "trip_jeton": trips.filter { $0.pushToken != nil }.count,
                              "charge_jeton": charges.filter { $0.pushToken != nil }.count]
        let bg = UIApplication.shared.beginBackgroundTask(withName: "jetons d'Apple")
        defer { if bg != .invalid { UIApplication.shared.endBackgroundTask(bg) } }
        if let s = try? await API().registerPush(body) {
            status = s
            if let c = s.channels { UserDefaults.standard.set(c, forKey: Self.channelsKey) }
        }
        await resendActivityTokens()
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

    /// Le réveil discret du serveur (au plus tous les quarts d'heure, quand le % a changé) : on relève, ce qui met à
    /// jour la pastille, les widgets, l'activité en cours et la montre.
    nonisolated func application(_ application: UIApplication,
                                 didReceiveRemoteNotification userInfo: [AnyHashable: Any]) async -> UIBackgroundFetchResult {
        await Store.shared.refresh()
        return .newData
    }
}
