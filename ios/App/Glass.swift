import SwiftUI

// Les matières d'iOS 26 (Liquid Glass), pour l'appli iPhone seulement (la montre reste sur watchOS 11).
// Le verre est pour ce qui se touche (boutons, commandes) ; le contenu se pose sur les cartes des listes groupées
// (Look.card), comme dans les applis d'Apple. Refonte du 10/12/2026.

/// Le bouton principal (« Y aller », « Lancer maintenant ») : le verre teinté du bleu d'iOS, sur toute la largeur.
struct GlowButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 50)
            .contentShape(Capsule())
            .glassEffect(.regular.tint(Look.accent).interactive(), in: .capsule)
            .opacity(configuration.isPressed ? 0.85 : 1)
    }
}

extension View {
    /// Un bouton secondaire : le verre clair d'iOS 26, sur toute la largeur.
    func glassCapsule() -> some View {
        font(.body.weight(.semibold)).foregroundStyle(.primary)
            .frame(maxWidth: .infinity, minHeight: 50)
            .contentShape(Capsule())
            .glassEffect(.regular.interactive(), in: .capsule)
    }

    /// Une carte de contenu : le fond des cellules des listes groupées d'iOS, sans filet.
    func panel() -> some View {
        background(Look.card, in: RoundedRectangle(cornerRadius: Look.radius, style: .continuous))
    }
}

/// Un bouton rond en verre (flèches du bilan, plus, moins) : celui des barres d'outils d'iOS 26.
struct RoundIcon: View {
    let name: String
    let label: String
    let action: () -> Void
    init(_ name: String, label: String, action: @escaping () -> Void) { self.name = name; self.label = label; self.action = action }
    var body: some View {
        Button(action: action) {
            Image(systemName: name).font(.body.weight(.medium)).frame(width: 44, height: 44)
        }
        .buttonStyle(.glass)
        .buttonBorderShape(.circle)
        .accessibilityLabel(label)
    }
}
