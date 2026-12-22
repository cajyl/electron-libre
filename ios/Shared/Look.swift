import SwiftUI

/// Les couleurs et les matières (passe sur la forme du 16/12/2026, demande d'Augustin : « le bleu en aplat fait un
/// peu cheapos », viser les applis des grandes marques, Tesla en tête). Une seule lumière : l'électricité.
/// - **blanc** pour ce qui se touche (boutons, liens, onglet choisi), comme les applis de Tesla, Porsche ou Lucid ;
/// - **l'énergie** (batterie, charge, clim qui tourne, interrupteurs allumés) est la seule couleur : un bleu électrique
///   en Display P3, posé en matière (`energy` : sombre au départ, vif au niveau, un reflet sur le dessus) et pas en aplat ;
/// - le **rouge** pour le danger (batterie sous 20 %, trajet impossible), dans la même matière ;
/// - le texte et les fonds du système. Toujours aucun halo.
enum Look {
    /// Ce qui se touche : blanc.
    static let accent = Color.white
    /// L'électricité, pour les petites marques (points, pictogrammes) ; les surfaces prennent `energy`.
    static let charge = Color(.displayP3, red: 0.13, green: 0.47, blue: 1.0)
    /// Le départ du tube de lumière : un cobalt profond.
    static let chargeDeep = Color(.displayP3, red: 0.02, green: 0.14, blue: 0.70)
    /// Le bord du niveau : un bleu glacier, presque blanc.
    static let chargeIce = Color(.displayP3, red: 0.66, green: 0.88, blue: 1.0)
    /// Les interrupteurs allumés : la même lumière (plus de vert à côté du bleu).
    static let toggle = charge
    static let red = Color(.displayP3, red: 1.0, green: 0.28, blue: 0.24)
    static let redDeep = Color(.displayP3, red: 0.52, green: 0.04, blue: 0.07)
    static let redIce = Color(.displayP3, red: 1.0, green: 0.66, blue: 0.60)

    /// La matière de l'énergie, en longueur (jauges, barres) : sombre au départ, vive au bord, comme un tube de verre
    /// éclairé de l'intérieur ; rouge sous 20 %.
    static func energy(_ soc: Double? = nil) -> LinearGradient {
        let low = (soc ?? 100) < 20
        return LinearGradient(stops: [.init(color: low ? redDeep : chargeDeep, location: 0),
                                      .init(color: low ? red : charge, location: 0.72),
                                      .init(color: low ? redIce : chargeIce, location: 1)],
                              startPoint: .leading, endPoint: .trailing)
    }

    /// La même lumière pour un pictogramme (éclair, prise, ventilateur) : claire en haut, comme un métal éclairé.
    static let energyGlyph = LinearGradient(colors: [chargeIce, charge], startPoint: .top, endPoint: .bottom)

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

    /// Le ton d'une phrase : blanc, rouge en danger (en charge, un éclair la précède : le texte reste blanc).
    static func tone(_ t: String) -> Color {
        t == "bad" ? red : .primary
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

/// Un rond de lumière (pastille de la charge) : la matière de l'énergie en diagonale et un reflet sur le haut, comme
/// une perle de verre éclairée ; une autre couleur reste pleine.
struct NeonDisc: View {
    var color: Color = Look.charge
    var body: some View {
        if color == Look.charge {
            Circle()
                .fill(LinearGradient(colors: [Look.chargeIce, Look.charge, Look.chargeDeep],
                                     startPoint: .topLeading, endPoint: .bottomTrailing))
                .overlay(alignment: .top) {
                    Ellipse().fill(LinearGradient(colors: [.white.opacity(0.45), .white.opacity(0)],
                                                  startPoint: .top, endPoint: .bottom))
                        .scaleEffect(x: 0.62, y: 0.42, anchor: .top)
                        .padding(.top, 1.5)
                }
        } else {
            Circle().fill(color)
        }
    }
}

/// La jauge de la batterie : une piste sombre et un tube de lumière jusqu'au niveau (`Look.energy`), avec un reflet
/// sur le dessus ; pendant une charge, une lueur la parcourt lentement (coupée si « Réduire les animations »).
struct LightLine: View {
    var soc: Double?
    var height: CGFloat = 4
    var glow = true
    var charging = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { geo in
            let p = max(0, min(1, (soc ?? 0) / 100))
            ZStack(alignment: .leading) {
                Capsule().fill(Look.track)
                if soc != nil {
                    Capsule().fill(Look.energy(soc))
                        .overlay(alignment: .top) {
                            // le reflet : une fine ligne de lumière sur le dessus du tube
                            Capsule()
                                .fill(LinearGradient(colors: [.white.opacity(0.55), .white.opacity(0)],
                                                     startPoint: .top, endPoint: .bottom))
                                .frame(height: max(1, height * 0.45))
                                .padding(.horizontal, height * 0.5)
                                .padding(.top, height * 0.08)
                        }
                        .overlay { if charging && !reduceMotion { Sheen() } }
                        .clipShape(Capsule())
                        .frame(width: max(height, geo.size.width * p))
                }
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityLabel("Batterie")
        .accessibilityValue(soc.map { "\(Int($0.rounded())) %" } ?? "inconnue")
    }
}

/// La lueur qui parcourt le tube pendant une charge : lente, discrète, comme l'électricité qui passe.
private struct Sheen: View {
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30)) { ctx in
            GeometryReader { g in
                let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2.6) / 2.6
                let band = max(24, g.size.width * 0.35)
                LinearGradient(colors: [.clear, .white.opacity(0.38), .clear], startPoint: .leading, endPoint: .trailing)
                    .frame(width: band)
                    .offset(x: -band + (g.size.width + band) * t)
            }
        }
        .allowsHitTesting(false)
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
        f.dateFormat = "HH:mm"
        return f.string(from: d)
    }

    /// « jeu. 3, 19:12 » : une date courte pour les listes.
    static func short(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "EEE d, HH:mm"
        return f.string(from: d).capitalizedFirstLetter
    }

    static func when(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = Calendar.current.isDateInToday(d) ? "'aujourd''hui à' HH:mm"
            : Calendar.current.isDateInTomorrow(d) ? "'demain à' HH:mm"
            // l'année seulement quand elle aide : un départ de l'an prochain, dans plus de deux mois
            : d.timeIntervalSinceNow > 60 * 86400 && !Calendar.current.isDate(d, equalTo: .now, toGranularity: .year)
            ? "EEEE d MMMM yyyy 'à' HH:mm" : "EEEE d MMMM 'à' HH:mm"
        return f.string(from: d)
    }
}

/// Ce qui compte maintenant, en une ligne : charge, débranchement, sinon le mot du jour (widgets, montre).
enum Status {
    static func line(_ g: Glance) -> (String, Color) {
        if let c = g.charge, g.car.plugged == true || g.car.charging == true {
            if let u = c.unplug_by { return ("Débrancher avant \(Fmt.hm(u))", .white) }
            if let t = c.target_pct, let e = c.eta_target { return ("\(t) % vers \(Fmt.hm(e))", .white) }
            return (g.car.charging == true ? "En charge" : "Branchée", .white)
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
    /// Le grand chiffre (batterie, coût du mois, charge, température de la clim) : grand et fin, comme les compteurs
    /// des applis des grandes marques (16/12/2026 ; il était demi-gras).
    static func display(_ size: CGFloat = 72) -> Font { .system(size: size, weight: .light) }
    /// L'unité d'un grand chiffre, sur la même ligne de base.
    static let displayUnit = Font.system(size: 24, weight: .light)
    /// Les pictogrammes : graisse normale, comme le texte qu'ils accompagnent.
    static let iconWeight: Font.Weight = .regular
}

/// Un grand chiffre et son unité, sur la même ligne de base (batterie, coût du mois, charge).
struct DisplayNumber: View {
    let value: String
    let unit: String
    var size: CGFloat = 72

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            Text(value).font(Look.display(size)).monospacedDigit().tracking(-size * 0.03)
                .contentTransition(.numericText())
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

/// Le pictogramme en tête d'une ligne : le symbole en blanc, sans cadre, comme l'appli Tesla.
struct RowBadge: View {
    let icon: String
    var body: some View {
        Image(systemName: icon).font(.body).foregroundStyle(.primary)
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
