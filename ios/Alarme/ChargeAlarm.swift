import AlarmKit
import SwiftUI

/// « Va charger la voiture » (23/12/2026, pour qu'un iPhone en silencieux, en réunion, ne fasse pas
/// oublier la recharge du soir) : à l'heure du rappel du soir, le serveur regarde la batterie, les trajets à venir et si la voiture est
/// branchée. S'il faut y aller, son message porte `ring` et l'extension fait sonner l'iPhone, appli fermée comprise.
///
/// Un seul bouton, « Arrêter » : iOS ne sait pas exécuter dans l'appli une action déclarée par l'extension (essayé dans le
/// simulateur). Reporter ou refuser se fait sur la notification, qui arrive en même temps.
enum ChargeAlarm {
    struct Info: AlarmMetadata {}

    private static let mark = "E1EC7208"
    static func isMine(_ id: UUID) -> Bool { id.uuidString.hasPrefix(mark) }

    /// « Essayer l'alarme » : elle sonne même voiture branchée, sinon l'essai promis ne sonnait pas (24/12/2026).
    private static let trialMark = mark + "-7E57"
    private static func isTrial(_ id: UUID) -> Bool { id.uuidString.hasPrefix(trialMark) }

    /// Sonne tout de suite. `quiet` : posée dans un mois, pour savoir si iOS l'accepte sans rien faire sonner ; `sweep` la retire.
    static func ring(_ title: String, quiet: Bool = false, trial: Bool = false) async throws {
        let start = trial ? trialMark : mark
        let id = UUID(uuidString: start + UUID().uuidString.dropFirst(start.count)) ?? UUID()
        let text = LocalizedStringResource(stringLiteral: title)
        let alert: AlarmPresentation.Alert
        if #available(iOS 26.1, *) { alert = .init(title: text) } else {
            alert = .init(title: text, stopButton: AlarmButton(text: "Arrêter", textColor: .white, systemImageName: "stop.fill"))
        }
        let attributes = AlarmAttributes<Info>(presentation: AlarmPresentation(alert: alert), tintColor: Color(.displayP3, red: 0.13, green: 0.47, blue: 1.0))
        _ = try await AlarmManager.shared.schedule(id: id, configuration: .alarm(schedule: .fixed(.now.addingTimeInterval(quiet ? 30 * 86400 : 2)), attributes: attributes))
    }

    /// Retire les alarmes de contrôle ; rend le nombre de celles qu'iOS a déjà acceptées sur cet iPhone (gardé : la preuve sert
    /// après coup).
    static func sweep() -> Int {
        let key = "chargeAlarmProof"
        var n = UserDefaults.standard.integer(forKey: key)
        defer { UserDefaults.standard.set(n, forKey: key) }
        for a in (try? AlarmManager.shared.alarms) ?? [] where isMine(a.id) {
            guard case .fixed(let d)? = a.schedule, d.timeIntervalSinceNow > 3600 else { continue }
            if (try? AlarmManager.shared.cancel(id: a.id)) != nil { n += 1 }
        }
        return n
    }

    /// La voiture est branchée : plus rien à dire.
    static func stop() {
        for a in (try? AlarmManager.shared.alarms) ?? [] where isMine(a.id) && !isTrial(a.id) {
            if a.state == .alerting { try? AlarmManager.shared.stop(id: a.id) }
            try? AlarmManager.shared.cancel(id: a.id)
        }
    }
}
