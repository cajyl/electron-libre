import SwiftUI

/// L'onglet Bilan : un mois, son coût, la conso, les recharges, ce qui a bien marché et ce qui a coûté.
struct BilanView: View {
    @Environment(Store.self) private var store
    @State private var month = Store.thisMonth
    @State private var error: String?
    @State private var all = false
    @State private var editing: ChargeItem?

    var body: some View {
        NavigationStack {
            // une liste groupée d'iOS : le chiffre du mois en tête, posé sur le fond, puis une section par sujet
            List {
                if let d = store.months[month] {
                    Section {
                        hero(d)
                            .listRowBackground(Color.clear)
                            .listRowInsets(EdgeInsets(top: 0, leading: 0, bottom: 4, trailing: 4))
                    }
                    Section { stats(d).listRowInsets(EdgeInsets()) }
                    charges(d)
                    if !d.by_temperature.isEmpty { temps(d) }
                    if !d.good.isEmpty {
                        Section("Bien joué") {
                            ForEach(d.good, id: \.self) { g in
                                Label { Text(g).font(.subheadline) } icon: {
                                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Look.charge)
                                }
                            }
                        }
                    }
                    if !d.bad.isEmpty {
                        Section("À corriger") {
                            ForEach(d.bad, id: \.what) { b in
                                LabeledContent {
                                    if let e = b.eur { Text("≈ \(Fmt.eur(e))").monospacedDigit() }
                                } label: {
                                    Label { Text(b.what).font(.subheadline) } icon: {
                                        Image(systemName: "exclamationmark.circle").foregroundStyle(.orange)
                                    }
                                }
                            }
                        }
                    }
                } else if let error {
                    Section { Notice(text: error) }
                } else {
                    Section { ProgressView().frame(maxWidth: .infinity, minHeight: 200) }
                        .listRowBackground(Color.clear)
                }
            }
            .refreshable { await load() }
            .onChange(of: store.showMonth, initial: true) { _, m in  // « Voir le bilan » d'une notification
                if let m { month = m; store.showMonth = nil }
            }
            .sheet(item: $editing) { c in ChargeDetail(c: c) { await load() } }
            .task(id: "\(month)|\(store.epoch)") { all = false; await load() }
            .onChange(of: month) { _, m in  // le mois suivant ou précédent se prépare pendant qu'on lit celui-ci
                Task { try? await store.loadMonth(Self.shift(m, -1)) }
            }
            // le mois en titre, comme le Calendrier d'iOS ; les flèches dans la barre, en verre (iOS 26)
            .navigationTitle(Self.title(month))
            .toolbar {
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button { month = Self.shift(month, -1) } label: { Image(systemName: "chevron.left") }
                        .accessibilityLabel("Mois précédent")
                    Button { month = Self.shift(month, 1) } label: { Image(systemName: "chevron.right") }
                        .accessibilityLabel("Mois suivant")
                        .disabled(month >= Store.thisMonth)
                }
            }
        }
    }

    private func hero(_ d: Month) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if let e = d.eur {
                DisplayNumber(value: Fmt.num(e), unit: "€")
                Text(heroLine(d)).font(.subheadline).foregroundStyle(Look.text2)
            } else {
                DisplayNumber(value: Fmt.num(d.kwh), unit: "kWh")
                Text("rechargés, \(d.charges_count) charge\(d.charges_count > 1 ? "s" : "") dont \(d.fast_count) rapide\(d.fast_count > 1 ? "s" : "")")
                    .font(.subheadline).foregroundStyle(Look.text2)
            }
        }
    }

    private func heroLine(_ d: Month) -> String {
        var s = "de recharge en \(Self.monthName(d.month))"
        if let k = d.eur_kwh { s += ", \(Fmt.eur(k)) le kWh à la borne" }
        if d.unpriced > 0 { s += ", hors \(d.unpriced) charge\(d.unpriced > 1 ? "s" : "") au prix inconnu" }
        return s
    }

    private func stats(_ d: Month) -> some View {
        // les mêmes cases que les mesures de l'onglet Voiture : centrées, avec leur pictogramme
        HStack(spacing: 0) {
            StatCell(value: d.km.map { Fmt.num($0) } ?? "?", label: "km relevés", icon: "road.lanes")
            Divider().overlay(Look.hairline)
            StatCell(value: d.kwh_100.map { Fmt.num($0, 1) } ?? "?", label: "kWh/100 km", icon: "bolt")
            Divider().overlay(Look.hairline)
            StatCell(value: d.eur.map { "\(Fmt.num($0)) €" } ?? "?", label: "coût connu", icon: "eurosign")
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private func charges(_ d: Month) -> some View {
        Section {
            if d.charges.isEmpty {
                Text("Aucune recharge connue ce mois-ci.").font(.subheadline).foregroundStyle(.secondary)
            } else {
                let shown = all ? d.charges : Array(d.charges.prefix(4))
                ForEach(shown) { c in
                    Button { editing = c } label: { ChargeRow(c: c).contentShape(Rectangle()) }.buttonStyle(.plain)
                }
                if d.charges.count > 4 && !all {
                    Button("Les \(d.charges.count) recharges du mois") { withAnimation { all = true } }
                }
            }
        } header: {
            SectionHeader("Recharges", trailing: "vues par la voiture")
        }
    }

    private func temps(_ d: Month) -> some View {
        let maxV = d.by_temperature.map(\.kwh_100).max() ?? 1
        return Section {
            ForEach(d.by_temperature, id: \.label) { b in
                HStack(spacing: 12) {
                    Text(b.label).font(.subheadline).foregroundStyle(.secondary).frame(width: 86, alignment: .leading)
                    GeometryReader { g in
                        ZStack(alignment: .leading) {
                            Capsule().fill(Look.track)
                            Capsule().fill(Look.energy()).frame(width: g.size.width * b.kwh_100 / maxV)
                        }
                    }
                    .frame(height: 6)
                    Text(Fmt.num(b.kwh_100, 1)).font(.subheadline).monospacedDigit().frame(width: 44, alignment: .trailing)
                }
            }
        } header: {
            SectionHeader("Conso selon la température", trailing: "kWh/100 km")
        }
    }

    private func load() async {
        // le mois en cours est déjà chargé à l'ouverture de l'appli (prefetch) : affiché aussitôt, rafraîchi ici
        do { try await store.loadMonth(month); error = nil } catch { if store.months[month] == nil { self.error = error.localizedDescription } }
    }

    // ---- les mois

    static func shift(_ m: String, _ k: Int) -> String {
        let p = m.split(separator: "-").compactMap { Int($0) }
        guard p.count == 2 else { return m }
        var y = p[0], mo = p[1] + k
        if mo < 1 { mo = 12; y -= 1 }
        if mo > 12 { mo = 1; y += 1 }
        return String(format: "%04d-%02d", y, mo)
    }

    static func monthName(_ m: String) -> String {
        let names = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
        let p = m.split(separator: "-").compactMap { Int($0) }
        return p.count == 2 && (1...12).contains(p[1]) ? names[p[1] - 1] : m
    }

    static func title(_ m: String) -> String { monthName(m).capitalizedFirst + " " + String(m.prefix(4)) }
}

private struct ChargeRow: View {
    let c: ChargeItem
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(Fmt.short(c.start)).font(.body)
                    Text(c.station ?? "Borne inconnue").font(.subheadline).foregroundStyle(Look.text2).lineLimit(1)
                    Text("\(Fmt.num(c.soc_start)) → \(Fmt.num(c.soc_end)) %" + (c.minutes.map { ", \(Dur.text($0))" } ?? ""))
                        .font(.subheadline).foregroundStyle(Look.text2)
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(c.eur.map { (c.paid ? "" : "≈ ") + Fmt.eur($0) } ?? "\(Fmt.num(c.kwh, 1)) kWh").font(.body).monospacedDigit()
                    Text(c.paid ? "payés" : c.eur != nil ? "\(Fmt.num(c.kwh, 1)) kWh" : "").font(.footnote).foregroundStyle(.secondary)
                }
            }
            // de 0 à 100 % sur toute la largeur de la ligne : toutes les barres ont la même échelle
            GeometryReader { g in
                let a = (c.soc_start ?? 0) / 100, b = (c.soc_end ?? 0) / 100
                ZStack(alignment: .leading) {
                    Capsule().fill(Look.track)
                    // rapide : le trait allumé ; lente : un trait blanc discret
                    Group {
                        if c.fast { Capsule().fill(Look.energy()) } else { Capsule().fill(Color.white.opacity(0.35)) }
                    }
                    .frame(width: max(5, g.size.width * (b - a))).offset(x: g.size.width * a)
                }
            }
            .frame(height: 5)
        }
    }
}

/// Une recharge du mois : ses chiffres, où c'était, et ce que tu as vraiment payé.
private struct ChargeDetail: View {
    let c: ChargeItem
    let changed: () async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var favs: [Glance.Favorite] = []
    @State private var place: String
    @State private var paid: String
    @State private var busy = false
    @State private var error: String?

    init(c: ChargeItem, changed: @escaping () async -> Void) {
        self.c = c
        self.changed = changed
        _place = State(initialValue: c.id_station ?? "")
        _paid = State(initialValue: c.paid ? Amount.text(c.eur) : "")
    }

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section {
                    LabeledContent("Batterie", value: "\(Fmt.num(c.soc_start)) → \(Fmt.num(c.soc_end)) %")
                    LabeledContent("Énergie", value: "\(Fmt.num(c.kwh, 1)) kWh")
                    if let m = c.minutes { LabeledContent("Durée", value: Dur.text(m)) }
                    if let p = c.avg_kw { LabeledContent("Puissance moyenne", value: "\(Fmt.num(p, 1)) kW") }
                    if let e = c.est_eur { LabeledContent("Coût estimé", value: "≈ \(Fmt.eur(e))") }
                }
                Section {
                    Picker("C'était où ?", selection: $place) {
                        Text("Je ne sais pas").tag("")
                        ForEach(options, id: \.0) { o in Text(o.1).tag(o.0) }
                    }
                    .pickerStyle(.navigationLink)
                    AmountRow(title: "Prix payé", unit: "€", hint: c.est_eur.map { Fmt.num($0, 2) } ?? "0,00", text: $paid)
                } footer: {
                    Text("Le prix payé, d'après ta facture, remplace l'estimation. Une borne absente de la liste : mets-la d'abord en favorite depuis sa fiche.")
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(Fmt.short(c.start))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Fermer") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button("Enregistrer") { Task { await save() } }
                            .disabled(!moved && !priced || (!paid.isEmpty && Amount.parse(paid) == nil))
                    }
                }
            }
            .task { favs = (try? await API().favorites()) ?? [] }
        }
    }

    private var options: [(String, String)] {
        var o = favs.map { ($0.id_station, $0.name) }
        if let id = c.id_station, !o.contains(where: { $0.0 == id }) { o.insert((id, c.station ?? id), at: 0) }
        return o
    }
    private var moved: Bool { place != (c.id_station ?? "") }
    private var priced: Bool { Amount.parse(paid) != (c.paid ? c.eur : nil) }

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            try await API().annotate(c.start, station: moved && !place.isEmpty ? place : nil, clear: moved && place.isEmpty,
                                     paid: priced ? Amount.parse(paid) : nil, clearPaid: priced && paid.isEmpty)
            await changed()
            dismiss()
        } catch { self.error = error.localizedDescription }
    }
}

enum Dur {
    static func text(_ m: Double) -> String { m < 60 ? "\(Int(m.rounded())) min" : "\(Int(m) / 60) h \(String(format: "%02d", Int(m.rounded()) % 60))" }
}

