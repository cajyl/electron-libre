#if os(iOS)
import AppIntents
import Foundation

/// Les actions d'Électron libre pour Siri, l'appli Raccourcis, le bouton Action et le Centre de contrôle (10/12/2026).
/// Compilées dans l'appli et dans l'extension des widgets (les commandes du Centre de contrôle y tournent).
/// Les commandes demandent un iPhone déverrouillé ; lire la batterie, non.

struct BatteryIntent: AppIntent {
    static let title: LocalizedStringResource = "Batterie de la voiture"
    static let description = IntentDescription("Le % de la batterie et l'autonomie.")

    func perform() async throws -> some IntentResult & ReturnsValue<Int> & ProvidesDialog {
        let g = try await API().glance()
        let soc = Int((g.car.soc ?? 0).rounded())
        var first = "\(soc) %"
        if let r = g.car.range_km { first += ", \(Fmt.num(r)) km d'autonomie" }
        // seulement le % et l'autonomie : Siri répond iPhone verrouillé, et la ligne du trajet ou le mot du jour
        // peuvent nommer un lieu (revue de sécurité du 16/12/2026)
        return .result(value: soc, dialog: IntentDialog(stringLiteral: "\(first)."))
    }
}

struct StartClimateIntent: AppIntent {
    static let title: LocalizedStringResource = "Lancer la clim"
    static let description = IntentDescription("Chauffe ou rafraîchit la voiture (température du serveur si rien n'est dit).")
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @Parameter(title: "Température", inclusiveRange: (16, 27))
    var temperature: Int?

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = try await API().startClimate(temperature: temperature.map(Double.init))
        let t = temperature.map { " à \($0) °C" } ?? ""
        return .result(dialog: IntentDialog(stringLiteral: "Clim \(r)\(t)."))
    }
}

struct StopClimateIntent: AppIntent {
    static let title: LocalizedStringResource = "Arrêter la clim"
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = try await API().stopClimate()
        return .result(dialog: IntentDialog(stringLiteral: "Clim : \(r)."))
    }
}

struct FlashLightsIntent: AppIntent {
    static let title: LocalizedStringResource = "Faire clignoter les feux"
    static let description = IntentDescription("Pour retrouver la voiture sur un parking, sans klaxonner.")
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = try await API().findCar(horn: false)
        return .result(dialog: IntentDialog(stringLiteral: r.prefix(1).uppercased() + r.dropFirst() + "."))
    }
}

/// « Je prends la voiture » : le serveur relève toutes les 5 min pendant 30 min, sans attendre que Renault montre le
/// départ. À brancher sur une automatisation de Raccourcis (« quand CarPlay se connecte »).
struct CarAwakeIntent: AppIntent {
    static let title: LocalizedStringResource = "Je prends la voiture"
    static let description = IntentDescription("Le serveur suit la voiture de près pendant 30 minutes : le trajet en direct démarre plus tôt.")
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = try await API().carAwake()
        return .result(dialog: IntentDialog(stringLiteral: "Noté : \(r)."))
    }
}

/// Ouvre l'appli (commande « Batterie » du Centre de contrôle).
struct OpenCarIntent: AppIntent {
    static let title: LocalizedStringResource = "Ouvrir Électron libre"
    static let openAppWhenRun = true

    func perform() async throws -> some IntentResult { .result() }
}
#endif
