import SwiftUI

/// Les cinq onglets, comme l'appli web : un sujet par onglet, le reste dans Plus (découpage du 7/12/2026).
enum AppTab: String {
    case voiture, bornes, trajets, bilan, plus

    /// L'onglet d'ouverture. Captures du simulateur : `simctl launch … -ouvrirOnglet bilan` l'ouvre dès la première image,
    /// comme iOS quand il rouvre l'appli sur l'onglet d'avant.
    static var first: AppTab {
        #if DEBUG
        if let t = UserDefaults.standard.string(forKey: "ouvrirOnglet").flatMap(AppTab.init(rawValue:)) { return t }
        #endif
        return .voiture
    }
}

struct RootView: View {
    @Environment(Store.self) private var store
    @SceneStorage("onglet") private var tab: AppTab = .first
    @State private var showCharge = false

    var body: some View {
        @Bindable var store = store
        ZStack {
            // à plusieurs voitures, le garage d'abord ; les onglets ne gardent rien d'une voiture à l'autre (`id`)
            if store.garage { GarageView().transition(.opacity) } else { tabs.transition(.opacity) }
        }
        .animation(.snappy, value: store.garage)
            .onChange(of: store.goTo, initial: true) { _, t in  // une ligne du tableau de bord, ou un message touché appli fermée
                if let t { tab = t; store.goTo = nil }
            }
            #if DEBUG
            // captures du simulateur : `simctl launch … -ouvrirOnglet bilan` ouvre directement un onglet
            .onAppear {
                if let t = UserDefaults.standard.string(forKey: "ouvrirOnglet").flatMap(AppTab.init(rawValue:)) { tab = t }
            }
            #endif
            .onChange(of: store.toast, initial: true) { _, t in ToastWindow.shared.show(t) }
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
        let current = URL(string: Server.linkedURL)?.host()
        if let current, store.configured, current != URL(string: store.pendingPair?.server ?? "")?.host() {
            return "Il remplacera ton serveur actuel (\(current)). Ne relie que ton propre serveur."
        }
        return "Ne relie que ton propre serveur : il recevra les commandes de cet iPhone."
    }

    /// Pendant une charge, un bandeau au-dessus des onglets la suit partout, sauf sur Voiture qui la montre déjà.
    private var band: Bool { store.inCharge && tab != .voiture }

    @ViewBuilder private var tabs: some View {
        let view = TabView(selection: $tab) {
            Tab("Voiture", systemImage: "car.side", value: AppTab.voiture) { HomeView().id(store.screen) }
            Tab("Bornes", systemImage: "ev.charger", value: AppTab.bornes) { ChargersView().id(store.screen) }
            Tab("Trajets", systemImage: "point.topleft.down.to.point.bottomright.curvepath", value: AppTab.trajets) { TripsView().id(store.car) }
            Tab("Bilan", systemImage: "chart.bar", value: AppTab.bilan) { BilanView().id(store.screen) }
            Tab("Plus", systemImage: "ellipsis", value: AppTab.plus) { MoreView().id(store.car) }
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
            let c = g.charge, phase = g.phase(at: store.now) ?? .plugged
            Button(action: open) {
                HStack(spacing: 12) {
                    Image(systemName: phase.symbol)
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(phase == .charging ? .white : phase.color)
                        .frame(width: 30, height: 30)
                        .background {
                            if phase == .charging { NeonDisc() } else { Circle().fill(Look.plate2) }
                        }
                    VStack(alignment: .leading, spacing: 1) {
                        Text("\(Fmt.num(g.car.soc)) %").font(.subheadline.weight(.semibold)).monospacedDigit()
                        Text(Status.line(g, at: store.now).0).font(.caption).foregroundStyle(Look.text2).lineLimit(1)
                    }
                    Spacer(minLength: 4)
                    if phase == .silent {
                        EmptyView()  // la vitesse d'avant n'est plus une vitesse
                    } else if let v = c?.speedText ?? (phase == .charging ? g.car.power_kw.map(Glance.Charge.kw) : nil) {
                        Text(v).font(.callout.weight(.medium)).monospacedDigit()
                            .foregroundStyle(c?.stuck == true || c?.speed_tone == "bad" ? Look.red : .primary)
                    } else if let t = c?.target_pct {
                        Text("\(t) %").font(.callout).foregroundStyle(Look.text2)
                    }
                }
                .padding(.horizontal, 6)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(phase.title), \(Fmt.num(g.car.soc)) %. Ouvrir le détail.")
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
                        let phase = g.phase(at: store.now)
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            DisplayNumber(value: Fmt.num(g.car.soc), unit: "%")
                            Spacer()
                            if phase != .silent, let v = c.speedText ?? (phase == .charging ? g.car.power_kw.map(Glance.Charge.kw) : nil) {
                                VStack(alignment: .trailing, spacing: 2) {
                                    Text(v).font(.title2.weight(.light)).monospacedDigit()
                                        .foregroundStyle(c.stuck || c.speed_tone == "bad" ? Look.red : .primary)
                                    if let n = c.speedNote { Text(n).font(.footnote).foregroundStyle(Look.text2).multilineTextAlignment(.trailing) }
                                }
                            } else if let phase {
                                Image(systemName: phase.symbol).font(.title2).foregroundStyle(phase.light)
                            }
                        }
                        if let d = Fmt.date(c.seen) {
                            Text("Dernière nouvelle de la voiture \(Fmt.moment(d, at: store.now))").font(.footnote).foregroundStyle(Look.text2)
                        }
                        LightLine(soc: g.car.soc, height: 5, charging: phase == .charging)
                        ChargeCard(c: c, soc: g.car.soc, power: nil)
                        UnplugReminder(c: c)
                        ChargeCurveCard()
                    } else {
                        Text("Pas de charge en cours.").foregroundStyle(Look.text2)
                    }
                }
                .padding(20)
            }
            .navigationTitle(store.glance?.phase().map { $0 == .charging ? "Charge en cours" : $0.title } ?? "Branchée")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}
