import SwiftUI

/// Les cinq onglets, comme l'appli web : un sujet par onglet, le reste dans Plus (découpage du 7/12/2026).
enum AppTab: String {
    case voiture, bornes, trajets, bilan, plus
}

struct RootView: View {
    @Environment(Store.self) private var store
    @SceneStorage("onglet") private var tab: AppTab = .voiture
    @State private var showCharge = false

    var body: some View {
        @Bindable var store = store
        tabs
            .onChange(of: store.goTo) { _, t in  // une ligne du tableau de bord ouvre son onglet
                if let t { tab = t; store.goTo = nil }
            }
            #if DEBUG
            // captures du simulateur : `simctl launch … -ouvrirOnglet bilan` ouvre directement un onglet
            .onAppear {
                if let t = UserDefaults.standard.string(forKey: "ouvrirOnglet").flatMap(AppTab.init(rawValue:)) { tab = t }
            }
            #endif
            .overlay(alignment: .top) { Toast() }
            .sheet(isPresented: $showCharge) {
                ChargeSheet().environment(store)
                    .presentationDetents([.medium, .large])
            }
            .sheet(isPresented: $store.showSettings) { SettingsView().environment(store) }
            // le bouton d'une notification : le stationnement ou un rappel s'ouvrent par-dessus l'onglet du moment
            .sheet(item: $store.link) { l in
                switch l {
                case .reminder(let key): ReminderSheet(key: key).presentationDetents([.medium, .large])
                default:
                    NavigationStack {
                        ParkingPage().toolbar {
                            ToolbarItem(placement: .confirmationAction) { Button("Fermer") { store.link = nil } }
                        }
                    }
                    .environment(store)
                }
            }
            .confirmationDialog(pairTitle, isPresented: Binding(get: { store.pendingPair != nil && !store.locked },
                                                                set: { if !$0 { store.pendingPair = nil } }),
                                titleVisibility: .visible) {
                if let link = store.pendingPair {
                    Button("Relier cet iPhone") { Task { await store.pair(link) } }
                }
                Button("Annuler", role: .cancel) { store.pendingPair = nil }
            } message: {
                Text(pairMessage)
            }
    }

    private var pairTitle: String {
        "Relier cet iPhone à " + (URL(string: store.pendingPair?.server ?? "")?.host() ?? "ce serveur") + " ?"
    }

    private var pairMessage: String {
        let current = URL(string: Server.url)?.host()
        if !Server.isDemo, let current, store.configured, current != URL(string: store.pendingPair?.server ?? "")?.host() {
            return "Il remplacera ton serveur actuel (\(current)). Ne relie que ton propre serveur."
        }
        return "Ne relie que ton propre serveur : il recevra les commandes de cet iPhone."
    }

    /// Pendant une charge, un bandeau au-dessus des onglets la suit partout, sauf sur Voiture qui la montre déjà.
    private var band: Bool { store.inCharge && tab != .voiture }

    @ViewBuilder private var tabs: some View {
        let view = TabView(selection: $tab) {
            Tab("Voiture", systemImage: "car.side", value: AppTab.voiture) { HomeView() }
            Tab("Bornes", systemImage: "ev.charger", value: AppTab.bornes) { ChargersView() }
            Tab("Trajets", systemImage: "point.topleft.down.to.point.bottomright.curvepath", value: AppTab.trajets) { TripsView() }
            Tab("Bilan", systemImage: "chart.bar", value: AppTab.bilan) { BilanView() }
            Tab("Plus", systemImage: "ellipsis", value: AppTab.plus) { MoreView() }
        }
        if #available(iOS 26.1, *) {
            view
                .tabBarMinimizeBehavior(.never)  // toujours là : l'onglet Voiture tient sur un écran (10/12/2026)
                .tabViewBottomAccessory(isEnabled: band) { ChargeBand { showCharge = true } }
        } else {
            // avant iOS 26.1 : le même bandeau, posé au-dessus de la barre d'onglets
            view.overlay(alignment: .bottom) {
                if band {
                    ChargeBand { showCharge = true }
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .background(.ultraThinMaterial, in: Capsule())
                        .padding(.horizontal, 16).padding(.bottom, 58)
                }
            }
        }
    }
}

/// Le bandeau de charge : le %, l'objectif et l'heure, la puissance. Un appui ouvre le détail.
struct ChargeBand: View {
    @Environment(Store.self) private var store
    let open: () -> Void

    var body: some View {
        if let g = store.glance {
            let c = g.charge
            Button(action: open) {
                HStack(spacing: 12) {
                    Image(systemName: "bolt.fill")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(.white)
                        .frame(width: 30, height: 30)
                        .background {
                            if g.car.charging == true { NeonDisc() } else { Circle().fill(Look.plate2) }
                        }
                    VStack(alignment: .leading, spacing: 1) {
                        Text("\(Fmt.num(g.car.soc)) %").font(.subheadline.weight(.semibold)).monospacedDigit()
                        Text(Status.line(g).0).font(.caption).foregroundStyle(Look.text2).lineLimit(1)
                    }
                    Spacer(minLength: 4)
                    if g.car.charging == true, let p = g.car.power_kw {
                        Text("\(Fmt.num(p, p < 10 ? 1 : 0)) kW").font(.callout.weight(.medium)).monospacedDigit()
                    } else if let t = c?.target_pct {
                        Text("\(t) %").font(.callout).foregroundStyle(Look.text2)
                    }
                }
                .padding(.horizontal, 6)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Charge en cours, \(Fmt.num(g.car.soc)) %. Ouvrir le détail.")
        }
    }
}

/// Le détail de la charge en cours, ouvert depuis le bandeau.
struct ChargeSheet: View {
    @Environment(Store.self) private var store

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if let g = store.glance, let c = g.charge {
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            DisplayNumber(value: Fmt.num(g.car.soc), unit: "%")
                            Spacer()
                            if let p = g.car.power_kw, g.car.charging == true {
                                Text("\(Fmt.num(p, p < 10 ? 1 : 0)) kW").font(.title2.weight(.light)).monospacedDigit()
                            }
                        }
                        LightLine(soc: g.car.soc, height: 5)
                        ChargeCard(c: c, soc: g.car.soc, power: nil)
                        UnplugReminder(c: c)
                        ChargeCurveCard()
                    } else {
                        Text("Pas de charge en cours.").foregroundStyle(Look.text2)
                    }
                }
                .padding(20)
            }
            .navigationTitle(store.glance?.car.charging == true ? "Charge en cours" : "Branchée")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}
