import SwiftUI
import WidgetKit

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
    /// Le doute : une borne muette ou plus utilisée depuis des jours. La seule autre couleur, demandée par Augustin pour
    /// ça (22/12/2026 : « peut-être une couleur un peu spécifique ») : le point d'état d'une borne, et une charge dont la
    /// voiture ne donne plus de nouvelles.
    static let doubt = Color(.displayP3, red: 1.0, green: 0.72, blue: 0.20)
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
    /// Éteinte (blanche) dans l'activité en direct tant que le courant ne passe pas : le bleu y veut dire « ça charge ».
    var lit = true
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { geo in
            let p = max(0, min(1, (soc ?? 0) / 100))
            ZStack(alignment: .leading) {
                Capsule().fill(Look.track)
                if soc != nil {
                    Capsule().fill(lit ? AnyShapeStyle(Look.energy(soc)) : AnyShapeStyle(Color.white.opacity(0.45)))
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

// ---- TTC ou hors taxe
/// Le serveur ne donne que des prix TTC ; pour une société qui récupère la TVA, on les écrit hors taxe, et on le dit
/// (demande d'Augustin du 23/12/2026). Le réglage vit sur le serveur, le même partout ; l'iPhone en garde une copie. Le stationnement n'est
/// pas une recharge : jamais converti.
enum Prices {
    private static let key = "prixTVA"   // 0 : TTC ; sinon le taux de TVA à retirer
    static var rate: Double { Server.shared.double(forKey: key) }
    static var ht: Bool { rate > 0 }
    static var unit: String { ht ? "€ HT" : "€" }
    /// Ce qu'on saisit reste TTC, comme sur la borne ou la facture : on le dit quand le reste est hors taxe.
    static var typed: String { ht ? "€ TTC" : "€" }
    static func shown(_ ttc: Double) -> Double { ttc / (1 + rate / 100) }
    /// Un seuil affiché dans l'unité du moment, rendu en TTC pour le serveur.
    static func ttc(_ v: Double) -> Double { v * (1 + rate / 100) }
    /// Garde le réglage du serveur ; vrai s'il vient de changer.
    @discardableResult static func keep(_ p: Glance.Prices?) -> Bool {
        guard let p else { return false }
        let new = p.ht ? p.vat_rate : 0
        guard new != rate else { return false }
        Server.shared.set(new, forKey: key)
        return true
    }
}

// ---- nombres et heures à la française
enum Fmt {
    static func num(_ v: Double?, _ digits: Int = 0) -> String {
        guard let v else { return "?" }
        return numbers[min(max(digits, 0), 3)].string(from: NSNumber(value: v)) ?? "?"
    }

    /// Fabriqués une fois : un écran en écrit des dizaines, et les refaire à chaque nombre coûte cher.
    private static let numbers: [NumberFormatter] = (0...3).map { digits in
        let f = NumberFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.numberStyle = .decimal  // 22 897 km, 0,34 €
        f.minimumFractionDigits = digits
        f.maximumFractionDigits = digits
        return f
    }
    private static func formatter(_ pattern: String, _ locale: String = "fr_FR") -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: locale)
        f.dateFormat = pattern
        return f
    }
    private static let stamps = ["yyyy-MM-dd'T'HH:mmXXXXX", "yyyy-MM-dd'T'HH:mm:ssXXXXX", "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXXXX",
                                 "yyyy-MM-dd'T'HH:mm:ss.SSSXXXXX"].map { formatter($0, "en_US_POSIX") }
    private static let weekday = formatter("EEEE")
    private static let dayMonth = formatter("d MMMM")
    private static let shortDay = formatter("EEE d")
    private static let longDay = formatter("EEEE d MMMM")
    private static let longYear = formatter("EEEE d MMMM yyyy")
    /// « lundi »
    static func dayName(_ d: Date) -> String { weekday.string(from: d) }
    /// « lundi 7 décembre », avec l'année quand ce n'est pas celle-ci.
    static func longDate(_ d: Date, year: Bool = true) -> String {
        (year && !Calendar.current.isDate(d, equalTo: .now, toGranularity: .year) ? longYear : longDay).string(from: d)
    }

    /// Un prix du serveur (TTC), écrit comme on le veut : « 0,35 € », ou « 0,29 € HT ».
    static func eur(_ v: Double?, _ digits: Int = 2) -> String { v.map { "\(num(Prices.shown($0), digits)) \(Prices.unit)" } ?? "?" }
    /// Le kWh d'une borne pour ta voiture : « Gratuite » quand l'opérateur l'annonce (« 0,00 € » se lisait comme un champ vide).
    static func kwh(_ v: Double?) -> String { v == 0 ? "Gratuite" : eur(v) }

    /// Les heures du serveur : « 2026-12-07T10:58+01:00 », avec ou sans secondes ni fraction.
    static func date(_ s: String?) -> Date? {
        guard let s else { return nil }
        for f in stamps { if let d = f.date(from: s) { return d } }
        return nil
    }

    /// Une heure passée, avec le jour quand ce n'est plus aujourd'hui : « 14 h 23 », « hier 23 h 14 », « lundi 23 h 14 »,
    /// « le 3 décembre » (« Sans nouvelle depuis ... », « Relevé ... »).
    static func since(_ d: Date?, at now: Date = .now) -> String {
        guard let d else { return "un moment" }
        let cal = Calendar.current
        let days = cal.dateComponents([.day], from: cal.startOfDay(for: d), to: cal.startOfDay(for: now)).day ?? 0
        switch days {
        case ...0: return clock(d)
        case 1: return "hier \(clock(d))"
        case 2...6: return "\(weekday.string(from: d)) \(clock(d))"
        default: return "le \(dayMonth.string(from: d))"
        }
    }

    /// « le 24 décembre » : un jour, sans heure.
    static func onDay(_ s: String?) -> String? { date(s).map { "le \(dayMonth.string(from: $0))" } }

    /// Le même moment après un verbe : « vu à 14 h 23 », « relevé hier à 23 h 14 ».
    static func moment(_ d: Date, at now: Date = .now) -> String {
        since(d, at: now).replacingOccurrences(of: clock(d), with: "à\u{00A0}" + clock(d))
    }

    static func hm(_ s: String?) -> String {
        guard let d = date(s) else { return "?" }
        return clock(d)
    }

    /// « 7 h 45 », « 8 h » : comme les phrases du serveur (22/12/2026). Espaces insécables : l'heure ne se coupe pas.
    static func clock(_ d: Date) -> String {
        let c = Calendar.current.dateComponents([.hour, .minute], from: d)
        let m = c.minute ?? 0
        return "\(c.hour ?? 0)\u{00A0}h" + (m == 0 ? "" : "\u{00A0}" + String(format: "%02d", m))
    }

    /// « 38 min », « 4 h 50 » : 290 minutes ne parlent à personne.
    static func duration(_ min: Int) -> String {
        min < 60 ? "\(min) min" : min % 60 == 0 ? "\(min / 60) h" : "\(min / 60) h " + String(format: "%02d", min % 60)
    }

    /// « jeu. 3, 19:12 » : une date courte pour les listes.
    /// Sans heure (`dayOnly`) pour un événement « journée entière » : celle qu'envoie le serveur est supposée.
    static func short(_ s: String?, dayOnly: Bool = false) -> String {
        guard let d = date(s) else { return "" }
        return shortDay.string(from: d).capitalizedFirstLetter + (dayOnly ? "" : ", " + clock(d))
    }

    static func when(_ s: String?, dayOnly: Bool = false) -> String {
        guard let d = date(s) else { return "" }
        let at = dayOnly ? ", heure non précisée" : " à " + clock(d)
        if Calendar.current.isDateInToday(d) { return "aujourd'hui" + at }
        if Calendar.current.isDateInTomorrow(d) { return "demain" + at }
        // l'année seulement quand elle aide : un départ de l'an prochain, dans plus de deux mois
        let far = d.timeIntervalSinceNow > 60 * 86400 && !Calendar.current.isDate(d, equalTo: .now, toGranularity: .year)
        return (far ? longYear : longDay).string(from: d) + at
    }
}

/// Ce qui compte maintenant, en une ligne : charge, débranchement, sinon le mot du jour (widgets, montre).
enum Status {
    static func line(_ g: Glance, at date: Date = .now) -> (String, Color) {
        if let c = g.charge, let phase = g.phase(at: date) {
            switch phase {
            case .stopped: return ("Branchée, ne charge pas", Look.red)
            case .waiting: return ("Branchée, attend le courant", .white)
            case .planned: return ("Charge programmée", .white)
            // chargée, mais encore sur la borne : ce qui compte est l'heure où il faut l'avoir débranchée
            case .ended: return (Fmt.date(c.unplug_by).flatMap { $0 > date ? "Débrancher avant \(Fmt.clock($0))" : nil } ?? "Charge terminée", .white)
            case .silent: return ("Sans nouvelle depuis \(Fmt.since(g.lastNews, at: date))", Look.doubt)
            case .plugged: return ("Branchée", .white)
            case .charging: break
            }
            if c.speed_tone == "bad", let s = c.speedText { return ("Charge très lente, \(s)", Look.red) }
            if let u = c.unplug_by { return ("Débrancher avant \(Fmt.hm(u))", .white) }
            if let t = c.target_pct, let e = c.eta_target { return ("\(t) % vers \(Fmt.hm(e))", .white) }
            return ("En charge", .white)
        }
        return (g.brief.title, Look.tone(g.brief.tone))
    }
}


extension String {
    /// Première lettre en capitale (partagé par l'appli, les widgets et la montre).
    var capitalizedFirstLetter: String { prefix(1).uppercased() + dropFirst() }
    var lowercasedFirst: String { prefix(1).lowercased() + dropFirst() }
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
    /// La pastille « disponible ou non » d'une borne.
    static let status: CGFloat = 40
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
    /// La hauteur du pictogramme suit la taille du texte : fixe, il mordait sur le chiffre en très gros caractères.
    @ScaledMetric(relativeTo: .body) private var iconHeight: CGFloat = 20

    var body: some View {
        VStack(spacing: 5) {
            if let icon {
                Image(systemName: icon).font(.body).foregroundStyle(.secondary).frame(height: iconHeight)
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

/// Une borne est-elle disponible ? Comme un accessoire de l'app Maison ou une commande du Centre de contrôle (22/12/2026,
/// après un essai en vert et rouge refusé : « ça fait iOS d'il y a dix ans ») : **allumée** (disque blanc, borne noire), une
/// prise est libre ; **éteinte et barrée**, aucune ; éteinte, la borne ne publie pas son état ; ambre avec un point
/// d'exclamation, à vérifier. Ni vert ni rouge : c'est la lumière qui répond, et le dessin change avec elle.
enum PlugMark: String, CaseIterable {
    case libre, occupe, douteux, hs, sans_etat, fermee

    var symbol: String {
        switch self {
        case .libre, .sans_etat: "ev.charger.fill"
        case .occupe, .hs: "ev.charger.slash.fill"
        case .douteux: "ev.charger.exclamationmark.fill"
        case .fermee: "moon.fill"
        }
    }

    /// Rien à y prendre maintenant : toute la ligne s'éteint avec la pastille.
    var off: Bool { self == .occupe || self == .hs || self == .fermee }

    /// Pour une borne entière : une seule prise libre suffit à y aller.
    static func of(_ plugs: [Plug]) -> PlugMark {
        [.libre, .occupe, .douteux, .hs].first { m in plugs.contains { $0.state == m.rawValue } } ?? .sans_etat
    }
}

struct PlugBadge: View {
    let mark: PlugMark
    var size: CGFloat = Look.status
    /// Un autre dessin que la borne : le type de prise, dans la fiche.
    var symbol: String? = nil
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1
    @Environment(\.widgetRenderingMode) private var rendering

    var body: some View {
        let side = size * min(max(scale, 1), 1.4), lit = mark == .libre
        let glyph = Image(systemName: symbol ?? mark.symbol).font(.system(size: side * 0.43, weight: .medium))
        ZStack {
            Circle().fill(.white.opacity(lit ? 1 : 0.1))
            if !lit {
                glyph.foregroundStyle(mark == .douteux ? AnyShapeStyle(Look.doubt) : AnyShapeStyle(.white.opacity(0.45)))
            } else if rendering == .fullColor {
                glyph.foregroundStyle(.black)
            } else {
                glyph.blendMode(.destinationOut)  // écran d'accueil teinté, une seule couleur : le dessin se découpe
            }
        }
        .compositingGroup()
        .frame(width: side, height: side)
        .accessibilityHidden(true)
    }
}

extension Plug {
    /// Ce que VoiceOver lit : « 24 kW continu, 1 libre sur 2, une autre muette depuis le 23/11 ».
    var spoken: String { [text, label, note].compactMap { $0 }.joined(separator: ", ") }
}

/// Le sous-titre d'une borne : ses prises, celles qui sont libres en blanc avec leur nombre, les autres en gris.
struct PlugLine: View {
    let plugs: [Plug]
    var font: Font = .subheadline
    /// Borne fermée : rien n'est à prendre, même si une prise est annoncée libre.
    var closed = false

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 14) { items }
            VStack(alignment: .leading, spacing: 3) { items }
        }
        .font(font).monospacedDigit()
    }

    private var items: some View {
        ForEach(plugs, id: \.self) { p in
            let free = p.free > 0 && !closed
            HStack(spacing: 4) {
                Image(systemName: p.symbol).imageScale(.small)
                Text(p.short.unbreakable + (free ? "\u{00A0}\u{00A0}\(p.free)\u{00A0}libre\(p.free > 1 ? "s" : "")" : ""))
            }
            .fontWeight(free ? .semibold : .regular)
            .foregroundStyle(free ? AnyShapeStyle(.white) : AnyShapeStyle(Look.text2))
            .lineLimit(1).minimumScaleFactor(0.6)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(closed ? p.text : p.spoken)
        }
    }
}

extension Plug {
    /// L'état d'une prise vu il y a plus d'une demi-heure ne dit plus rien : ni libre, ni occupée.
    var forgotten: Plug {
        guard state == "libre" || state == "occupe" else { return self }
        var p = self
        p.state = "sans_etat"; p.label = "état inconnu"; p.note = nil; p.free = 0; p.busy = nil
        return p
    }

    /// L'éclair : charge rapide ; la prise : avec ton câble.
    var symbol: String { dc ? "bolt.fill" : "powerplug.fill" }

    /// « À vérifier, pas utilisée depuis 12 jours » : l'état d'un côté, sa raison de l'autre.
    var verdict: String { label.components(separatedBy: ", ")[0] }
    var reason: String? {
        let r = (label.components(separatedBy: ", ").dropFirst() + [note].compactMap { $0 }).joined(separator: ", ")
        return r.isEmpty ? nil : r
    }
}
