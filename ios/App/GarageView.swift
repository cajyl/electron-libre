import SwiftUI

/// Le garage (23/12/2026, demande d'Augustin : « un premier écran, l'équivalent du widget, et ensuite tout le reste de
/// l'application est mono voiture ») : toutes les voitures du serveur d'un coup d'œil, un toucher ouvre la sienne.
struct GarageView: View {
    @Environment(Store.self) private var store

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    ForEach(store.cars) { c in
                        Button { store.goTo = .voiture; store.show(c.id) } label: { GarageCard(c: c) }
                            .buttonStyle(Pressable())
                    }
                    if let e = store.error { Notice(text: e) }
                }
                .padding(.horizontal, Look.margin).padding(.top, 8).padding(.bottom, 40)
            }
            .scrollIndicators(.hidden)
            .background(Showroom())
            .navigationTitle("Garage")
            .toolbarTitleDisplayMode(.inlineLarge)
            .refreshable { try? await store.loadCars() }
            .task {
                while !Task.isCancelled {
                    try? await store.loadCars()
                    try? await Task.sleep(for: .seconds(60))
                }
            }
        }
    }
}

private struct GarageCard: View {
    @Environment(Store.self) private var store
    let c: GarageCar
    @Environment(\.dynamicTypeSize) private var type
    @ScaledMetric(relativeTo: .title3) private var digits: CGFloat = 38

    /// En très gros caractères, l'un sous l'autre : côte à côte, le nom de la voiture et son état étaient coupés.
    private func pair(_ spacing: CGFloat) -> AnyLayout {
        type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: spacing)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
    }

    var body: some View {
        let big = type.isAccessibilitySize, head = pair(4), figures = pair(0)
        let g = c.glance, now = store.now, phase = g.phase(at: now), line = Self.line(g, at: now)
        let brief = g.phrase(at: now, loading: store.error == nil), seen = Self.seen(g, at: now)
        VStack(alignment: .leading, spacing: 10) {
            head {
                Text(c.name).font(.title3.weight(.semibold)).lineLimit(big ? nil : 1)
                if !big { Spacer(minLength: 12) }
                HStack(spacing: 5) {
                    if let phase { Image(systemName: phase.symbol).foregroundStyle(phase.light) }
                    Text(line).foregroundStyle(phase == .stopped ? Look.red : Look.text2)
                }
                .font(.subheadline).lineLimit(big ? nil : 1)
            }
            CarPicture(car: c.id, soc: g.car.soc, limit: g.limit_pct, charging: g.charging)
                .padding(.horizontal, 22)
            figures {
                HStack(alignment: .firstTextBaseline, spacing: 2) {
                    Text(Fmt.num(g.car.soc)).font(.system(size: digits, weight: .light)).monospacedDigit()
                    Text("%").font(.title3).foregroundStyle(Look.text2)
                }
                if !big { Spacer() }
                if let r = g.car.range_km { Text("\(Fmt.num(r)) km").font(.title3).monospacedDigit().foregroundStyle(Look.text2) }
            }
            LightLine(soc: g.car.soc, height: 6, charging: g.charging)
            if g.car.soc != nil {
                VStack(alignment: .leading, spacing: 2) {
                    Text(brief.title.unbreakable).font(.subheadline).foregroundStyle(Look.tone(brief.tone))
                    if let seen { Text(seen).font(.footnote).foregroundStyle(Look.text2) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(18)
        .background(Look.card, in: RoundedRectangle(cornerRadius: 28, style: .continuous))
        .contentShape(RoundedRectangle(cornerRadius: 28, style: .continuous))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(said(line, brief.title, seen))
        .accessibilityAddTraits(.isButton)
    }

    private func said(_ line: String, _ title: String, _ seen: String?) -> String {
        let soc = c.glance.car.soc.map { "\(Fmt.num($0)) %" } ?? "batterie inconnue"
        return "\(c.name), \(soc). \(line). \(title)" + (seen.map { " \($0)." } ?? "")
    }

    /// Où elle en est, en deux mots : le reste est dans la phrase du bas.
    static func line(_ g: Glance, full: Bool = false, at now: Date = .now) -> String {
        if g.car.soc == nil { return "Pas encore de relevé" }
        if g.phase(at: now) == .charging, let v = g.charge?.speedText { return full ? "En charge, " + v.lowercasedFirst : v }
        if let p = g.phase(at: now) { return p.title }
        return g.car.place?.capitalizedFirstLetter ?? "Garée"
    }

    /// Une voiture qui dort depuis hier et une qu'on vient de relever se ressemblaient (24/12/2026).
    static func seen(_ g: Glance, at now: Date) -> String? {
        g.aged(g.car.age_min, at: now).map { $0 < 2 ? "Relevée à l'instant" : "Relevée il y a \(Age.text($0))" }
    }
}

/// Changer de voiture d'où que l'on soit, sans quitter l'onglet ; ou revenir au garage.
struct CarMenu<L: View>: View {
    @Environment(Store.self) private var store
    @ViewBuilder let label: L

    var body: some View {
        Menu {
            Picker("Voiture", selection: Binding(get: { store.car }, set: { store.show($0) })) {
                ForEach(store.cars) { c in
                    Text(c.name + (c.glance.car.soc.map { ", \(Fmt.num($0)) %" } ?? "")).tag(c.id)
                }
            }
            .pickerStyle(.inline).labelsHidden()
            Button("Toutes les voitures", systemImage: "square.grid.2x2") { store.garage = true }
        } label: { label }
        .accessibilityLabel("Voiture affichée : \(store.name). Changer de voiture")
    }
}

/// Le même, dans la barre de navigation ; rien avec une seule voiture.
struct CarMenuItem: ToolbarContent {
    let store: Store

    var body: some ToolbarContent {
        if store.several {
            ToolbarItem(placement: .topBarTrailing) { CarMenu { Image(systemName: "car.2") } }
            ToolbarSpacer(.fixed, placement: .topBarTrailing)
        }
    }
}

/// Plus, Voitures suivies : laquelle est la mienne sur cet iPhone, et les messages des autres.
struct CarsPage: View {
    @Environment(Store.self) private var store
    @AppStorage(Push.othersKey) private var others = true
    @State private var busy = false

    var body: some View {
        List {
            Section {
                ForEach(store.cars) { c in
                    Button { Task { busy = true; await store.follow(c.id); busy = false } } label: {
                        HStack {
                            TwoLines(c.name, GarageCard.line(c.glance, full: true))
                            Spacer()
                            if let s = c.glance.car.soc { Text("\(Fmt.num(s)) %").monospacedDigit().foregroundStyle(.secondary) }
                            Image(systemName: "checkmark").font(.body.weight(.semibold)).opacity(c.id == store.mine ? 1 : 0)
                        }
                        .contentShape(Rectangle())
                    }
                    .foregroundStyle(.primary)
                    .accessibilityAddTraits(c.id == store.mine ? .isSelected : [])
                }
                .disabled(busy || !store.several)
            } header: { if store.several { Text("Ma voiture sur cet iPhone") } } footer: {
                if store.several { Text("Les widgets, l'activité en direct, les alarmes, Siri et la montre suivent celle qui est cochée.") }
            }
            if store.several {
                Section {
                    Toggle(isOn: $others) { TwoLines("Messages des autres voitures", "Chaque message commence par le nom de la voiture") }
                        .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
                        .onChange(of: others) { _, _ in Task { await Push.shared.sync() } }
                }
            }
            Section {} footer: {
                Text("Une voiture s'ajoute ou se retire dans l'appli web de ton serveur, sur le navigateur principal : Plus, Voitures suivies. Tous les appareils reliés la voient et la commandent.")
            }
        }
        .navigationTitle("Voitures suivies")
        .navigationBarTitleDisplayMode(.inline)
        .task { try? await store.loadCars() }
        .refreshable { try? await store.loadCars() }
    }
}
