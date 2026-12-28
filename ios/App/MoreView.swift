import SwiftUI

/// L'onglet Plus, à la manière des Réglages d'iOS : le serveur, la voiture et ses lieux, les notifications par thème.
/// Tout se règle ici depuis le 22/12/2026 ; seuls les appareils reliés restent dans l'appli web, exprès.
struct MoreView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @AppStorage("faceid") private var faceID = false
    @AppStorage(Store.badgeKey) private var badge = false
    @AppStorage(Push.liveChargeKey) private var liveCharge = true
    @AppStorage(Push.liveTripKey) private var liveTrip = true
    @AppStorage(Push.alertsKey) private var alerts = true
    /// iOS affiche-t-il les messages de l'appli ? Refusé une fois, seul l'écran Réglages peut le rendre.
    @State private var allowed = true
    @Environment(\.openURL) private var openURL
    @Environment(\.dynamicTypeSize) private var type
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
                            Text(serverLine).lineLimit(type.isAccessibilitySize ? nil : 1).foregroundStyle(.secondary)
                        } label: {
                            Label("Serveur et clé", systemImage: "server.rack")
                        }
                    }
                    .foregroundStyle(.primary)
                    if Server.isDemo {
                        Button { Task { await store.leaveDemo() } } label: {
                            Label(Server.aside == nil ? "Quitter la démo" : "Quitter la démo, revenir à mon serveur", systemImage: "arrow.uturn.backward")
                        }
                        .foregroundStyle(.primary)
                    }
                }
                Section {
                    NavigationLink { CarPage() } label: { Label(store.several ? "Cette voiture" : "Ma voiture", systemImage: "car.side") }
                    if !store.cars.isEmpty {
                        NavigationLink { CarsPage() } label: {
                            LabeledContent { if store.several { Text("\(store.cars.count)").foregroundStyle(.secondary) } } label: { Label("Voitures suivies", systemImage: "car.2") }
                        }
                    }
                    NavigationLink { PlacesPage() } label: { Label("Mes lieux", systemImage: "mappin") }
                    NavigationLink { TariffsPage() } label: { Label("Mes tarifs", systemImage: "eurosign") }
                    if let p = settings?.prices {
                        Toggle(isOn: Binding(get: { p.ht }, set: { v in Task { await setHT(v) } })) {
                            Label { Line("Prix hors taxe", "Pour une société qui récupère la TVA. Ce que tu saisis reste TTC.") }
                                icon: { Image(systemName: "percent") }
                        }
                    }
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
                Section {
                    let groups = Self.groups.filter { g in notifs.wrappedValue.contains { $0.group == g.key } }
                    ForEach(groups, id: \.key) { g in
                        NavigationLink {
                            // le stationnement a sa page : l'abonnement et son rappel ensemble
                            if g.key == "stationnement" { ParkingPage() } else {
                                NotifGroupView(title: g.title, notifs: notifs, group: g.key)
                            }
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
                    if Push.shared.status?.ready == true {
                        Toggle(isOn: Binding(get: { alerts && allowed }, set: { v in Task { await setAlerts(v) } })) {
                            Label { Line("Notifications de l'appli", "Avec leurs boutons, sans passer par l'appli ntfy") }
                                icon: { Image(systemName: "bell.badge") }
                        }
                    }
                    if settings?.evening_time != nil, Server.isDemo || Push.shared.status?.ready == true {
                        ChargeAlarmToggle(settings: $settings)
                    }
                    UnplugAlarmToggle()
                    if let on = settings?.app_links, !(alerts && allowed && Push.shared.status?.ready == true) {
                        Toggle(isOn: Binding(get: { on }, set: { v in Task { await setLinks(v) } })) {
                            Label { Line("Ouvrir les rappels dans l'appli", "Sinon, leurs boutons ouvrent la page web") }
                                icon: { Image(systemName: "arrow.up.forward.app") }
                        }
                    }
                } header: { Text("Notifications") }
                Section {
                    NavigationLink { SourcesPage() } label: {
                        Label { Line("Sources et licences", "D'où viennent les bornes, les prix, la météo et la carte") }
                            icon: { Image(systemName: "text.book.closed") }
                    }
                    LabeledContent {
                        Text(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?")
                    } label: { Label("Version", systemImage: "info.circle") }
                } footer: {
                    Text("Électron libre, un projet du lab cajyl, édité par Cape Pebble. Le serveur reste chez toi.")
                }
            }
            .navigationTitle("Plus")
            .navigationSubtitle(store.subtitle)
            .toolbar { CarMenuItem(store: store) }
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
        do { settings = try await API().settings(pollDriving: on) } catch { store.toast = error.shown }
    }

    private func setHT(_ on: Bool) async {
        settings?.prices?.ht = on
        do {
            settings = try await API().settings(pricesHT: on)
            if Prices.keep(settings?.prices) { store.pricesChanged() }
            await store.refresh()
        } catch { settings?.prices?.ht = !on; store.toast = error.shown }
    }

    private func setAlerts(_ on: Bool) async {
        alerts = on
        guard on else { await Push.shared.sync(); return }
        allowed = await Push.shared.askAlerts()
        if !allowed, let u = URL(string: UIApplication.openNotificationSettingsURLString) { openURL(u) }
    }

    private func setLinks(_ on: Bool) async {
        let old = settings?.app_links
        settings?.app_links = on
        do { settings = try await API().settings(appLinks: on) } catch { settings?.app_links = old; store.toast = error.shown }
    }

    private var serverLine: String {
        if Server.isDemo { return "Mode démo" }
        let host = URL(string: Server.url)?.host() ?? Server.url
        return (store.error == nil && store.glance != nil ? "Connecté, " : "") + host
    }

    private func summary(_ items: [Notif]) -> String {
        let on = items.filter(\.on).count
        if items.count == 1 { return on == 1 ? "Activé" : "Coupé" }
        return on == items.count ? "Toutes activées" : on == 0 ? "Toutes coupées" : "\(on) sur \(items.count) activées"
    }

    private func load() async {
        guard store.configured else { return }
        do { try await store.loadNotifs(); error = nil } catch { if store.notifs == nil { self.error = error.shown } }
        settings = try? await API().settings()
        if Prices.keep(settings?.prices) { store.pricesChanged() }
        if !Server.isDemo { Push.shared.status = try? await API.mine.pushStatus() }
        allowed = await Push.alertsAllowed() || !alerts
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

/// D'où viennent les données de l'appli, et sous quelles licences : la liste est celle du serveur, qui les relève.
struct SourcesPage: View {
    @Environment(Store.self) private var store
    @State private var sources: [DataSource]?
    @State private var error: String?

    var body: some View {
        List {
            if let error { Section { Notice(text: error) } }
            if let sources {
                ForEach(sources) { s in
                    Section {
                        if let u = Station.web(s.url) { Link(destination: u) { head(s, opens: true) } } else { head(s, opens: false) }
                        if let l = s.licence {
                            if let u = Station.web(s.licence_url) { Link(destination: u) { licence(l, opens: true) } } else { licence(l, opens: false) }
                        }
                    }
                }
            } else if error == nil { ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear) }
        }
        .listSectionSpacing(.compact)
        .foregroundStyle(.primary)
        .navigationTitle("Sources et licences")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: store.epoch) { await load() }
        .refreshable { await load() }
    }

    private func head(_ s: DataSource, opens: Bool) -> some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 3) {
                Text(s.name)
                Text(s.what).font(.footnote).foregroundStyle(Look.text2)
                if let d = Fmt.onDay(s.updated) { Text("Relevé \(d)").font(.footnote).foregroundStyle(Look.text2) }
            }
            Spacer(minLength: 8)
            if opens { arrow }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(opens ? "Ouvre le site de la source" : "")
    }

    private func licence(_ name: String, opens: Bool) -> some View {
        HStack {
            Text("Licence").foregroundStyle(Look.text2)
            Spacer(minLength: 8)
            Text(name).multilineTextAlignment(.trailing)
            if opens { arrow }
        }
        .font(.subheadline)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(opens ? "Ouvre le texte de la licence" : "")
    }

    private var arrow: some View {
        Image(systemName: "arrow.up.right").font(.footnote).foregroundStyle(Look.text2).accessibilityHidden(true)
    }

    private func load() async {
        do { sources = try await API().sources(); error = nil } catch { self.error = error.shown }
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
            self.error = error.shown
        }
    }
}
