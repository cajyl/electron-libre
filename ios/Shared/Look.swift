import SwiftUI

/// Le « showroom de nuit » : fond noir, blanc et gris pour tout, **une seule couleur**, le bleu électrique, toujours
/// allumé (son halo). Pas d'icônes de couleur ni d'orange (demande d'Augustin du 8/12/2026, comme Coulée) ; le rouge
/// ne dit que le danger (batterie sous 20 %, trajet impossible sans recharger).
enum Look {
    /// La couleur de l'appli : l'énergie (batterie, charge, ce qui est actif, ce qui va bien).
    static let charge = Color(.displayP3, red: 0.08, green: 0.53, blue: 1.0)
    static let red = Color(red: 1.0, green: 0.38, blue: 0.34)
    static let plate2 = Color(white: 0.10)
    static let text2 = Color(white: 0.64)
    static let text3 = Color(white: 0.40)
    static let hairline = Color.white.opacity(0.12)

    /// Couleur de la batterie selon le niveau : bleu, rouge sous 20 % (comme la batterie de l'iPhone).
    static func tint(_ soc: Double?) -> Color {
        guard let soc else { return text3 }
        return soc < 20 ? red : charge
    }

    /// Le ton du mot du jour : blanc au calme, bleu en charge, rouge en danger.
    static func tone(_ t: String) -> Color {
        switch t {
        case "bad": return red
        case "charge": return charge
        default: return .white
        }
    }

    /// Le cœur d'un trait allumé : la même couleur, plus claire, au centre seulement (comme un tube de néon).
    static func core(_ c: Color) -> Color { c.mix(with: .white, by: 0.38) }
}

extension View {
    /// Le halo de la couleur : discret, une lueur proche et une diffuse. Partout où il y a du bleu.
    func glow(_ color: Color = Look.charge, radius: CGFloat = 6, on: Bool = true) -> some View {
        shadow(color: on ? color.opacity(0.55) : .clear, radius: on ? radius * 0.45 : 0)
            .shadow(color: on ? color.opacity(0.28) : .clear, radius: on ? radius * 1.5 : 0)
    }
}

/// Un trait allumé (jauges, barres) : la couleur, son cœur plus clair, son halo. Pas d'aplat.
struct Neon: View {
    var color: Color = Look.charge
    var height: CGFloat

    var body: some View {
        Capsule().fill(color)
            .overlay {
                Capsule().fill(Look.core(color))
                    .frame(height: max(1, height * 0.36))
                    .padding(.horizontal, height * 0.45)
                    .blur(radius: height * 0.12)
            }
            .glow(color, radius: max(4, height * 1.6))
    }
}

/// Un rond allumé (commande active, éclair de charge) : lumineux au centre, la couleur au bord, son halo.
struct NeonDisc: View {
    var color: Color = Look.charge
    var body: some View {
        Circle()
            .fill(RadialGradient(colors: [Look.core(color), color], center: .init(x: 0.5, y: 0.42), startRadius: 0, endRadius: 34))
            .glow(color, radius: 10)
    }
}

/// La ligne de lumière de la batterie : un tube du même bleu sur toute sa longueur, son halo, et une petite
/// floraison de lumière au niveau du %. Plus de dégradé vers le blanc (illogique : le plein n'est pas « plus blanc »).
struct LightLine: View {
    var soc: Double?
    var height: CGFloat = 4
    var glow = true

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let p = max(0, min(1, (soc ?? 0) / 100))
            let tint = Look.tint(soc)
            ZStack(alignment: .leading) {
                Capsule().fill(Color.white.opacity(0.09))
                if glow {
                    Neon(color: tint, height: height).frame(width: max(height, w * p))
                    Circle()
                        .fill(RadialGradient(colors: [Look.core(tint), tint], center: .center, startRadius: 0, endRadius: height))
                        .frame(width: height * 1.9, height: height * 1.9)
                        .glow(tint, radius: height * 2.4)
                        .offset(x: max(0, w * p - height * 0.95))
                } else {
                    Capsule().fill(tint).frame(width: max(height, w * p))
                }
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityLabel("Batterie")
        .accessibilityValue(soc.map { "\(Int($0.rounded())) %" } ?? "inconnue")
    }
}

/// Le bouton principal (« Y aller », « Régler le serveur ») : une capsule allumée plutôt qu'un aplat bleu.
struct GlowButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 15)
            .background {
                Capsule().fill(LinearGradient(colors: [Look.core(Look.charge), Look.charge], startPoint: .top, endPoint: .bottom))
                    .overlay(Capsule().strokeBorder(.white.opacity(0.25), lineWidth: 1))
                    .glow(radius: configuration.isPressed ? 6 : 12)
            }
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .animation(.spring(response: 0.25, dampingFraction: 1), value: configuration.isPressed)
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
