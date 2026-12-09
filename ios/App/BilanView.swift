import SwiftUI

/// L'onglet Bilan : un mois, son coût, la conso, les recharges, ce qui a bien marché et ce qui a coûté.
struct BilanView: View {
    @Environment(Store.self) private var store
    @State private var month = Store.thisMonth
    @State private var error: String?
    @State private var all = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    header
                    if let d = store.months[month] {
                        hero(d)
                        stats(d)
                        charges(d)
                        if !d.by_temperature.isEmpty { temps(d) }
                        if !d.good.isEmpty {
                            VStack(alignment: .leading, spacing: 12) {
                                SectionTitle("Bien joué")
                                Plate {
                                    ForEach(d.good, id: \.self) { g in
                                        Label { Text(g) } icon: { Image(systemName: "checkmark.circle.fill").foregroundStyle(Look.charge).glow() }
                                            .font(.subheadline)
                                    }
                                }
                            }
                        }
                        if !d.bad.isEmpty {
                            VStack(alignment: .leading, spacing: 12) {
                                SectionTitle("À corriger")
                                Plate {
                                    ForEach(d.bad, id: \.what) { b in
                                        HStack(alignment: .top) {
                                            Image(systemName: "exclamationmark.circle").foregroundStyle(.white)
                                            Text(b.what).font(.subheadline)
                                            Spacer()
                                            if let e = b.eur { Text("≈ \(Fmt.eur(e))").font(.subheadline.weight(.semibold)).monospacedDigit() }
                                        }
                                    }
                                }
                            }
                        }
                    } else if let error {
                        Notice(text: error)
                    } else {
                        ProgressView().frame(maxWidth: .infinity, minHeight: 200)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 30)
            }
            .background(Color.black)
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await load() }
            .task(id: "\(month)|\(store.epoch)") { all = false; await load() }
            .onChange(of: month) { _, m in  // le mois suivant ou précédent se prépare pendant qu'on lit celui-ci
                Task { try? await store.loadMonth(Self.shift(m, -1)) }
            }
        }
    }

    private var header: some View {
        HStack {
            RoundIcon("chevron.left", label: "Mois précédent") { month = Self.shift(month, -1) }
            Spacer()
            Text(Self.title(month)).font(.system(size: 28, weight: .bold)).contentTransition(.numericText())
            Spacer()
            RoundIcon("chevron.right", label: "Mois suivant") { month = Self.shift(month, 1) }
                .disabled(month >= Store.thisMonth)
                .opacity(month >= Store.thisMonth ? 0.3 : 1)
        }
        .padding(.top, 8)
    }

    private func hero(_ d: Month) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if let e = d.eur {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text(Fmt.num(e)).font(.system(size: 64, weight: .thin)).monospacedDigit()
                    Text("€").font(.title.weight(.light)).foregroundStyle(Look.text2)
                }
                Text(heroLine(d)).font(.subheadline).foregroundStyle(Look.text2)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text(Fmt.num(d.kwh)).font(.system(size: 64, weight: .thin)).monospacedDigit()
                    Text("kWh").font(.title.weight(.light)).foregroundStyle(Look.text2)
                }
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
        HStack(spacing: 0) {
            stat(d.km.map { Fmt.num($0) } ?? "?", "km relevés")
            Divider().overlay(Color.white.opacity(0.08))
            stat(d.kwh_100.map { Fmt.num($0, 1) } ?? "?", "kWh/100 km")
            Divider().overlay(Color.white.opacity(0.08))
            stat(d.eur.map { "\(Fmt.num($0)) €" } ?? "?", "coût connu")
        }
        .fixedSize(horizontal: false, vertical: true)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
    }

    private func stat(_ v: String, _ l: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(v).font(.title2).monospacedDigit()
            Text(l).font(.footnote).foregroundStyle(Look.text3)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
    }

    private func charges(_ d: Month) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            SectionTitle("Recharges", trailing: "vues par la voiture")
            if d.charges.isEmpty {
                Plate { Text("Aucune recharge connue ce mois-ci.").font(.subheadline).foregroundStyle(Look.text2) }
            } else {
                let shown = all ? d.charges : Array(d.charges.prefix(4))
                Rows(items: shown) { c in ChargeRow(c: c) } tap: { _ in }
                if d.charges.count > 4 && !all {
                    Button("Les \(d.charges.count) recharges du mois") { withAnimation { all = true } }
                        .font(.subheadline.weight(.semibold))
                }
            }
        }
    }

    private func temps(_ d: Month) -> some View {
        let maxV = d.by_temperature.map(\.kwh_100).max() ?? 1
        return VStack(alignment: .leading, spacing: 12) {
            SectionTitle("Conso selon la température", trailing: "kWh/100 km")
            Plate {
                ForEach(d.by_temperature, id: \.label) { b in
                    HStack(spacing: 12) {
                        Text(b.label).font(.subheadline).foregroundStyle(Look.text2).frame(width: 86, alignment: .leading)
                        GeometryReader { g in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Look.plate2)
                                Neon(height: 6).frame(width: g.size.width * b.kwh_100 / maxV)
                            }
                        }
                        .frame(height: 6)
                        Text(Fmt.num(b.kwh_100, 1)).font(.subheadline.weight(.semibold)).monospacedDigit().frame(width: 44, alignment: .trailing)
                    }
                }
            }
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
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text(Fmt.short(c.start)).font(.body.weight(.semibold))
                Text(c.station ?? "Borne inconnue").font(.subheadline).foregroundStyle(Look.text2).lineLimit(1)
                Text("\(Fmt.num(c.soc_start)) → \(Fmt.num(c.soc_end)) %" + (c.minutes.map { ", \(Dur.text($0))" } ?? ""))
                    .font(.subheadline).foregroundStyle(Look.text2)
                GeometryReader { g in
                    let a = (c.soc_start ?? 0) / 100, b = (c.soc_end ?? 0) / 100
                    ZStack(alignment: .leading) {
                        Capsule().fill(Look.plate2)
                        // rapide : le trait allumé ; lente : un trait blanc discret
                        Group {
                            if c.fast { Neon(height: 5) } else { Capsule().fill(Color.white.opacity(0.55)) }
                        }
                        .frame(width: max(5, g.size.width * (b - a))).offset(x: g.size.width * a)
                    }
                }
                .frame(height: 5).padding(.top, 4)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 2) {
                Text(c.eur.map { (c.paid ? "" : "≈ ") + Fmt.eur($0) } ?? "\(Fmt.num(c.kwh, 1)) kWh").font(.body.weight(.semibold)).monospacedDigit()
                Text(c.paid ? "payés" : c.eur != nil ? "\(Fmt.num(c.kwh, 1)) kWh" : "").font(.footnote).foregroundStyle(Look.text3)
            }
        }
    }
}

enum Dur {
    static func text(_ m: Double) -> String { m < 60 ? "\(Int(m.rounded())) min" : "\(Int(m) / 60) h \(String(format: "%02d", Int(m.rounded()) % 60))" }
}

struct RoundIcon: View {
    let name: String
    let label: String
    let action: () -> Void
    init(_ name: String, label: String, action: @escaping () -> Void) { self.name = name; self.label = label; self.action = action }
    var body: some View {
        Button(action: action) {
            Image(systemName: name).font(.system(size: 15, weight: .semibold)).frame(width: 42, height: 42)
                .background(.ultraThinMaterial, in: Circle())
        }
        .buttonStyle(Pressable())
        .accessibilityLabel(label)
    }
}
