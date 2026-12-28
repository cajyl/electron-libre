import AlarmKit
import AppIntents
import SwiftUI
import UserNotifications

/// L'alarme de débranchement (23/12/2026) : une vraie alarme d'iOS (AlarmKit), qui sonne même en silencieux ou en
/// concentration, avec le seul accord de l'utilisateur. Le serveur dit quand sonner (`charge.alarms`) ; l'iPhone se règle
/// dessus à chaque relève. Voiture débranchée, la liste est vide : l'alarme est annulée, et l'appli le dit. Sans réseau,
/// elle sonne quand même : mieux vaut une alarme de trop qu'une voiture oubliée.
@MainActor
enum UnplugAlarm {
    static let key = "unplugAlarm"
    static var on: Bool { UserDefaults.standard.bool(forKey: key) }
    static var allowed: Bool { AlarmManager.shared.authorizationState == .authorized }
    static let refused = "Alarmes refusées par iOS : Réglages de l'iPhone, Électron libre, Alarmes."

    struct Info: AlarmMetadata { var sid: Int }

    /// Le réglage a changé. Faux : iOS a refusé, le réglage reste éteint.
    static func turn(_ want: Bool) async -> Bool {
        var ok = true
        if want, AlarmManager.shared.authorizationState != .authorized {
            ok = (try? await AlarmManager.shared.requestAuthorization()) == .authorized
        }
        UserDefaults.standard.set(want && ok, forKey: key)
        if let g = Store.shared.myGlance { await sync(g) }
        return ok
    }

    /// Les heures à venir où l'iPhone doit sonner : celles du serveur, et un report qu'il n'a pas encore reçu.
    static func times(_ g: Glance?) -> [Date] {
        guard let g, g.car.plugged != false else { return [] }
        let own = later.flatMap { $0.sid == g.charge?.id ? $0.at : nil }
        return ((g.charge?.alarms ?? []).compactMap { Fmt.date($0.at) } + [own].compactMap { $0 }).filter { $0 > .now }.sorted()
    }

    // ---- « Dans 10 min » touché sans réseau (parking souterrain) : le serveur ne connaît pas ce report. L'iPhone le garde, sans quoi
    // la relève suivante annulait l'alarme sans rien dire (24/12/2026).
    struct Later: Codable { var sid: Int; var at: Date; var sent = false }
    private static let laterKey = "unplugLater"
    static var later: Later? {
        get { UserDefaults.standard.data(forKey: laterKey).flatMap { try? JSONDecoder().decode(Later.self, from: $0) } }
        set { UserDefaults.standard.set(newValue.flatMap { try? JSONEncoder().encode($0) }, forKey: laterKey) }
    }

    /// Le serveur répond de nouveau : il reçoit le report. Gardé jusqu'à ce que sa liste le porte, oublié si la charge a changé.
    private static func settle(_ g: Glance) async {
        guard let l = later else { return }
        let known = (g.charge?.alarms ?? []).compactMap { Fmt.date($0.at) }.contains { abs($0.timeIntervalSince(l.at)) < 180 }
        if known || l.at <= .now || g.charge?.id != l.sid || g.car.plugged == false { later = nil; return }
        if !l.sent, (try? await API.mine.remindUnplug(l.sid, API.mine.until(l.at))) != nil { later?.sent = true }
    }

    static var count: Int { (try? AlarmManager.shared.alarms.filter { !ChargeAlarm.isMine($0.id) }.count) ?? 0 }

    /// Compte les « tout effacer » : une mise à jour restée en attente (réseau, iOS) ne repose pas derrière l'alarme d'un serveur quitté.
    private static var cleared = 0

    static func sync(_ g: Glance) async {
        guard let have = try? AlarmManager.shared.alarms else { return }
        let at = cleared
        await settle(g)
        guard at == cleared else { return }
        // la voiture du mode démo n'existe pas : elle ne fait rien sonner (sauf pour un essai)
        let real = !Server.isDemo || Server.shared.string(forKey: "demoAlarme") != nil
        let sid = g.charge?.id ?? 0
        let want = on && allowed && real ? Dictionary(times(g).map { (id(sid, $0), $0) }, uniquingKeysWith: { a, _ in a }) : [:]
        var changed = false
        if g.car.plugged == true { ChargeAlarm.stop() }
        for a in have where want[a.id] == nil && !ChargeAlarm.isMine(a.id) {
            // déjà en train de sonner alors que la voiture reste branchée : c'est à toi de l'arrêter
            if a.state == .alerting, g.charge != nil { continue }
            if a.state == .alerting { try? AlarmManager.shared.stop(id: a.id) }
            try? AlarmManager.shared.cancel(id: a.id)
            changed = true
            // une charge absente ne prouve rien (une autre voiture suivie, un autre serveur) : seule la voiture dit « débranchée »
            if g.car.plugged == false, on, case .fixed(let d)? = a.schedule, d > .now { await tellCancelled(d) }
        }
        var set = want, failed: Date?
        for (id, time) in want where at == cleared && !have.contains(where: { $0.id == id }) {
            if await self.set(id, at: time, sid: sid, limit: g.charge?.unplug_by) { changed = true }
            // refusée parce qu'une autre mise à jour vient de la poser : elle est là, elle sonnera
            else if (try? AlarmManager.shared.alarms)?.contains(where: { $0.id == id }) != true { set[id] = nil; failed = time }
            if at != cleared { try? AlarmManager.shared.cancel(id: id) }
        }
        guard at == cleared else { return }
        if Store.shared.alarmFailed != failed { Store.shared.alarmFailed = failed }
        AlarmNote.save(Array(set.values))
        if changed { Task { await Push.shared.sync() } }  // le serveur sait ainsi s'il reste une alarme à faire annuler
    }

    static func clear() {
        cleared += 1
        later = nil
        AlarmNote.save([])
        for a in (try? AlarmManager.shared.alarms) ?? [] { try? AlarmManager.shared.cancel(id: a.id) }
    }

    /// Faux : iOS a refusé de la poser.
    @discardableResult
    static func set(_ id: UUID, at: Date, sid: Int, limit: String?) async -> Bool {
        let title: LocalizedStringResource = limit.map { "Débrancher avant \(Fmt.hm($0))" } ?? "Débrancher la voiture"
        let later = AlarmButton(text: "Dans 10 min", textColor: .white, systemImageName: "clock.arrow.circlepath")
        let alert: AlarmPresentation.Alert
        if #available(iOS 26.1, *) {
            alert = .init(title: title, secondaryButton: later, secondaryButtonBehavior: .custom)
        } else {
            alert = .init(title: title, stopButton: AlarmButton(text: "Arrêter", textColor: .white, systemImageName: "stop.fill"),
                          secondaryButton: later, secondaryButtonBehavior: .custom)
        }
        let attributes = AlarmAttributes(presentation: AlarmPresentation(alert: alert), metadata: Info(sid: sid), tintColor: Look.charge)
        return (try? await AlarmManager.shared.schedule(id: id, configuration: .alarm(
            schedule: .fixed(at), attributes: attributes, secondaryIntent: SnoozeUnplugIntent(sid: sid, alarm: id.uuidString)))) != nil
    }

    /// Le même moment de la même charge donne toujours le même identifiant : deux relèves ne posent jamais deux alarmes.
    static func id(_ sid: Int, _ at: Date) -> UUID {
        let hex = String(format: "%08X%012X", UInt32(truncatingIfNeeded: sid), UInt64(max(0, at.timeIntervalSince1970)))
        return UUID(uuidString: "E1EC7207-\(hex.prefix(4))-4\(hex.dropFirst(5).prefix(3))-8000-\(hex.suffix(12))") ?? UUID()
    }

    private static func tellCancelled(_ at: Date) async {
        let text = "L'alarme de \(Fmt.clock(at)) est annulée."
        if UIApplication.shared.applicationState == .active { Store.shared.toast = "Voiture débranchée. " + text; return }
        let m = UNMutableNotificationContent()
        m.title = "Voiture débranchée"
        m.body = text
        m.interruptionLevel = .passive   // une confirmation, sans bruit
        m.threadIdentifier = "fin_charge"
        try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "alarme-annulee", content: m, trigger: nil))
    }
}

/// « Dans 10 min », sur l'alarme elle-même : le rappel est repoussé sur le serveur, qui redonne l'heure à l'iPhone. Si la
/// voiture est débranchée entre-temps, plus rien ne sonne.
struct SnoozeUnplugIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Me rappeler de débrancher dans 10 min"
    static let isDiscoverable = false

    @Parameter(title: "Charge") var sid: Int
    @Parameter(title: "Alarme") var alarm: String

    init() {}
    init(sid: Int, alarm: String) { self.sid = sid; self.alarm = alarm }

    @MainActor
    func perform() async throws -> some IntentResult {
        if let id = UUID(uuidString: alarm) { try? AlarmManager.shared.stop(id: id) }
        // posée sur l'iPhone dans tous les cas : sans réseau il s'en charge seul, et un report accepté par le serveur ne sonnait pas si
        // la relève d'après échouait (24/12/2026)
        let taken = try? await API.mine.remindUnplug(sid, "minutes=10")
        let at = Fmt.date(taken?.at) ?? Date().addingTimeInterval(600)
        UnplugAlarm.later = .init(sid: sid, at: at, sent: taken != nil)
        await UnplugAlarm.set(UnplugAlarm.id(sid, at), at: at, sid: sid, limit: nil)
        if taken != nil { await Store.shared.refresh() }
        return .result()
    }
}

/// L'interrupteur, le même sur l'écran de charge et dans Plus : ce qu'il fait, et ce qui l'annule.
struct UnplugAlarmToggle: View {
    @AppStorage(UnplugAlarm.key) private var on = false
    @Environment(Store.self) private var store
    @State private var refused = false
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: Binding(get: { on }, set: { v in Task { await set(v) } })) {
                Label { TwoLines("Alarme pour débrancher", detail) } icon: { Image(systemName: "alarm") }
            }
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
            .disabled(busy)
            if refused { Notice(text: UnplugAlarm.refused) } else if on, let at = store.alarmFailed {
                Notice(text: "iOS n'a pas accepté l'alarme de \(Fmt.clock(at)). Mets un réveil dans l'appli Horloge.")
            }
        }
        .task { if on, !UnplugAlarm.allowed { refused = true } }
    }

    private var detail: String {
        guard on, let at = UnplugAlarm.times(store.myGlance).first(where: { $0 != store.alarmFailed }) else {
            return "Sonne comme un réveil, même en silencieux. Voiture débranchée avant : elle ne sonne pas."
        }
        return "Sonnera \(Fmt.when(Clock.iso(at))), même en silencieux. Voiture débranchée avant : elle ne sonnera pas."
    }

    private func set(_ v: Bool) async {
        busy = true
        defer { busy = false }
        refused = !(await UnplugAlarm.turn(v))
    }
}

/// « Alarme pour aller charger » : le serveur juge à l'heure choisie, avec les trajets à venir et l'état de la voiture, et
/// fait sonner l'iPhone par son message. Il faut donc l'accord d'iOS pour les alarmes et pour les notifications.
struct ChargeAlarmToggle: View {
    static let key = "chargeAlarm"
    static var on: Bool { UserDefaults.standard.bool(forKey: key) }
    @AppStorage(ChargeAlarmToggle.key) private var on = false
    @Environment(Store.self) private var store
    @Binding var settings: ServerSettings?
    @State private var turning: Task<Void, Never>?
    /// L'heure que le serveur connaît, à remettre s'il refuse la nouvelle.
    @State private var before: String?
    @State private var refused: String?
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: Binding(get: { on }, set: { v in Task { await set(v) } })) {
                Label { TwoLines("Alarme pour aller charger", detail) } icon: { Image(systemName: "bolt.badge.clock") }
            }
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
            .disabled(busy)
            if let refused { Notice(text: refused) }
        }
        .task { if on { await check() } }
        if on {
            DatePicker("Heure", selection: Binding(get: { time }, set: { t in move(t) }), in: range, displayedComponents: .hourAndMinute)
            Button("Essayer l'alarme") { Task { await test() } }
        }
    }

    private var hour: String { settings?.evening_time ?? "20:00" }
    private var detail: String {
        "Chaque soir à \(Fmt.clock(time)), sonne comme un réveil, même en silencieux, si la batterie ne suffit pas pour la suite. "
            + "Voiture branchée ou batterie suffisante : elle ne sonne pas."
    }

    private static func date(_ h: Int, _ m: Int) -> Date { Calendar.current.date(bySettingHour: h, minute: m, second: 0, of: .now) ?? .now }
    private var time: Date {
        let p = hour.split(separator: ":").compactMap { Int($0) }
        return Self.date(p.first ?? 20, p.count > 1 ? p[1] : 0)
    }
    private var range: ClosedRange<Date> { Self.date(16, 0)...Self.date(23, 0) }

    private func set(_ want: Bool) async {
        busy = true
        defer { busy = false }
        refused = nil
        on = want
        if want {
            if !UnplugAlarm.allowed { _ = try? await AlarmManager.shared.requestAuthorization() }
            if !Server.isDemo, UnplugAlarm.allowed, !(await Push.alertsAllowed()) {
                UserDefaults.standard.set(true, forKey: Push.alertsKey)
                await Push.shared.askAlerts()
            }
            await check()
            if refused != nil { on = false }
        }
        await Push.shared.sync()
    }

    /// Un accord retiré dans les Réglages de l'iPhone, et l'alarme se tairait sans rien dire.
    private func check() async {
        if !UnplugAlarm.allowed { refused = UnplugAlarm.refused; return }
        if !Server.isDemo, !(await Push.alertsAllowed()) {
            refused = "Cette alarme part d'un message du serveur : autorise les notifications d'Électron libre dans les Réglages de l'iPhone."
        }
    }

    /// Par le vrai chemin (serveur, Apple, iPhone) : si l'essai sonne, le soir sonnera.
    private func test() async {
        do {
            if Server.isDemo { try await ChargeAlarm.ring("Voiture à brancher (essai)", trial: true) } else { try await API.mine.testAlarm() }
            store.toast = "Elle sonne dans quelques secondes."
        } catch { store.toast = error.shown }
    }

    /// La roue s'arrête souvent en chemin : seule l'heure où elle reste part au serveur.
    private func move(_ t: Date) {
        let c = Calendar.current.dateComponents([.hour, .minute], from: t)
        if turning == nil { before = settings?.evening_time }
        settings?.evening_time = String(format: "%02d:%02d", c.hour ?? 20, c.minute ?? 0)
        turning?.cancel()
        turning = Task {
            try? await Task.sleep(for: .seconds(0.8))
            guard !Task.isCancelled else { return }
            turning = nil
            do { settings = try await API().settings(evening: settings?.evening_time) } catch {
                settings?.evening_time = before
                store.toast = error.shown
            }
        }
    }
}
