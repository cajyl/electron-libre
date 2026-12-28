import SwiftUI

/// La batterie en dix cellules de 10 % : ce qu'elle a est allumé, ce qui reste à remplir est éteint, et au-delà de l'objectif
/// les cellules s'effacent. Demande d'Augustin du 23/12/2026 pour la Dynamic Island : « des cellules de batterie
/// matérialisées, et quand c'est plein, on voit que toutes nos cellules bleues sont pleines ».
struct BatteryCells: View {
    var soc: Double
    var target: Int? = nil
    var height: CGFloat
    var gap: CGFloat = 2
    /// Bleues : la voiture prend le courant, ou l'a pris. Blanches : branchée, sans rien recevoir.
    var lit = true
    /// La cellule en train de se remplir est cernée de clair.
    var filling = false

    var body: some View {
        GeometryReader { geo in
            let w = (geo.size.width - gap * 9) / 10, p = max(0, min(100, soc)) / 10
            // le bord de la lumière, espaces entre les cellules compris
            let x = p.rounded(.down) * (w + gap) + (p - p.rounded(.down)) * w
            ZStack(alignment: .leading) {
                HStack(spacing: gap) {
                    ForEach(0..<10, id: \.self) { i in
                        cell.fill(.white.opacity(i * 10 < (target ?? 100) ? 0.24 : 0.10))
                    }
                }
                Rectangle().fill(lit ? AnyShapeStyle(Look.energy(soc)) : AnyShapeStyle(Color.white.opacity(0.75)))
                    .frame(width: max(0, x))
                    .overlay(alignment: .top) {
                        LinearGradient(colors: [.white.opacity(0.45), .white.opacity(0)], startPoint: .top, endPoint: .bottom)
                            .frame(height: height * 0.45)
                    }
                    .frame(width: geo.size.width, alignment: .leading)
                    .mask { HStack(spacing: gap) { ForEach(0..<10, id: \.self) { _ in cell } } }
                if filling, soc < 100 {
                    cell.strokeBorder(Look.chargeIce, lineWidth: max(0.8, height * 0.07))
                        .frame(width: w).offset(x: p.rounded(.down) * (w + gap))
                }
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityLabel("Batterie")
        .accessibilityValue("\(Int(soc.rounded())) %")
    }

    private var cell: RoundedRectangle { RoundedRectangle(cornerRadius: min(4, height * 0.24), style: .continuous) }
}
