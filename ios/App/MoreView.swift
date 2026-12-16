import SwiftUI

/// L'onglet Plus, à la manière des Réglages d'iOS : le serveur, les notifications par thème, et ce qui se règle
/// rarement (lieux, tarifs, stationnement, fiche de la voiture), ouvert dans l'appli web.
struct MoreView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @AppStorage("faceid") private var faceID = false
    @AppStorage(Store.badgeKey) private var badge = false
    @AppStorage(Push.liveChargeKey) private var liveCharge = true
    @AppStorage(Push.liveTripKey) private var liveTrip = true
    @State private var settings: ServerSettings?

    static let groups: [(key: String, title: String, icon: String)] = [
        ("batterie", "Batterie et trajets", "battery.75percent"),
        ("charge", "Pendant la charge", "bolt"),
        ("stationnement", "Stationnement", "parkingsign"),
        ("voiture", "Voiture et outil", "bell"),
    ]

    /// Les notifications, déjà chargées à l'ouverture de l'appli (prefetch).
    private var notifs: Binding<[Notif]> {
        Binding(get: { store.notifs ?? [] }, set: { store.notifs = $0 })
    }

    var body: some View {
        NavigationStack {
            // la liste groupée des Réglages d'iOS, telle quelle (refonte du 10/12/2026 : « le standard partout »)
            List {
                Section {
                    Button { store.showSettings = true } label: {
                        LabeledContent {
                            Text(serverLine).lineLimit(1).foregroundStyle(.secondary)
                        } label: {
                            Label("Serveur et clé", systemImage: "server.rack")
                        }
                    }
                    .foregroundStyle(.primary)
                }
                Section {
                    Toggle(isOn: $liveTrip) {
                        Label { Line("Trajet en direct", "En roulant : le %, et l'arrivée ou l'arrêt conseillé") }
                            icon: { Image(systemName: "car.side") }
                    }
                    .onChange(of: liveTrip) { _, _ in Task { await Push.shared.prefsChanged() } }
                    Toggle(isOn: $liveCharge) {
                        Label { Line("Charge en direct", "Le %, l'objectif et l'heure limite") }
                            icon: { Image(systemName: "bolt") }
                    }
                    .onChange(of: liveCharge) { _, _ in Task { await Push.shared.prefsChanged() } }
                    Toggle(isOn: $badge) {
                        Label { Line("Batterie sur l'icône", "Le % dans la pastille de l'appli") }
                            icon: { Image(systemName: "app.badge") }
                    }
                    .onChange(of: badge) { _, on in Task { await store.badgeChanged(on) } }
                    if let st = settings {
                        Toggle(isOn: Binding(get: { st.poll_driving }, set: { v in Task { await setTight(v) } })) {
                            Label {
                                Line("Relevé serré en roulant",
                                     "Toutes les \(Fmt.num(st.poll_minutes["eveillee"] ?? 5)) min voiture éveillée, sinon \(Fmt.num(st.poll_minutes["repos"] ?? 30))")
                            } icon: { Image(systemName: "gauge.with.dots.needle.67percent") }
                        }
                    }
                } header: {
                    Text("Sans ouvrir l'appli")
                } footer: {
                    Text(liveNote)
                }
                Section {
                    if FaceLock.available {
                        Toggle(isOn: $faceID) {
                            Label { Line("Verrouiller avec Face ID", "L'appli lance la clim et fait klaxonner") }
                                icon: { Image(systemName: "faceid") }
                        }
                    }
                    Label { Line("Siri et raccourcis", "« Batterie de la voiture avec Électron libre », la clim, les feux") }
                        icon: { Image(systemName: "mic") }
                } header: {
                    Text("Cet iPhone")
                } footer: {
                    Text((FaceLock.available ? "Pour Face ID, le code de l'iPhone sert de secours. " : "")
                         + "Le Centre de contrôle et le bouton Action proposent aussi la batterie, la clim et les feux.")
                }
                Section("Notifications") {
                    let groups = Self.groups.filter { g in notifs.wrappedValue.contains { $0.group == g.key } }
                    ForEach(groups, id: \.key) { g in
                        NavigationLink {
                            NotifGroupView(title: g.title, notifs: notifs, group: g.key)
                        } label: {
                            LabeledContent {
                                Text(summary(notifs.wrappedValue.filter { $0.group == g.key })).foregroundStyle(.secondary)
                            } label: {
                                Label(g.title, systemImage: g.icon)
                            }
                        }
                    }
                    if groups.isEmpty {
                        Text(error ?? "Chargement des notifications…").foregroundStyle(.secondary)
                    }
                }
                if !Server.isDemo {
                    Section {
                        web("Ma voiture", "car.side", "Teinte, petit nom, immatriculation", "plus")
                        web("Mes tarifs", "eurosign", "Relevés sur les bornes", "plus/tarifs")
                        web("Mes lieux", "mappin", "Les endroits où tu vas souvent", "plus/lieux")
                        web("Abonnement résident", "calendar", "Date de fin, heure du rappel", "plus/stationnement")
                    } header: {
                        Text("Dans l'appli web")
                    } footer: {
                        Text("S'ouvre dans Safari, sur ton serveur. La clé y est demandée une fois.")
                    }
                }
                Section {
                    LabeledContent("Version",
                                   value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?")
                } footer: {
                    Text("Électron libre, un projet du lab cajyl, édité par Cape Pebble. Le serveur reste chez toi.")
                }
            }
            .navigationTitle("Plus")
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))  // allumés : la lumière de l'énergie
            .task(id: store.epoch) { await load() }
            .refreshable { await load() }
        }
    }

    /// Ce qui suit la voiture appli fermée dépend du serveur : avec sa clé d'Apple, tout ; sans, seulement quand
    /// l'iPhone relève (ouverture, et de temps en temps en arrière-plan quand iOS le permet).
    private var liveNote: String {
        if Server.isDemo { return "En démo, rien ne part vers le serveur." }
        guard let p = Push.shared.status else { return "Sur l'écran verrouillé, la Dynamic Island, la montre et CarPlay." }
        return p.ready
            ? "Ton serveur les tient à jour, appli fermée. Le serveur relève la voiture plus souvent quand elle est éveillée."
            : "Ils se mettent à jour quand l'appli relève. Appli fermée, il faut la clé d'Apple sur ton serveur (voir le guide)."
    }

    private func setTight(_ on: Bool) async {
        do { settings = try await API().settings(pollDriving: on) } catch { store.toast = error.localizedDescription }
    }

    private var serverLine: String {
        if Server.isDemo { return "Mode démo, données d'exemple" }
        let host = URL(string: Server.url)?.host() ?? Server.url
        return (store.error == nil && store.glance != nil ? "Connecté, " : "") + host
    }

    private func summary(_ items: [Notif]) -> String {
        let on = items.filter(\.on).count
        return on == items.count ? "Toutes activées" : on == 0 ? "Toutes coupées" : "\(on) sur \(items.count) activées"
    }

    private func web(_ title: String, _ icon: String, _ sub: String, _ path: String) -> some View {
        Link(destination: URL(string: Server.url.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/#/" + path) ?? URL(string: "about:blank")!) {
            LabeledContent {
                Image(systemName: "arrow.up.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
            } label: {
                Label { Line(title, sub) } icon: { Image(systemName: icon) }
            }
        }
        .foregroundStyle(.primary)
    }

    private func load() async {
        guard store.configured else { return }
        do { try await store.loadNotifs(); error = nil } catch { if store.notifs == nil { self.error = error.localizedDescription } }
        settings = try? await API().settings()
        if !Server.isDemo { Push.shared.status = try? await API().pushStatus() }
    }
}

/// Un titre et sa précision, comme les réglages d'iOS (le sous-titre en gris, plus petit).
private struct Line: View {
    let title: String
    let sub: String
    init(_ title: String, _ sub: String) { self.title = title; self.sub = sub }
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
            Text(sub).font(.footnote).foregroundStyle(.secondary)
        }
    }
}

/// Les notifications d'un thème, chacune avec son interrupteur.
struct NotifGroupView: View {
    let title: String
    @Binding var notifs: [Notif]
    let group: String
    @State private var error: String?

    var body: some View {
        List {
            Section {
                ForEach(notifs.filter { $0.group == group }) { n in
                    Toggle(isOn: Binding(get: { n.on }, set: { v in Task { await set(n.kind, v) } })) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(n.title)
                            Text(n.help).font(.footnote).foregroundStyle(Look.text2)
                        }
                    }
                }
            } footer: {
                Text(error ?? "Ce que tu veux recevoir, et quand. Tout le reste se tait. Les rappels que tu demandes toi-même partent toujours.")
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
        .sensoryFeedback(.selection, trigger: notifs)
    }

    private func set(_ kind: String, _ on: Bool) async {
        if let i = notifs.firstIndex(where: { $0.kind == kind }) { notifs[i].on = on }  // tout de suite à l'écran
        do { notifs = try await API().setNotification(kind, on); error = nil } catch {
            if let i = notifs.firstIndex(where: { $0.kind == kind }) { notifs[i].on = !on }
            self.error = error.localizedDescription
        }
    }
}
