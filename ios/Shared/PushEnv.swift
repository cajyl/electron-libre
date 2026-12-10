#if os(iOS)
import Foundation

/// Ce que le serveur doit savoir pour joindre cet iPhone par les notifications d'Apple (10/12/2026).
enum PushEnv {
    /// « sandbox » pour une appli installée par Xcode (profil de développement), « production » pour TestFlight et
    /// l'App Store. Lu dans le profil embarqué : un jeton de l'un ne marche pas avec l'autre.
    static let current: String = {
        #if targetEnvironment(simulator)
        return "sandbox"
        #else
        guard let url = Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url),
              let text = String(data: data, encoding: .isoLatin1),
              let r = text.range(of: "<key>aps-environment</key>") else { return "production" }
        return text[r.upperBound...].prefix(120).contains("development") ? "sandbox" : "production"
        #endif
    }()

    /// L'identifiant de l'appli iPhone (sujet des envois), aussi depuis l'extension des widgets.
    static var appBundle: String {
        let b = Bundle.main.bundleIdentifier ?? "com.cajyl.electronlibre"
        return b.hasSuffix(".widgets") ? String(b.dropLast(".widgets".count)) : b
    }

    /// Le jeton des widgets, reçu par l'extension (iOS 26) et gardé pour l'appli.
    static let widgetsTokenKey = "widgetsPushToken"
}

extension Data {
    var hex: String { map { String(format: "%02x", $0) }.joined() }
}
#endif
