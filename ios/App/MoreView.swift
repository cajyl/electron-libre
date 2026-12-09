import SwiftUI

/// L'onglet Plus, à la manière des Réglages d'iOS : le serveur, les notifications par thème, et ce qui se règle
/// rarement (lieux, tarifs, stationnement, fiche de la voiture), ouvert dans l'appli web.
struct MoreView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @AppStorage("faceid") private var faceID = false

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
            List {
                Section {
                    Button { store.showSettings = true } label: {
                        Row(icon: "server.rack", title: "Serveur et clé", sub: serverLine)
                    }
                }
                if FaceLock.available {
                    Section {
                        Toggle(isOn: $faceID) {
                            Row(icon: "faceid", title: "Verrouiller avec Face ID", sub: "À chaque ouverture : l'appli lance la clim et fait klaxonner")
                        }
                        .tint(Look.charge)
                    } footer: {
                        Text("Le code de l'iPhone sert de secours.")
                    }
                }
                Section("Notifications") {
                    ForEach(Self.groups, id: \.key) { g in
                        let items = notifs.wrappedValue.filter { $0.group == g.key }
                        if !items.isEmpty {
                            NavigationLink {
                                NotifGroupView(title: g.title, notifs: notifs, group: g.key)
                            } label: {
                                Row(icon: g.icon, title: g.title, sub: summary(items))
                            }
                        }
                    }
                    if let error { Notice(text: error) }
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
                    LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?")
                } footer: {
                    Text("Électron libre, un projet du lab cajyl, édité par Cape Pebble. Le serveur reste chez toi.")
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.black)
            .navigationTitle("Plus")
            .task(id: store.epoch) { await load() }
            .refreshable { await load() }
        }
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
            HStack {
                Row(icon: icon, title: title, sub: sub)
                Spacer(minLength: 8)
                Image(systemName: "arrow.up.right").font(.footnote).foregroundStyle(Look.text3)
            }
        }
    }

    private func load() async {
        guard store.configured else { return }
        do { try await store.loadNotifs(); error = nil } catch { if store.notifs == nil { self.error = error.localizedDescription } }
    }
}

/// Une ligne de réglage : l'icône blanche dans un rond cerné d'un filet, sans vignette de couleur (comme Coulée).
private struct Row: View {
    let icon: String
    let title: String
    var sub: String?

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: icon).font(.system(size: 14, weight: .regular)).foregroundStyle(.white)
                .frame(width: 32, height: 32)
                .overlay(Circle().strokeBorder(Look.hairline, lineWidth: 1))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).foregroundStyle(.white)
                if let sub { Text(sub).font(.footnote).foregroundStyle(Look.text2).lineLimit(1) }
            }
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
                    .tint(Look.charge)
                }
            } footer: {
                Text(error ?? "Ce que tu veux recevoir, et quand. Tout le reste se tait. Les rappels que tu demandes toi-même partent toujours.")
                    .foregroundStyle(error == nil ? Look.text3 : .white)
            }
        }
        .scrollContentBackground(.hidden)
        .background(Color.black)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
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
