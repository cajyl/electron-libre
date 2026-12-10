import SwiftUI

/// Les couleurs et matières du système, sans rien réinventer (refonte du 10/12/2026, demande d'Augustin : « reprendre
/// le standard des applications iPhone », Liquid Glass, des couleurs nettes, plus de halo « baveux ») :
/// - le **bleu d'iOS** pour ce qui se touche (boutons, liens, sélection) et pour l'énergie (batterie, charge) : une
///   seule couleur (le vert de la batterie détonnait à côté du bleu, retour d'Augustin du 10/12/2026) ;
/// - le **vert** des interrupteurs, comme partout dans iOS ;
/// - le **rouge** pour le danger (batterie sous 20 %, trajet impossible) ;
/// - le texte et les fonds du système (étiquettes primaire, secondaire, tertiaire ; cartes des listes groupées).
enum Look {
    /// Ce qui se touche : le bleu du système.
    static let accent = Color.blue
    /// L'énergie (batterie, charge) : le même bleu d'iOS.
    static let charge = Color.blue
    /// Les interrupteurs : le vert d'iOS.
    static let toggle = Color.green
    static let red = Color.red
    #if os(iOS)
    static let text2 = Color(.secondaryLabel)
    static let text3 = Color(.tertiaryLabel)
    static let hairline = Color(.separator)
    /// Le fond d'une carte : celui des cellules des listes groupées d'iOS.
    static let card = Color(.secondarySystemGroupedBackground)
    /// Le fond d'une piste (jauge vide, case éteinte).
    static let track = Color(.tertiarySystemFill)
    #else
    static let text2 = Color.white.opacity(0.62)
    static let text3 = Color.white.opacity(0.38)
    static let hairline = Color.white.opacity(0.14)
    static let card = Color.white.opacity(0.10)
    static let track = Color.white.opacity(0.16)
    #endif
    static let plate2 = card
    /// L'arrondi des cartes, celui des listes groupées d'iOS 26.
    static let radius: CGFloat = 26

    /// Couleur de la batterie selon le niveau : bleu, rouge sous 20 %.
    static func tint(_ soc: Double?) -> Color {
        guard let soc else { return text3 }
        return soc < 20 ? red : charge
    }

    /// Le ton d'une phrase : blanc au calme, bleu en charge, rouge en danger.
    static func tone(_ t: String) -> Color {
        switch t {
        case "bad": return red
        case "charge": return charge
        default: return .primary
        }
    }
}

extension View {
    /// Plus de halo (10/12/2026) : gardé comme point d'appel, sans effet.
    func glow(_ color: Color = Look.charge, radius: CGFloat = 6, on: Bool = true) -> some View { self }
}

/// Un trait plein (jauges, barres), sans halo.
struct Neon: View {
    var color: Color = Look.charge
    var height: CGFloat
    var body: some View { Capsule().fill(color) }
}

/// Un rond plein, sans halo.
struct NeonDisc: View {
    var color: Color = Look.charge
    var body: some View { Circle().fill(color) }
}

/// La jauge de la batterie, comme celles d'iOS : une piste grise, le niveau en bleu (rouge sous 20 %).
struct LightLine: View {
    var soc: Double?
    var height: CGFloat = 4
    var glow = true

    var body: some View {
        GeometryReader { geo in
            let p = max(0, min(1, (soc ?? 0) / 100))
            ZStack(alignment: .leading) {
                Capsule().fill(Look.track)
                Capsule().fill(Look.tint(soc)).frame(width: max(height, geo.size.width * p))
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityLabel("Batterie")
        .accessibilityValue(soc.map { "\(Int($0.rounded())) %" } ?? "inconnue")
    }
}

/// Un avis (erreur, lieu à préciser) : une icône et du texte, sans couleur.
struct Notice: View {
    let text: String
    var systemImage = "exclamationmark.circle"
    var body: some View {
        Label(text, systemImage: systemImage)
            .font(.subheadline)
            .foregroundStyle(Look.text2)
    }
}

// ---- nombres et heures à la française
enum Fmt {
    static func num(_ v: Double?, _ digits: Int = 0) -> String {
        guard let v else { return "?" }
        let f = NumberFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.numberStyle = .decimal  // 22 897 km, 0,34 €
        f.minimumFractionDigits = digits
        f.maximumFractionDigits = digits
        return f.string(from: NSNumber(value: v)) ?? "?"
    }

    static func eur(_ v: Double?) -> String { v == nil ? "?" : "\(num(v, 2)) €" }

    /// Les heures du serveur : « 2026-12-07T10:58+01:00 », avec ou sans secondes ni fraction.
    static func date(_ s: String?) -> Date? {
        guard let s else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        for p in ["yyyy-MM-dd'T'HH:mmXXXXX", "yyyy-MM-dd'T'HH:mm:ssXXXXX", "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXXXX",
                  "yyyy-MM-dd'T'HH:mm:ss.SSSXXXXX"] {
            f.dateFormat = p
            if let d = f.date(from: s) { return d }
        }
        return nil
    }

    static func hm(_ s: String?) -> String {
        guard let d = date(s) else { return "?" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "HH'h'mm"
        return f.string(from: d)
    }

    /// « jeu. 3, 19h12 » : une date courte pour les listes.
    static func short(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "EEE d, HH'h'mm"
        return f.string(from: d).capitalizedFirstLetter
    }

    static func when(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = Calendar.current.isDateInToday(d) ? "'aujourd''hui' HH'h'mm"
            : Calendar.current.isDateInTomorrow(d) ? "'demain' HH'h'mm" : "EEEE d MMMM HH'h'mm"
        return f.string(from: d)
    }
}

/// Ce qui compte maintenant, en une ligne : charge, débranchement, sinon le mot du jour (widgets, montre).
enum Status {
    static func line(_ g: Glance) -> (String, Color) {
        if let c = g.charge, g.car.plugged == true || g.car.charging == true {
            if let u = c.unplug_by { return ("Débrancher avant \(Fmt.hm(u))", .white) }
            if let t = c.target_pct, let e = c.eta_target { return ("\(t) % vers \(Fmt.hm(e))", Look.charge) }
            return (g.car.charging == true ? "En charge" : "Branchée", Look.charge)
        }
        return (g.brief.title, Look.tone(g.brief.tone))
    }
}


extension String {
    /// Première lettre en capitale (partagé par l'appli, les widgets et la montre).
    var capitalizedFirstLetter: String { prefix(1).uppercased() + dropFirst() }
}

// ---- la mise en page, une règle pour tous les écrans (demande d'Augustin du 10/12/2026 : « on fixe une règle et on
// l'applique partout »). Le détail est dans ios/README.md, section « La mise en page ».
extension Look {
    /// La marge de l'écran, la même partout : titres, cartes, texte s'alignent sur elle.
    static let margin: CGFloat = 20
    /// Le retrait dans une carte : lignes, cases, texte.
    static let inset: CGFloat = 16
    /// La place des pictogrammes en tête de ligne (celle des listes d'iOS).
    static let badge: CGFloat = 28
    /// Le grand chiffre (batterie, coût du mois, charge, température de la clim) : appuyé plutôt que filiforme.
    static func display(_ size: CGFloat = 58) -> Font { .system(size: size, weight: .semibold) }
    /// L'unité d'un grand chiffre, sur la même ligne de base.
    static let displayUnit = Font.system(size: 22, weight: .semibold)
    /// Les pictogrammes : graisse normale, comme le texte qu'ils accompagnent.
    static let iconWeight: Font.Weight = .regular
}

/// Un grand chiffre et son unité, sur la même ligne de base (batterie, coût du mois, charge).
struct DisplayNumber: View {
    let value: String
    let unit: String
    var size: CGFloat = 58

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 3) {
            Text(value).font(Look.display(size)).monospacedDigit().contentTransition(.numericText())
            Text(unit).font(Look.displayUnit).foregroundStyle(Look.text2)
        }
    }
}

/// Le titre d'un onglet : en haut à gauche sur la marge, à la taille des grands titres d'iOS, au plus des boutons
/// ronds à droite.
struct PageTitle<Trailing: View>: View {
    let text: String
    @ViewBuilder var trailing: Trailing

    init(_ text: String, @ViewBuilder trailing: () -> Trailing = { EmptyView() }) {
        self.text = text
        self.trailing = trailing()
    }

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Text(text).font(.largeTitle.weight(.bold)).lineLimit(1).minimumScaleFactor(0.8)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            trailing
        }
        .padding(.top, 8)
    }
}

/// Le pictogramme en tête d'une ligne, comme dans les listes d'iOS : le symbole, en bleu, sans cadre.
struct RowBadge: View {
    let icon: String
    var body: some View {
        Image(systemName: icon).font(.body).foregroundStyle(Look.accent)
            .frame(width: Look.badge, height: Look.badge)
    }
}

/// Une case d'une rangée de cases égales (mesures, chiffres du mois) : pictogramme, valeur et libellé, tout centré.
struct StatCell: View {
    let value: String
    let label: String
    var icon: String?

    var body: some View {
        VStack(spacing: 5) {
            if let icon {
                Image(systemName: icon).font(.body).foregroundStyle(.secondary).frame(height: 20)
            }
            Text(value).font(.title2).monospacedDigit().lineLimit(1).minimumScaleFactor(0.7)
            Text(label).font(.footnote).foregroundStyle(Look.text2).lineLimit(1).minimumScaleFactor(0.8)
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 8).padding(.vertical, 14)
        .accessibilityElement(children: .combine)
    }
}

extension String {
    /// Les phrases du serveur, à la française : un nombre ne se sépare jamais de son unité en fin de ligne
    /// (« 2 °C » coupé après le 2, vu le 10/12/2026).
    var unbreakable: String {
        replacingOccurrences(of: #"(\d) (°C|%|km|kWh|kW|€|min|h\b|nuits?|jours?)"#, with: "$1\u{00A0}$2",
                             options: .regularExpression)
    }
}
