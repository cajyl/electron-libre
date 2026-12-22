import Charts
import SwiftUI

/// L'onglet Trajets : les grands trajets à venir (calendrier « Charge Voiture » et question de la semaine), avec leur
/// verdict, puis la batterie prévue sur sept jours au rythme réel de la voiture.
struct TripsView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    /// La feuille ouverte : un nouveau trajet, ou celui qu'on touche.
    @State private var adding = false
    @State private var editing: Edited?
    private struct Edited: Identifiable { let t: TripItem; var id: String { t.row } }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if let d = store.trips {
                        if d.trips.isEmpty {
                            Text("Aucun grand trajet prévu. Ajoutes-en un : je te dis quand recharger, et la voiture sera à bonne température au départ.")
                                .font(.subheadline).foregroundStyle(.secondary)
                            Button("Ajouter un trajet") { adding = true }
                        } else {
                            ForEach(d.trips, id: \.row) { t in
                                if t.id != nil || t.uid != nil {
                                    Button { editing = Edited(t: t) } label: { TripCard(t: t).contentShape(Rectangle()) }
                                        .buttonStyle(.plain)
                                        .swipeActions {
                                            if let id = t.id {
                                                Button("Supprimer", role: .destructive) { Task { await remove(id) } }
                                            }
                                        }
                                } else { TripCard(t: t) }
                            }
                        }
                    } else if error == nil {
                        ProgressView().frame(maxWidth: .infinity, minHeight: 120)
                    }
                } header: {
                    Text("À venir")
                } footer: {
                    if let r = remindText { Text(r) }
                    if store.trips?.calendar_connected == true {
                        Text("Ton calendrier « \(store.trips?.calendar_name ?? "Charge Voiture") » est relu toutes les 5 min : un trajet ajouté, déplacé ou supprimé dans Google Agenda se retrouve ici.")
                    }
                }
                if let f = store.trips?.forecast, f.points.count > 1 {
                    Section {
                        ForecastCard(f: f)
                    } header: {
                        SectionHeader("Batterie prévue", trailing: f.pct_per_day.map { "\(Fmt.num($0, 1)) % par jour" })
                    } footer: {
                        if let b = f.basis { Text(b.capitalizedFirst + ", plus les grands trajets connus.") }
                    }
                }
                if let error { Section { Notice(text: error) } }
            }
            .navigationTitle("Trajets")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { adding = true } label: { Image(systemName: "plus") }
                        .accessibilityLabel("Ajouter un trajet")
                }
            }
            .sheet(isPresented: $adding) { TripSheet().environment(store) }
            .sheet(item: $editing) { e in
                if e.t.id != nil { TripSheet(trip: e.t).environment(store) } else { EventSheet(trip: e.t).environment(store) }
            }
            .refreshable { await load() }
            .task(id: store.epoch) { await load() }
        }
    }

    /// Dit sous la liste ce que l'écran d'ajout promet, pour ne pas avoir à y retourner.
    private var remindText: String? {
        guard let d = store.trips, !d.trips.isEmpty, let h = d.alerts?.eveText else { return nil }
        let who = d.trips.allSatisfy { $0.reminded == true } ? "Chaque trajet" : "Un trajet noté ici"
        return "\(who) t'est rappelé la veille à \(h), même si la batterie suffit."
    }

    private func remove(_ id: Int) async {
        store.trips?.trips.removeAll { $0.id == id }  // tout de suite à l'écran
        do { try await API().deleteTrip(id) } catch { store.toast = error.localizedDescription }
        await store.tripsChanged()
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
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                // le titre passe à la ligne plutôt que d'être coupé ; l'étiquette garde sa taille
                Text(title).font(.body.weight(.semibold)).fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Pill(text: v.0, color: v.1).fixedSize()
            }
            Text(sub.unbreakable).font(.subheadline).foregroundStyle(.secondary)
            if let h = t.headline { Text(h.unbreakable).font(.subheadline) }
            if t.needs_place {
                Notice(text: t.guess.map { "J'ai supposé « \($0) ». Touche pour préciser l'adresse." } ?? "Lieu deviné. Touche pour préciser l'adresse.",
                       systemImage: "mappin.and.ellipse").padding(.top, 4)
            }
        }
        .padding(.vertical, 4)
        .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }  // même trait sous une ligne à pictogramme
    }

    private var title: String {
        t.title + (t.leg == "aller" ? ", aller" : t.leg == "retour" ? ", retour" : "")
    }

    private var sub: String {
        var p = [Fmt.when(t.depart).capitalizedFirst]
        if let k = t.kmText { p.append(k) }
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
        VStack(alignment: .leading, spacing: 8) {
            // avant le moment de recharger : plein ; après (si on ne recharge pas) : pointillé pâle
            let before = pts.filter { cb == nil || $0.d <= cb! }
            let after = cb == nil ? [] : pts.filter { $0.d >= cb! }
            let domain = (pts.first?.d ?? .now)...(pts.last?.d ?? .now.addingTimeInterval(86400))
            Chart {
                ForEach(Array(before.enumerated()), id: \.offset) { _, p in
                    AreaMark(x: .value("Jour", p.d), y: .value("%", p.soc))
                        .foregroundStyle(LinearGradient(colors: [Look.charge.opacity(0.32), Look.chargeDeep.opacity(0.08), .clear],
                                                        startPoint: .top, endPoint: .bottom))
                        .interpolationMethod(.monotone)
                    LineMark(x: .value("Jour", p.d), y: .value("%", p.soc), series: .value("Partie", "avant"))
                        // la courbe dans la matière de l'énergie : claire en haut, profonde quand la batterie baisse
                        .foregroundStyle(LinearGradient(colors: [Look.chargeIce, Look.charge, Look.chargeDeep],
                                                        startPoint: .top, endPoint: .bottom))
                        .lineStyle(StrokeStyle(lineWidth: 2.5, lineCap: .round))
                        .interpolationMethod(.monotone)
                }
                ForEach(Array(([before.last].compactMap { $0 } + after).enumerated()), id: \.offset) { _, p in
                    LineMark(x: .value("Jour", p.d), y: .value("%", p.soc), series: .value("Partie", "après"))
                        .foregroundStyle(Color.secondary)
                        .lineStyle(StrokeStyle(lineWidth: 1.6, lineCap: .round, dash: [2, 5]))
                        .interpolationMethod(.monotone)
                }
                if let floor = f.floor {
                    RuleMark(y: .value("Seuil", floor))
                        .foregroundStyle(Look.red.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4]))
                }
                if let cb {
                    RuleMark(x: .value("Recharger", cb))
                        .foregroundStyle(Color.secondary)
                        .annotation(position: .top, alignment: .center) {
                            Text(adviseText).font(.caption2.weight(.semibold)).foregroundStyle(.primary)
                        }
                }
                ForEach(Array(f.trips.enumerated()), id: \.offset) { _, t in
                    if let d = Fmt.date(t.t), let s = t.soc_before {
                        PointMark(x: .value("Trajet", d), y: .value("%", s))
                            .foregroundStyle(.white)
                            .annotation(position: .top) { Text(t.title).font(.caption2).foregroundStyle(.secondary) }
                    }
                }
            }
            .modifier(ForecastAxes(hidden: false, domain: domain))
            .frame(height: 180)
        }
        .padding(.vertical, 8)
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
