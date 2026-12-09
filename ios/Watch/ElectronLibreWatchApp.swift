import SwiftUI

@main
struct ElectronLibreWatchApp: App {
    @State private var store = WatchStore()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            WatchHome()
                .environment(store)
                .tint(.white)  // titre et boutons blancs ; le bleu ne dit que l'énergie (batterie, charge, clim en marche)
                .task { store.start() }
                .onChange(of: phase) { _, p in
                    if p == .active { store.refresh() }
                }
        }
    }
}

/// La montre : le %, la ligne de lumière, ce qui compte maintenant, clim et limite au poignet.
struct WatchHome: View {
    @Environment(WatchStore.self) private var store
    @State private var askClimate = false
    @State private var askFind = false

    var body: some View {
        NavigationStack {
            Group {
                if let g = store.glance {
                    content(g)
                } else {
                    empty
                }
            }
            .containerBackground(LinearGradient(colors: [Look.charge.opacity(0.28), .black],
                                                startPoint: .top, endPoint: .center), for: .navigation)
        }
        .overlay(alignment: .bottom) {
            if let t = store.toast {
                Text(t).font(.footnote).padding(.horizontal, 10).padding(.vertical, 6)
                    .background(.thinMaterial, in: Capsule())
                    .task(id: t) {
                        try? await Task.sleep(for: .seconds(3))
                        store.toast = nil
                    }
            }
        }
    }

    private func content(_ g: Glance) -> some View {
        let (line, color) = Status.line(g)
        return ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 2) {
                    Text(Fmt.num(g.car.soc)).font(.system(size: 50, weight: .thin)).monospacedDigit()
                    Text("%").font(.title3.weight(.light)).foregroundStyle(Look.text2)
                    Spacer()
                    if g.car.charging == true {
                        Image(systemName: "bolt.fill").foregroundStyle(Look.charge).glow()
                    }
                }
                LightLine(soc: g.car.soc, height: 4)
                Text("\(Fmt.num(g.car.range_km)) km").font(.headline).monospacedDigit()
                Text(line).font(.footnote).foregroundStyle(color).glow(color, radius: 5, on: color == Look.charge)
                if let c = g.charge, g.car.charging == true, let p = g.car.power_kw {
                    Text("\(Fmt.num(p, 1)) kW\(c.station.map { ", " + $0 } ?? "")")
                        .font(.footnote).foregroundStyle(Look.text2).lineLimit(2)
                }
                HStack(spacing: 8) {
                    // la clim ne part jamais d'un seul toucher : on confirme (ou on l'arrête si elle tourne)
                    Button { askClimate = true } label: {
                        Pill(title: g.car.climateTitle, systemImage: g.car.climateOn ? "fan.fill" : "fan")
                    }
                    .tint(g.car.climateOn ? Look.charge : nil)
                    .confirmationDialog(g.car.climateStoppable ? "La clim" : "Lancer la clim ?", isPresented: $askClimate) {
                        if g.car.climateStoppable {
                            Button(g.car.hvac_state == "stopping" ? "Renvoyer l'arrêt" : "Arrêter la clim", role: .destructive) { store.stopClimate() }
                        } else {
                            Button("Lancer la clim") { store.startClimate() }
                        }
                        Button("Annuler", role: .cancel) {}
                    } message: {
                        Text(g.car.climateStoppable ? (g.car.hvac_label ?? "").capitalizedFirstLetter
                             : "Elle chauffe ou refroidit l'habitacle à la température réglée sur le serveur.")
                    }
                    NavigationLink {
                        LimitPicker(current: g.limit_pct)
                    } label: {
                        Pill(title: "Limite \(g.limit_pct.map { "\($0)" } ?? "?") %", systemImage: "battery.75percent")
                    }
                }
                .disabled(store.busy)
                .padding(.top, 4)
                Button { askFind = true } label: {
                    Label("Retrouver", systemImage: "headlight.high.beam").frame(maxWidth: .infinity)
                }
                .disabled(store.busy)
                .confirmationDialog("Retrouver la voiture", isPresented: $askFind) {
                    Button("Faire clignoter les feux") { store.findCar(horn: false) }
                    Button("Klaxonner") { store.findCar(horn: true) }
                    Button("Annuler", role: .cancel) {}
                }
                if store.demo {
                    Text("Données d'exemple").font(.caption2).foregroundStyle(Look.text3)
                } else if let a = g.car.age_min {
                    Text(a < 2 ? "Relevé à l'instant" : "Relevé il y a \(Self.age(a))")
                        .font(.caption2).foregroundStyle(Look.text3)
                }
            }
        }
        .navigationTitle(g.name.count > 12 ? "Électron" : g.name)
    }

    private var empty: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                Image(systemName: "bolt.car").font(.title2).foregroundStyle(Look.charge).glow()
                Text("Ouvre Électron sur l'iPhone : la montre reçoit la voiture par lui.")
                    .font(.footnote)
                Button("Voir un exemple") { store.showDemo() }
            }
        }
        .navigationTitle("Électron")
    }

    static func age(_ minutes: Double) -> String {
        if minutes < 60 { return "\(Int(minutes)) min" }
        let h = Int(minutes / 60)
        return h < 48 ? "\(h) h" : "\(h / 24) jours"
    }
}

/// Une commande : l'icône et, dessous, ce qu'elle fait ou son réglage.
private struct Pill: View {
    let title: String
    let systemImage: String
    var body: some View {
        VStack(spacing: 2) {
            Image(systemName: systemImage).font(.title3)
            Text(title).font(.caption2).lineLimit(1).minimumScaleFactor(0.8)
        }
        .frame(maxWidth: .infinity)
    }
}

/// La limite de charge, au poignet.
private struct LimitPicker: View {
    @Environment(WatchStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    let current: Int?

    var body: some View {
        List {
            ForEach([80, 90, 100], id: \.self) { p in
                Button {
                    store.setLimit(p)
                    dismiss()
                } label: {
                    HStack {
                        Text("\(p) %").monospacedDigit()
                        Spacer()
                        if p == current { Image(systemName: "checkmark").foregroundStyle(Look.charge).glow() }
                    }
                }
            }
        }
        .navigationTitle("Limite")
    }
}
