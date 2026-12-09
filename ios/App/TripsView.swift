import Charts
import SwiftUI

/// L'onglet Trajets : les grands trajets à venir (calendrier « Charge Voiture » et question de la semaine), avec leur
/// verdict, puis la batterie prévue sur sept jours au rythme réel de la voiture.
struct TripsView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @Environment(\.openURL) private var openURL

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    VStack(alignment: .leading, spacing: 12) {
                        SectionTitle("À venir")
                        if let d = store.trips {
                            if d.trips.isEmpty {
                                Plate { Text("Aucun grand trajet prévu. Ajoute-le dans ton calendrier « Charge Voiture » : je prépare la batterie et le préchauffage.")
                                    .font(.subheadline).foregroundStyle(Look.text2) }
                            } else {
                                VStack(spacing: 10) { ForEach(d.trips) { TripCard(t: $0) } }
                            }
                        } else if error == nil {
                            ProgressView().frame(maxWidth: .infinity, minHeight: 120)
                        }
                    }
                    if let f = store.trips?.forecast, f.points.count > 1 {
                        VStack(alignment: .leading, spacing: 12) {
                            SectionTitle("Batterie prévue", trailing: f.pct_per_day.map { "\(Fmt.num($0, 1)) % par jour" })
                            ForecastCard(f: f)
                        }
                    }
                    if let error { Notice(text: error) }
                    if store.trips?.calendar_connected == true {
                        Text("Ton calendrier « Charge Voiture » est relu toutes les 5 min : un trajet ajouté, déplacé ou supprimé dans Google Agenda se retrouve ici.")
                            .font(.footnote).foregroundStyle(Look.text3)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 30)
            }
            .navigationTitle("Trajets")
            .background(Color.black)
            .toolbar {
                if !Server.isDemo, let u = URL(string: Server.url.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/#/trajets") {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { openURL(u) } label: { Image(systemName: "plus") }
                            .accessibilityLabel("Ajouter un trajet dans l'appli web")
                    }
                }
            }
            .refreshable { await load() }
            .task(id: store.epoch) { await load() }
        }
    }

    private func load() async {
        // déjà chargés à l'ouverture de l'appli (prefetch) : affichés aussitôt, rafraîchis ici en silence
        do { try await store.loadTrips(); error = nil } catch { if store.trips == nil { self.error = error.localizedDescription } }
    }
}

/// Les verdicts du serveur, dans les mots de l'appli web.
enum Verdict {
    static func label(_ t: TripItem) -> (String, Color) {
        // le bleu dit « ça va », le blanc « à faire », le rouge « impossible sans recharger »
        if t.needs_place && t.verdict == nil { return ("À préciser", .white) }
        switch t.verdict {
        case "ok": return ("Ça passe", Look.charge)
        case "en_charge": return ("En charge, ça passe", Look.charge)
        case "retour": return ("Retour", Look.text2)
        case "prevoir": return ("À prévoir", Look.text2)
        case "arret", "stop": return ("Un arrêt", .white)
        case "charge_home": return ("Charger avant", .white)
        case "charge_before": return ("Charger avant", Look.red)
        default: return ("?", Look.text2)
        }
    }
}

private struct TripCard: View {
    let t: TripItem
    var body: some View {
        let v = Verdict.label(t)
        Plate {
            HStack(alignment: .firstTextBaseline) {
                Text(title).font(.body.weight(.semibold))
                Spacer()
                Pill(text: v.0, color: v.1)
            }
            Text(sub).font(.subheadline).foregroundStyle(Look.text2)
            if let h = t.headline { Text(h).font(.subheadline) }
            if t.needs_place {
                Notice(text: "Lieu deviné : précise l'adresse dans l'appli web.", systemImage: "mappin.and.ellipse")
            }
        }
    }

    private var title: String {
        t.title + (t.leg == "aller" ? ", aller" : t.leg == "retour" ? ", retour" : "")
    }

    private var sub: String {
        var p = [Fmt.when(t.depart).capitalizedFirst]
        if let d = t.distance_km { p.append("\(Fmt.num(d)) km\(t.round_trip ? " aller-retour" : "")") }
        if t.leg == "aller", let n = t.nights { p.append("\(n) nuit\(n > 1 ? "s" : "") sur place") }
        if t.source == "agenda" { p.append("dans ton calendrier") }
        return p.filter { !$0.isEmpty }.joined(separator: ", ")
    }
}

/// La courbe de la batterie prévue : un trait bleu allumé jusqu'au moment de recharger, puis un pointillé pâle ;
/// le seuil et le moment de brancher en blanc.
private struct ForecastCard: View {
    let f: Forecast

    var body: some View {
        let pts = f.points.compactMap { p in Fmt.date(p.t).map { (d: $0, soc: p.soc) } }
        let cb = Fmt.date(f.charge_by)
        Plate {
            // avant le moment de recharger : plein ; après (si on ne recharge pas) : pointillé pâle
            let before = pts.filter { cb == nil || $0.d <= cb! }
            let after = cb == nil ? [] : pts.filter { $0.d >= cb! }
            // les deux graphiques (halo et trait) sur la même échelle de temps, sinon le halo se décale
            let domain = (pts.first?.d ?? .now)...(pts.last?.d ?? .now.addingTimeInterval(86400))
            ZStack {
                // le halo du trait : le même graphique, le trait seul, flouté dessous (mêmes axes, invisibles)
                Chart {
                    ForEach(Array(before.enumerated()), id: \.offset) { _, p in
                        LineMark(x: .value("Jour", p.d), y: .value("%", p.soc))
                            .foregroundStyle(Look.charge)
                            .lineStyle(StrokeStyle(lineWidth: 5, lineCap: .round))
                            .interpolationMethod(.monotone)
                    }
                }
                .modifier(ForecastAxes(hidden: true, domain: domain))
                .blur(radius: 6)
                .opacity(0.8)
                .accessibilityHidden(true)
                Chart {
                    ForEach(Array(before.enumerated()), id: \.offset) { _, p in
                        AreaMark(x: .value("Jour", p.d), y: .value("%", p.soc))
                            .foregroundStyle(LinearGradient(colors: [Look.charge.opacity(0.26), .clear], startPoint: .top, endPoint: .bottom))
                            .interpolationMethod(.monotone)
                        LineMark(x: .value("Jour", p.d), y: .value("%", p.soc), series: .value("Partie", "avant"))
                            .foregroundStyle(Look.charge)
                            .lineStyle(StrokeStyle(lineWidth: 2, lineCap: .round))
                            .interpolationMethod(.monotone)
                    }
                    ForEach(Array(([before.last].compactMap { $0 } + after).enumerated()), id: \.offset) { _, p in
                        LineMark(x: .value("Jour", p.d), y: .value("%", p.soc), series: .value("Partie", "après"))
                            .foregroundStyle(.white.opacity(0.3))
                            .lineStyle(StrokeStyle(lineWidth: 1.6, lineCap: .round, dash: [2, 5]))
                            .interpolationMethod(.monotone)
                    }
                    if let floor = f.floor {
                        RuleMark(y: .value("Seuil", floor))
                            .foregroundStyle(.white.opacity(0.35))
                            .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4]))
                    }
                    if let cb {
                        RuleMark(x: .value("Recharger", cb))
                            .foregroundStyle(.white.opacity(0.45))
                            .annotation(position: .top, alignment: .center) {
                                Text(adviseText).font(.caption2.weight(.semibold)).foregroundStyle(.white)
                            }
                    }
                    ForEach(Array(f.trips.enumerated()), id: \.offset) { _, t in
                        if let d = Fmt.date(t.t), let s = t.soc_before {
                            PointMark(x: .value("Trajet", d), y: .value("%", s))
                                .foregroundStyle(.white)
                                .annotation(position: .top) { Text(t.title).font(.caption2).foregroundStyle(Look.text2) }
                        }
                    }
                }
                .modifier(ForecastAxes(hidden: false, domain: domain))
            }
            .frame(height: 180)
            if let b = f.basis { Text(b.capitalizedFirst + ", plus les grands trajets connus.").font(.footnote).foregroundStyle(Look.text3) }
        }
        .environment(\.locale, Locale(identifier: "fr_FR"))
    }

    private var adviseText: String {
        guard let a = Fmt.date(f.advise) else { return "recharger" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "EEEE"
        return Calendar.current.isDateInToday(a) ? "brancher ce soir" : "brancher \(f.string(from: a)) soir"
    }
}

/// Les axes du graphique de la batterie prévue ; invisibles (mais à la même place) sous le halo.
private struct ForecastAxes: ViewModifier {
    let hidden: Bool
    let domain: ClosedRange<Date>
    func body(content: Content) -> some View {
        content
            .chartXScale(domain: domain)
            .chartYScale(domain: 0...100)
            .chartYAxis {
                AxisMarks(position: .trailing, values: [0, 50, 100]) { _ in
                    AxisGridLine().foregroundStyle(.white.opacity(hidden ? 0 : 0.08))
                    AxisValueLabel().foregroundStyle(hidden ? Color.clear : Look.text2)
                }
            }
            .chartXAxis {
                AxisMarks(values: .stride(by: .day)) { _ in
                    AxisGridLine().foregroundStyle(.white.opacity(hidden ? 0 : 0.05))
                    AxisValueLabel(format: .dateTime.weekday(.abbreviated)).foregroundStyle(hidden ? Color.clear : Look.text2)
                }
            }
    }
}
