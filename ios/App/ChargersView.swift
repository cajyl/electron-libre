import MapKit
import SwiftUI

/// L'onglet Bornes, à la manière de Plans (22/12/2026) : la carte en plein écran, et un tiroir à trois crans avec tes
/// favorites puis les meilleures bornes. Déplacer la carte propose « Chercher ici » ; un appui sur une borne (repère ou
/// ligne) ouvre sa fiche, avec « Y aller » dans Plans.
struct ChargersView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @State private var loaded = false
    @State private var selected: Station?
    @State private var position: MapCameraPosition = .automatic  // aussitôt remplacé par `home`
    /// La recherche : puissance, prix, libres maintenant, ordre (22/12/2026). Le serveur la fait, sur toutes les bornes.
    @State private var query = StationQuery()
    /// Le résultat d'une recherche : une autre zone que celle de la voiture (« Chercher ici »), ou un filtre.
    @State private var found: [Station]?
    /// Le centre d'une recherche ailleurs ; rien, c'est autour de la voiture.
    @State private var searched: CLLocationCoordinate2D?
    @State private var center: CLLocationCoordinate2D?
    @State private var span: Double = 0
    @State private var shift: CGSize = .zero
    @State private var busy = false
    @State private var detent: DrawerDetent = .medium

    var body: some View {
        GeometryReader { geo in
            let insets = geo.safeAreaInsets
            let full = geo.size.height + insets.top + insets.bottom
            ZStack(alignment: .bottom) {
                map(bottom: (detent == .small ? DrawerDetent.small : .medium).height(full: full, insets: insets) + 12)
                Drawer(detent: $detent, full: full, insets: insets) {
                    DrawerHead(title: title, trailing: [age, searched == nil ? "prix du kWh" : "depuis le centre de la carte"].compactMap { $0 }.joined(separator: ", "), known: age != nil) {
                        if await store.recheckStations(), found != nil { await search() }
                    }
                } content: {
                    list
                }
            }
            // jusqu'au bas de l'écran : le tiroir passe derrière la barre d'onglets et le bandeau de charge
            .frame(width: geo.size.width, height: geo.size.height + insets.bottom, alignment: .bottom)
            .ignoresSafeArea(edges: .bottom)
            .overlay(alignment: .top) { tools }
        }
        .onAppear { if center == nil { position = home } }  // la carte se cadre tout de suite, les bornes arrivent dessus
        // iOS rouvre l'appli sur cet onglet : la voiture arrive après la carte
        .onChange(of: car == nil) { _, none in if !none, searched == nil { position = home } }
        .task(id: store.epoch) {
            await load()
            // l'état des bornes change vite : relu toutes les 2 min tant que l'onglet est ouvert, comme l'appli web
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(120))
                if Task.isCancelled { break }
                if found == nil { await load(recenter: false) } else { await search() }
            }
        }
        .onChange(of: query) { _, _ in Task { await search() } }
        .sheet(item: $selected) { s in
            StationSheet(s: shown.first { $0.id == s.id } ?? s) { if found != nil { await search() } }
                .presentationDetents([.medium, .large])
        }
    }

    private var shown: [Station] { (found ?? store.stations ?? []).map { $0.known(at: store.now) } }

    /// « vues il y a 40 min » : hors charge, le serveur ne relit l'état des prises que toutes les heures (24/12/2026).
    private var age: String? {
        shown.compactMap(\.seen).max().map { d in
            let a = max(0, store.now.timeIntervalSince(d) / 60)
            return a < 2 ? "vues à l'instant" : "vues il y a \(Age.text(a))"
        }
    }

    private var title: String {
        guard let found else { return "Mes bornes" }
        if busy, found.isEmpty { return "Je cherche" }
        return found.isEmpty ? "Aucune borne" : "\(found.count) borne\(found.count > 1 ? "s" : "")"
    }

    private var car: CLLocationCoordinate2D? {
        guard let c = store.glance?.car, let lat = c.lat, let lon = c.lon else { return nil }
        return CLLocationCoordinate2D(latitude: lat, longitude: lon)
    }

    // ---- sur la carte : les filtres, « Chercher ici » quand on l'a déplacée, et le retour à la voiture
    private var tools: some View {
        VStack(spacing: 12) {
            HStack(spacing: 8) {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        if store.several {   // le prix et la durée dépendent de la voiture
                            CarMenu { FilterChip(text: store.name, on: false, menu: true) }
                        }
                        Button { query.free.toggle() } label: { FilterChip(text: "Libres", on: query.free) }
                            .buttonStyle(Pressable())
                            .accessibilityAddTraits(query.free ? .isSelected : [])
                        Menu {
                            Picker("Puissance", selection: $query.power) {
                                ForEach(StationQuery.Power.allCases) { p in Text(p.menu).tag(p) }
                            }
                        } label: { FilterChip(text: query.power.chip, on: query.power != .any, menu: true) }
                        Menu {
                            Picker("Prix du kWh", selection: $query.price) {
                                Text("Tous les prix").tag(Double?.none)
                                ForEach(StationQuery.prices, id: \.self) { p in Text("\(Fmt.num(p, 2)) \(Prices.unit) au plus").tag(Double?.some(p)) }
                            }
                        } label: { FilterChip(text: query.price.map { "≤ \(Fmt.num($0, 2)) \(Prices.unit)" } ?? "Prix", on: query.price != nil, menu: true) }
                        Menu {
                            Picker("Ordre", selection: $query.sort) {
                                ForEach(StationQuery.Sort.allCases) { o in Text(o.menu).tag(o) }
                            }
                        } label: { FilterChip(text: query.sort.chip, on: query.sort != .near, menu: true) }
                    }
                    .padding(.horizontal, Look.margin)
                }
                .scrollIndicators(.hidden).scrollClipDisabled()
                .padding(.horizontal, -Look.margin)
                .mask(alignment: .leading) { Rectangle().padding(.leading, -Look.margin).padding(.vertical, -20) }
                if car != nil {
                    Button { backToCar() } label: {
                        Image(systemName: "location").font(.body.weight(.medium)).foregroundStyle(.white)
                            .frame(width: 44, height: 44).glassEffect(.regular.interactive(), in: .circle)
                    }
                    .accessibilityLabel("Revenir à la voiture")
                }
            }
            if moved {
                Button { searched = center; Task { await search() } } label: {
                    HStack(spacing: 8) {
                        if busy { ProgressView().controlSize(.small) } else { Image(systemName: "magnifyingglass") }
                        Text("Chercher ici")
                    }
                    .font(.subheadline.weight(.semibold)).foregroundStyle(.white)
                    .padding(.horizontal, 16).frame(minHeight: 44)
                    .glassEffect(.regular.interactive(), in: .capsule)
                }
                .disabled(busy)
                .transition(.opacity)
            }
        }
        .padding(.horizontal, Look.margin).padding(.top, 8)
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)  // posés sur la carte : au-delà, ils la cacheraient
        .animation(.snappy, value: moved)
    }

    /// La carte a été déplacée d'assez pour que la liste ne parle plus de ce qu'on voit.
    private var moved: Bool {
        guard let center, let from = searched ?? car, span > 0 else { return false }
        return km(center, from) > max(1.5, span * 0.4)
    }

    private func km(_ a: CLLocationCoordinate2D, _ b: CLLocationCoordinate2D) -> Double {
        CLLocation(latitude: a.latitude, longitude: a.longitude)
            .distance(from: CLLocation(latitude: b.latitude, longitude: b.longitude)) / 1000
    }

    private static let world: [MKMapPoint] = {
        let r = MKMapRect.world
        return [MKMapPoint(x: r.minX, y: r.minY), MKMapPoint(x: r.maxX, y: r.minY), MKMapPoint(x: r.maxX, y: r.maxY), MKMapPoint(x: r.minX, y: r.maxY)]
    }()

    // ---- la carte, en sourdine : ce qui ressort, c'est la voiture et les bornes libres, seules en bleu. Plus de
    // `saturation(0)` ici : il éteignait aussi les repères, et le bleu, l'ambre et le rouge s'y perdaient (22/12/2026)
    private func map(bottom: CGFloat) -> some View {
        MapReader { proxy in
            map(proxy, bottom)
                .onMapCameraChange(frequency: .onEnd) { c in
                    center = c.region.center
                    span = c.region.span.latitudeDelta * 111
                }
                // deux fois : à l'ouverture, la carte ne sait placer les repères qu'un instant après les avoir reçus
                .task(id: Placed(ids: shown.map(\.id), at: [car?.latitude, car?.longitude, center?.latitude, center?.longitude, span])) {
                    shift = carShift(proxy)
                    try? await Task.sleep(for: .milliseconds(600))
                    if !Task.isCancelled { shift = carShift(proxy) }
                }
        }
        .ignoresSafeArea()
    }

    private func map(_ proxy: MapProxy, _ bottom: CGFloat) -> some View {
        Map(position: $position) {
            // un voile gris entre la carte et les repères : ses couleurs s'éteignent, pas les leurs
            MapPolygon(points: Self.world).foregroundStyle(Color(white: 0.09).opacity(0.55)).mapOverlayLevel(level: .aboveLabels)
            let near = shown
            ForEach(near) { s in
                Annotation(s.name, coordinate: CLLocationCoordinate2D(latitude: s.lat, longitude: s.lon)) {
                    Button { selected = s } label: { Pin(s: s, far: far && s.favorite_rank == nil) }.buttonStyle(.plain)
                }
                .annotationTitles(.hidden)
            }
            if let car {
                // la voiture s'écarte juste assez pour laisser lire le prix de la borne à côté ; la marge ne bouge que son dessin
                Annotation("Ta voiture", coordinate: car) {
                    CarMark()
                        .padding(EdgeInsets(top: max(0, shift.height * 2), leading: max(0, shift.width * 2),
                                            bottom: max(0, -shift.height * 2), trailing: max(0, -shift.width * 2)))
                        .allowsHitTesting(false)
                }
                .annotationTitles(.hidden)
            }
        }
        .mapStyle(.standard(emphasis: .muted, pointsOfInterest: .excludingAll))
        .mapControlVisibility(.hidden)
        .environment(\.colorScheme, .dark)
        .safeAreaPadding(.top, 84)         // les filtres, et la moitié d'un repère
        .safeAreaPadding(.horizontal, 44)  // un repère centré près du bord reste entier
        .safeAreaPadding(.bottom, bottom)
        // l'heure et la batterie de l'iPhone restent lisibles sur les noms de rues
        .overlay(alignment: .top) {
            LinearGradient(colors: [.black.opacity(0.75), .clear], startPoint: .top, endPoint: .bottom)
                .frame(height: 110).allowsHitTesting(false)
        }
    }

    private struct Placed: Equatable { var ids: [String]; var at: [Double?] }

    /// Le plus petit écart, en points, qui laisse voir les repères autour de la voiture ; aucun s'il n'y en a pas d'assez petit.
    private func carShift(_ proxy: MapProxy) -> CGSize {
        guard !far, let car, let c = proxy.convert(car, to: .local) else { return .zero }
        let pins = shown.compactMap { s in
            proxy.convert(CLLocationCoordinate2D(latitude: s.lat, longitude: s.lon), to: .local).map { CGSize(width: $0.x - c.x, height: $0.y - c.y) }
        }
        for r in stride(from: 0.0, through: 48, by: 6) {
            for (x, y) in [(0.0, 1.0), (0, -1), (-1, 0), (1, 0), (-0.7, 0.7), (0.7, 0.7), (-0.7, -0.7), (0.7, -0.7)] {
                let d = CGSize(width: x * r, height: y * r)
                if !pins.contains(where: { abs($0.width - d.width) < 52 && abs($0.height - d.height) < 34 }) { return d }
            }
        }
        return .zero
    }

    // ---- la liste du tiroir
    @ViewBuilder private var list: some View {
        let favs = found == nil ? shown.filter { $0.favorite_rank != nil } : []
        let others = found == nil ? shown.filter { $0.favorite_rank == nil } : shown
        VStack(alignment: .leading, spacing: 10) {
            if let error { Notice(text: error).padding(.horizontal, Look.inset) }
            if store.stations == nil, !loaded {
                HStack(spacing: 10) {
                    ProgressView()
                    Text("Je cherche les bornes autour de la voiture").font(.subheadline).foregroundStyle(.secondary)
                }
                .padding(Look.inset)
            }
            if !favs.isEmpty {
                Rows(items: favs, dividerInset: StationRow.textInset) { StationRow(s: $0) } tap: { selected = $0 }
            } else if found == nil, loaded || store.stations != nil {
                Text("Touche une borne, puis « Borne favorite » : elle s'affiche ici en premier, avec son état en direct.")
                    .font(.subheadline).foregroundStyle(.secondary)
                    .padding(Look.inset).frame(maxWidth: .infinity, alignment: .leading).panel()
            }
            if !others.isEmpty {
                if found == nil {
                    Text("Autour de la voiture").font(.title3.weight(.bold)).padding(.top, 14).padding(.leading, 4)
                        .accessibilityAddTraits(.isHeader)
                }
                Rows(items: others, dividerInset: StationRow.textInset) { StationRow(s: $0, wanted: query) } tap: { selected = $0 }
            }
            if let found, found.isEmpty, !busy, error == nil {
                Text(query.active ? "Rien ne correspond \(searched == nil ? "à moins de \(Fmt.num(Self.around)) km de la voiture" : "ici"). Élargis la puissance ou le prix, ou déplace la carte."
                     : "Aucune borne ici.")
                    .font(.subheadline).foregroundStyle(.secondary).padding(.horizontal, Look.inset)
                if query.active {
                    Button("Effacer les filtres") { query = StationQuery() }
                        .font(.subheadline.weight(.semibold)).padding(.horizontal, Look.inset).frame(minHeight: 44)
                }
            }
        }
    }

    private func load(recenter: Bool = true) async {
        // déjà chargées à l'ouverture de l'appli (prefetch) : affichées aussitôt, rafraîchies ici
        do {
            try await store.loadStations()
            error = nil
            if recenter, found == nil { withAnimation { position = home } }
        } catch {
            // des bornes sont déjà là : elles restent, mais on dit que leur état n'a pas pu être relu
            self.error = error.shown.map { store.stations == nil ? $0 : "L'état des prises n'a pas pu être relu. \($0)" }
        }
        loaded = true
    }

    /// Autour de la voiture, une recherche filtrée va jusque-là.
    private static let around = 10.0

    /// Relance la recherche telle qu'elle est ; sans filtre ni autre zone, on revient à mes bornes.
    private func search() async {
        let q = query, c = searched, at = store.epoch
        guard q.active || c != nil else { withAnimation(.snappy) { found = nil; error = nil }; return }
        busy = true
        defer { busy = false }
        do {
            let radius = c == nil ? Self.around : min(50, max(2, span * 0.6))
            let r = try await API().near(q, lat: c?.latitude, lon: c?.longitude, radius: radius, limit: 25)
            // un filtre, la zone, la voiture ou le serveur ont changé entre-temps : la réponse suivante arrive
            guard q == query, at == store.epoch, c?.latitude == searched?.latitude, c?.longitude == searched?.longitude else { return }
            withAnimation(.snappy) { found = r; error = nil }
        } catch { store.toast = error.shown }
    }

    private func backToCar() {
        withAnimation(.snappy) { searched = nil; position = home }
        Task { await search() }
    }

    /// Le cadrage de départ : la voiture et mes favorites à portée ; sans favorite, les trois bornes les plus proches.
    /// Cadrer sur toutes les bornes de la liste (8 km) empilait les repères sur la voiture.
    /// Jamais `.automatic` : il cadre tout le contenu, donc le voile gris, et la carte montrait le monde entier (22/12/2026).
    private var home: MapCameraPosition {
        let all = store.stations ?? []
        guard let car = car ?? all.first.map({ CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lon) }) else {
            return .region(MKCoordinateRegion(center: .init(latitude: 46.6, longitude: 2.4), latitudinalMeters: 1_100_000, longitudinalMeters: 1_100_000))
        }
        let favs = all.filter { $0.favorite_rank != nil }.compactMap(\.distance_km).filter { $0 <= 5 }
        let near = all.compactMap(\.distance_km).sorted().prefix(3)
        let reach = min(8, max(1, (favs.max() ?? near.last ?? 2) * 1.25))
        return .region(MKCoordinateRegion(center: car, latitudinalMeters: reach * 2000, longitudinalMeters: reach * 2000))
    }

    /// Vu de loin, les prix se couvriraient : les autres bornes que mes favorites deviennent des points.
    private var far: Bool { span > 14 }
}

/// « Où y a-t-il du 24 kW en continu, à quel prix, libre dans le coin ? » (22/12/2026).
struct StationQuery: Equatable {
    enum Power: String, CaseIterable, Identifiable {
        case any, ac, dc, dc50, dc100
        var id: String { rawValue }
        var menu: String {
            switch self {
            case .any: "Toutes les puissances"
            case .ac: "Alternatif, jusqu'à 22 kW"
            case .dc: "Continu, 24 kW et plus"
            case .dc50: "Continu, 50 kW et plus"
            case .dc100: "Continu, 100 kW et plus"
            }
        }
        var chip: String {
            switch self { case .any: "Puissance"; case .ac: "Alternatif"; case .dc: "24 kW et +"; case .dc50: "50 kW et +"; case .dc100: "100 kW et +" }
        }
        /// Un peu sous le nom : une borne de 24 kW s'annonce parfois à 22 ou 23, une de 50 à 49.
        var minKW: Double { switch self { case .any, .ac: 3; case .dc: 20; case .dc50: 47; case .dc100: 95 } }
        func matches(_ p: Plug) -> Bool { self == .any || (p.dc != (self == .ac) && p.kw >= minKW) }
    }
    enum Sort: String, CaseIterable, Identifiable {
        case near = "proche", price = "prix", best = "mieux"
        var id: String { rawValue }
        var menu: String { self == .best ? "Les meilleures pour ta voiture" : self == .near ? "Les plus proches d'abord" : "Les moins chères d'abord" }
        var chip: String { self == .best ? "Meilleures" : self == .near ? "Ordre" : "Moins chères" }
    }
    static let prices = [0.35, 0.45, 0.60]

    var free = false
    var power: Power = .any
    var price: Double?
    /// « Dans le coin » : une recherche rend d'abord les plus proches.
    var sort: Sort = .near

    var active: Bool { self != StationQuery() }

    var params: [String] {
        var p: [String] = []
        if free { p.append("free=true") }
        if power != .any { p += ["kind=\(power == .ac ? "ac" : "dc")", "min_kw=\(Int(power.minKW))"] }
        if let price { p.append(String(format: "max_eur_kwh=%.4f", locale: Locale(identifier: "en_US_POSIX"), Prices.ttc(price))) }
        p.append("sort=\(sort.rawValue)")
        return p
    }

    /// Le serveur a déjà trié ; ceci sert à la démo et à un serveur d'avant, qui ne connaît pas ces filtres.
    func keeps(_ s: Station) -> Bool {
        let plugs = (s.plugs ?? []).filter(power.matches)
        if s.plugs == nil ? (power != .any && s.dc != (power != .ac)) : plugs.isEmpty { return false }
        if free, s.plugs == nil ? (s.free ?? 0) == 0 : !plugs.contains(where: { $0.state == "libre" }) { return false }
        if let price, (s.eur_kwh ?? 99) > Prices.ttc(price) + 0.001 { return false }
        return true
    }
}

private struct FilterChip: View {
    let text: String
    let on: Bool
    var menu = false
    var body: some View {
        HStack(spacing: 5) {
            Text(text)
            if menu { Image(systemName: "chevron.down").font(.caption2.weight(.bold)).opacity(0.6) }
        }
            .font(.subheadline.weight(on ? .semibold : .medium)).foregroundStyle(on ? .black : .white).fixedSize()
            .padding(.horizontal, 16).frame(minHeight: 44)
            .background { if on { Capsule().fill(.white) } }
            .glassEffect(on ? .identity : .regular.interactive(), in: .capsule)
    }
}

/// La voiture sur la carte : sa silhouette blanche dans un rond noir cerné, à ne pas confondre avec une borne.
private struct CarMark: View {
    var body: some View {
        Image(systemName: "car.side.fill").font(.system(size: 17)).foregroundStyle(.white)
            .frame(width: 40, height: 40)
            .background(.black, in: Circle())
            .overlay(Circle().strokeBorder(.white, lineWidth: 2))
            .accessibilityLabel("Ta voiture")
    }
}

// ---- le tiroir : celui de Plans, entre la carte et la barre d'onglets (une feuille d'iOS cacherait les onglets)
enum DrawerDetent: CaseIterable {
    case small, medium, large

    /// La hauteur visible du tiroir, barre d'onglets comprise.
    func height(full: CGFloat, insets: EdgeInsets) -> CGFloat {
        switch self {
        case .small: insets.bottom + 76
        case .medium: max(insets.bottom + 220, full * 0.5)
        case .large: full - insets.top - 64
        }
    }
}

private struct DrawerHead: View {
    let title: String
    let trailing: String
    /// Des prises dont on sait quand elles ont été vues : toucher l'en-tête les relit.
    let known: Bool
    let recheck: () async -> Void
    @State private var busy = false
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(title).font(.title2.weight(.bold)).lineLimit(1).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 0)
            if known {
                Button { Task { busy = true; await recheck(); busy = false } } label: {
                    HStack(spacing: 6) {
                        Text(trailing).multilineTextAlignment(.trailing)
                        if busy { ProgressView().controlSize(.small) } else { Image(systemName: "arrow.clockwise") }
                    }
                    .font(.footnote).foregroundStyle(.secondary)
                    .frame(minHeight: 44).contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(busy)
                .padding(.vertical, -12)   // 44 points sous le doigt sans grandir l'en-tête
                .accessibilityLabel("Vérifier l'état des bornes maintenant, \(trailing)")
            } else {
                Text(trailing).font(.footnote).foregroundStyle(.secondary)
            }
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)  // l'en-tête tient dans le petit cran
    }
}

/// Un panneau de verre que l'on tire. Aux petits crans, il suit le doigt partout ; ouvert en grand, c'est la liste qui
/// défile, et tirer vers le bas depuis le haut de la liste le referme (le geste des feuilles d'iOS).
private struct Drawer<Head: View, Content: View>: View {
    @Binding var detent: DrawerDetent
    let full: CGFloat
    let insets: EdgeInsets
    @ViewBuilder let head: Head
    @ViewBuilder let content: Content
    @State private var drag: CGFloat = 0
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var height: CGFloat {
        let low = DrawerDetent.small.height(full: full, insets: insets), top = DrawerDetent.large.height(full: full, insets: insets)
        let h = detent.height(full: full, insets: insets) - drag
        // au-delà des crans, il résiste au lieu de s'arrêter net
        if h > top { return top + (h - top) * 0.15 }
        if h < low { return low - (low - h) * 0.15 }
        return h
    }

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 8) {
                Capsule().fill(.white.opacity(0.35)).frame(width: 36, height: 5)
                head
            }
            .padding(.top, 8).padding(.horizontal, Look.margin).padding(.bottom, 12)
            .contentShape(Rectangle())
            .gesture(pull)
            .onTapGesture { move(to: detent == .large ? .medium : .large) }
            .accessibilityAction(named: detent == .large ? "Réduire la liste" : "Agrandir la liste") {
                move(to: detent == .large ? .medium : .large)
            }
            ScrollView {
                content.padding(.horizontal, Look.inset).padding(.bottom, insets.bottom + 24)
            }
            .scrollIndicators(.hidden)
            .scrollDisabled(detent != .large)
            .onScrollGeometryChange(for: Bool.self) { $0.contentOffset.y < -56 } action: { _, pulled in
                if pulled, detent == .large { move(to: .medium) }
            }
            .highPriorityGesture(pull, isEnabled: detent != .large)  // tirer n'ouvre pas la borne sous le doigt
        }
        .frame(maxWidth: .infinity)
        .frame(height: height, alignment: .top)
        .clipShape(shape)
        .glassEffect(.regular.tint(.black.opacity(0.45)), in: shape)
    }

    private var shape: UnevenRoundedRectangle {
        UnevenRoundedRectangle(topLeadingRadius: 34, topTrailingRadius: 34, style: .continuous)
    }

    private var pull: some Gesture {
        DragGesture(minimumDistance: 8, coordinateSpace: .global)
            .onChanged { drag = $0.translation.height }
            .onEnded { v in
                // là où le geste allait, pas là où le doigt s'est levé
                let aim = detent.height(full: full, insets: insets) - v.predictedEndTranslation.height
                let to = DrawerDetent.allCases.min { abs($0.height(full: full, insets: insets) - aim) < abs($1.height(full: full, insets: insets) - aim) }
                move(to: to ?? .medium)
            }
    }

    private func move(to d: DrawerDetent) {
        withAnimation(reduceMotion ? .easeOut(duration: 0.2) : .spring(response: 0.38, dampingFraction: 0.92)) {
            detent = d
            drag = 0
        }
    }
}

/// L'en-tête d'une section de liste d'iOS, avec au besoin une précision à droite (une unité commune).
struct SectionHeader: View {
    let text: String
    var trailing: String?
    @Environment(\.dynamicTypeSize) private var type
    init(_ text: String, trailing: String? = nil) { self.text = text; self.trailing = trailing }
    var body: some View {
        // en très gros caractères, la précision passe dessous : à côté, elle coupait le titre au milieu d'un mot
        let big = type.isAccessibilitySize
        let line = big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
        line {
            Text(text)
            if !big { Spacer() }
            if let trailing { Text(trailing).textCase(nil).font(.footnote) }
        }
    }
}

/// Une plaque de verre avec des lignes séparées par un filet, chacune touchable.
struct Rows<Item: Identifiable, Row: View>: View {
    let items: [Item]
    /// Où commence le filet entre deux lignes : au texte (après le rond de tête quand il y en a un).
    var dividerInset: CGFloat = Look.inset
    @ViewBuilder let row: (Item) -> Row
    let tap: (Item) -> Void

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { k, it in
                if k > 0 { Divider().overlay(Look.hairline).padding(.leading, dividerInset) }
                Button { tap(it) } label: { row(it).padding(.horizontal, Look.inset).padding(.vertical, 12).contentShape(Rectangle()) }
                    .buttonStyle(.plain)
            }
        }
        .panel()
    }
}

/// Une borne sur la carte : son prix, et ses places libres. Libre : capsule blanche, comme tout ce qui se prend ;
/// prise ou sans état connu : capsule sombre. Ça se lit sans distinguer de couleur.
private struct Pin: View {
    let s: Station
    let far: Bool
    private var mark: PlugMark { PlugMark(rawValue: s.state) ?? .sans_etat }
    private var free: Bool { mark == .libre }
    /// Une borne libre n'a pas besoin de signe : elle est allumée. Les autres sont éteintes, et disent pourquoi.
    private var sign: String? {
        switch mark {
        case .libre: nil
        case .occupe, .hs, .fermee: "xmark"
        case .douteux: "exclamationmark"
        case .sans_etat: "questionmark"
        }
    }

    var body: some View {
        Group {
            if far {
                Circle().fill(free ? .white : mark == .douteux ? Look.doubt : Color(white: 0.42)).frame(width: free ? 13 : 10, height: free ? 13 : 10)
                    .overlay(Circle().strokeBorder(.black.opacity(0.6), lineWidth: 1))
                    .padding(8)
            } else {
                capsule
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(s.name), \(s.plugs?.isEmpty == false ? s.plugs!.map(\.spoken).joined(separator: ", ") : StationRow.detail(s))" + (s.eur_kwh.map { $0 == 0 ? ", gratuite" : ", \(Fmt.eur($0)) le kilowattheure" } ?? ""))
    }

    private var capsule: some View {
        HStack(spacing: 4) {
            if let sign {
                Image(systemName: sign).font(.system(size: 9, weight: .bold))
                    .foregroundStyle(mark == .douteux ? Look.doubt : .white.opacity(0.5))
            }
            Text(s.eur_kwh.map { $0 == 0 ? Fmt.kwh($0) : Fmt.num(Prices.shown($0), 2) } ?? "\(Fmt.num(s.max_kw)) kW").fontWeight(.semibold)
            if s.best?.dc ?? s.dc { Image(systemName: "bolt.fill").font(.system(size: 9)).opacity(0.7) }
        }
        .font(.caption).monospacedDigit().fixedSize()
        .foregroundStyle(free ? .black : .white.opacity(0.65))
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(free ? .white : Color(white: 0.16), in: Capsule())
        .overlay(Capsule().strokeBorder(.white.opacity(free ? 0 : 0.2), lineWidth: 0.5))
        .padding(6)  // la zone touchable dépasse la capsule
        .dynamicTypeSize(...DynamicTypeSize.xLarge)  // au-delà, les repères se couvriraient et le prix devenait « … »
    }
}

struct StationRow: View {
    let s: Station
    /// La recherche en cours : la ligne ne parle que des prises demandées.
    var wanted = StationQuery()
    @Environment(\.dynamicTypeSize) private var type
    static let textInset = Look.inset + Look.status + 13
    var body: some View {
        // en très grand texte, le prix passe sous le nom au lieu de le couper
        let big = type.isAccessibilitySize
        let head = big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 10))
        // pendant une recherche, la ligne ne parle que des prises demandées
        let plugs = s.plugs?.filter(wanted.power.matches) ?? []
        let closed = s.open == false
        let mark: PlugMark = closed ? .fermee : plugs.isEmpty ? PlugMark(rawValue: s.state) ?? .sans_etat : .of(plugs)
        HStack(alignment: big ? .top : .center, spacing: 13) {
            PlugBadge(mark: mark)
            VStack(alignment: .leading, spacing: 4) {
                head {
                    // sa hauteur entière : en très grand texte, la ligne des prises la lui prenait et le nom finissait en « … »
                    Text(s.name).font(.body).lineLimit(big ? nil : 2).fixedSize(horizontal: false, vertical: true)
                    if !big { Spacer(minLength: 0) }
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        if let d = s.distance_km { Text(Dist.text(d)).font(.footnote).foregroundStyle(.secondary) }
                        Text(Fmt.kwh(s.eur_kwh)).font(.body).monospacedDigit()
                    }
                    .fixedSize()
                }
                .foregroundStyle(mark.off ? .secondary : .primary)
                if !plugs.isEmpty {
                    PlugLine(plugs: plugs, closed: closed)
                    if closed { Text("Fermée").font(.subheadline).foregroundStyle(.secondary) } else if let old = s.oldState(at: .now) {
                        Text(old.capitalizedFirst).font(.subheadline).foregroundStyle(.secondary)
                    }
                } else {
                    Text(Self.detail(s)).font(.subheadline).foregroundStyle(.secondary).lineLimit(big ? nil : 2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .combine)
    }

    /// Une borne dont on ne connaît pas les prises une par une (serveur d'avant le 22/12/2026).
    static func detail(_ s: Station) -> String {
        var p = ["\(s.dc ? "Rapide" : "Lente") \(Fmt.num(s.max_kw)) kW"]
        if let f = s.free, let t = s.total, t > 0 { p.append(f > 0 ? "\(f) libre\(f > 1 ? "s" : "") sur \(t)" : "toutes prises") }
        if s.open == false { p.append("fermée") }
        return p.joined(separator: ", ")
    }
}

enum Dist {
    static func text(_ km: Double) -> String { km < 1 ? "\(Fmt.num(km * 1000)) m" : "\(Fmt.num(km, km < 10 ? 1 : 0)) km" }
}

/// Les prises dans la fiche d'une borne : une ligne par type, son état en toutes lettres et sa pastille.
private struct PlugDetails: View {
    let plugs: [Plug]
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ForEach(plugs, id: \.self) { p in
                if p != plugs.first { Divider() }
                let mark = PlugMark(rawValue: p.state) ?? .sans_etat
                let big = type.isAccessibilitySize
                let line = big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6)) : AnyLayout(HStackLayout(spacing: 10))
                HStack(spacing: 13) {
                    PlugBadge(mark: mark, size: 36, symbol: p.symbol)
                    line {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.short.unbreakable).monospacedDigit().font(.body.weight(p.free > 0 ? .semibold : .regular))
                            Text(p.dc ? "rapide" : "avec ton câble").font(.footnote).foregroundStyle(.secondary)
                        }
                        if !big { Spacer(minLength: 4) }
                        VStack(alignment: big ? .leading : .trailing, spacing: 2) {
                            Text(p.verdict.capitalizedFirst.unbreakable).font(.body.weight(p.free > 0 ? .semibold : .regular))
                            if let r = p.reason { Text(r.unbreakable).font(.footnote).foregroundStyle(.secondary) }
                        }
                        .multilineTextAlignment(big ? .leading : .trailing)
                    }
                    .foregroundStyle(mark.off ? .secondary : .primary)
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(p.spoken)
            }
        }
    }
}

/// La fiche d'une borne : fiabilité et raisons, prix et durée pour la voiture, « Y aller ».
struct StationSheet: View {
    private let given: Station
    /// Après la relecture de l'état des prises : ce qui a fourni la borne se relit aussi (une recherche).
    private let again: () async -> Void
    @Environment(Store.self) private var store
    @Environment(\.openURL) private var openURL
    @State private var checking = false

    init(s: Station, again: @escaping () async -> Void = {}) { given = s; self.again = again }
    /// La borne telle qu'elle est maintenant : un prix relevé ou un avis donné ici change tout de suite sa fiche.
    private var s: Station {
        guard let mine = store.stations?.first(where: { $0.id == given.id }) else { return given.known(at: store.now) }
        let newer = given.seen.map { $0.timeIntervalSince(mine.seen ?? .distantPast) > 60 } ?? false
        return (newer ? given : mine).known(at: store.now)
    }

    private var age: String? {
        s.oldState(at: store.now) ?? s.seen.map { d in
            let a = max(0, store.now.timeIntervalSince(d) / 60)
            return a < 2 ? "vues à l'instant" : "vues il y a \(Age.text(a))"
        }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let a = s.address { Text(a + (s.distance_km.map { ", à \(Dist.text($0))" } ?? "")).foregroundStyle(Look.text2) }
                    HStack(spacing: 8) {
                        if let r = s.reliability { Pill(text: "\(s.reliability_label ?? "fiabilité"), \(r)/100", color: r >= 70 ? Look.charge : .white) }
                        if s.plugs?.isEmpty != false { Pill(text: "\(s.dc ? "DC" : "AC") \(Fmt.num(s.max_kw)) kW", color: Look.text2) }
                        if s.plugs?.isEmpty != false, let f = s.free, let t = s.total, t > 0 { Pill(text: f > 0 ? "\(f)/\(t) libre\(f > 1 ? "s" : "")" : "toutes prises", color: f > 0 ? Look.charge : .white) }
                    }
                    if let plugs = s.plugs, !plugs.isEmpty {
                        Plate(title: "Prises" + (age.map { ", \($0)" } ?? ""), systemImage: "ev.plug.dc.ccs2") {
                            PlugDetails(plugs: plugs).opacity(checking ? 0.6 : 1)
                            Divider().padding(.top, 4)
                            Button { Task { await check() } } label: {
                                HStack(spacing: 10) {
                                    if checking { ProgressView().controlSize(.small) } else { Image(systemName: "arrow.clockwise") }
                                    Text(checking ? "Je vérifie" : "Vérifier maintenant")
                                }
                                .font(.body.weight(.medium)).frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain).disabled(checking)
                            .padding(.bottom, -8)
                        }
                    }
                    Plate {
                        KV("Pour ta voiture", s.minutes.map { "\(Fmt.duration($0)) jusqu'à 80 %" } ?? "?")
                        KV("Coût", s.eur_kwh == 0 ? Fmt.kwh(0) : s.eur.map { "\(Fmt.eur($0)), \(Fmt.eur(s.eur_kwh))/kWh" } ?? "prix non publié")
                        if let h = s.hours, h.trimmingCharacters(in: .whitespaces) != "24/7" { KV("Horaires", h) }
                        ForEach(s.offers ?? []) { OfferLine(offer: $0) }
                    }
                    ForEach(s.reasons, id: \.self) { r in
                        Label(r, systemImage: s.reliability_label == "fiable" ? "checkmark.seal" : "info.circle").font(.subheadline).foregroundStyle(Look.text2)
                    }
                    Button {
                        if let u = URL(string: "https://maps.apple.com/?daddr=\(s.lat),\(s.lon)&dirflg=d") { openURL(u) }
                    } label: {
                        Text("Y aller")
                    }
                    .buttonStyle(GlowButton())
                    StationActions(s: s)
                    if s.call != nil || s.reviews != nil { StationLinks(s: s) }
                }
                .padding(20)
            }
            .navigationTitle(s.name)
            .navigationBarTitleDisplayMode(.inline)
            // on ouvre une fiche pour y aller : l'état des prises se relit à la source s'il a plus de 5 min
            .task {
                guard let seen = s.seen, Date().timeIntervalSince(seen) > 300 else { return }
                await check()
            }
        }
    }

    private func check() async {
        checking = true
        defer { checking = false }
        if await store.recheckStations() { await again() }
    }
}

/// Un prix sous condition, sous le prix de tout le monde : allumé s'il vaut maintenant, éteint sinon. Toucher ouvre ses conditions.
private struct OfferLine: View {
    let offer: Station.Offer
    var body: some View {
        if let u = Station.web(offer.url) { Link(destination: u) { line(true) } } else { line(false) }
    }

    private func line(_ opens: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: "tag").imageScale(.small)
            Text(offer.text).multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
            if opens { Image(systemName: "arrow.up.right").font(.footnote.weight(.semibold)).foregroundStyle(Look.text3) }
        }
        .font(.subheadline)
        .foregroundStyle(offer.now ? .white : Look.text2)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(offer.text + (offer.now ? "" : ", pas en ce moment"))
        .accessibilityHint(opens ? "Ouvre les conditions de l'offre" : "")
    }
}

/// Joindre l'opérateur et lire les avis : deux liens qui sortent de l'appli.
private struct StationLinks: View {
    let s: Station
    var body: some View {
        VStack(spacing: 0) {
            if let u = s.call { Link(destination: u) { StationLine("Appeler l'assistance", s.phone_label ?? s.phone ?? "", "phone", "arrow.up.right") } }
            if s.call != nil && s.reviews != nil { Divider().overlay(Look.hairline).padding(.leading, 52) }
            if let u = s.reviews { Link(destination: u) { StationLine("Voir les avis", "Google Maps", "text.bubble", "arrow.up.right") } }
        }
        .panel()
    }
}

private struct StationLine: View {
    let title: String, value: String, icon: String, mark: String
    init(_ title: String, _ value: String, _ icon: String, _ mark: String) { self.title = title; self.value = value; self.icon = icon; self.mark = mark }
    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon).frame(width: 24).foregroundStyle(.white)
            Text(title).foregroundStyle(.white).layoutPriority(1)
            Spacer(minLength: 8)
            Text(value).foregroundStyle(Look.text2).multilineTextAlignment(.trailing)
            Image(systemName: mark).font(.footnote.weight(.semibold)).foregroundStyle(Look.text3).accessibilityHidden(true)
        }
        .font(.body)
        .padding(.horizontal, Look.inset).padding(.vertical, 13)
        .contentShape(Rectangle())
    }
}

/// Ce que tu dis d'une borne : favorite, son vrai prix, et ce que tu as constaté devant elle.
private struct StationActions: View {
    let s: Station
    @Environment(Store.self) private var store
    @State private var rank: Int?
    @State private var tariff: Tariff?
    @State private var pricing = false
    @State private var weak = false
    @State private var kw = ""
    @State private var seen: String?
    @State private var error: String?
    @State private var touched = 0

    init(s: Station) { self.s = s; _rank = State(initialValue: s.favorite_rank) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(spacing: 0) {
                Menu {
                    Picker("Borne favorite", selection: Binding(get: { rank ?? 0 }, set: { v in Task { await setRank(v == 0 ? nil : v) } })) {
                        Text("Première").tag(1)
                        Text("Deuxième").tag(2)
                        Text("Troisième").tag(3)
                        if let rank, rank > 3 { Text("\(rank)e").tag(rank) }
                        Text("Pas en favorite").tag(0)
                    }
                } label: {
                    line("Borne favorite", rank.map { $0 == 1 ? "Première" : $0 == 2 ? "Deuxième" : $0 == 3 ? "Troisième" : "\($0)e" } ?? "Non", "star", "chevron.up.chevron.down")
                }
                Divider().overlay(Look.hairline).padding(.leading, 52)
                Button { pricing = true } label: {
                    line("Mon tarif", tariff?.summary ?? "Le relever", "eurosign", "chevron.right")
                }
                Divider().overlay(Look.hairline).padding(.leading, 52)
                Menu {
                    Button("Elle marche") { say("ok", "Elle marche") }
                    Button("Puissance faible…") { weak = true }
                    Button("En panne") { say("ko", "En panne") }
                    Button("Elle n'existe plus") { say("absent", "N'existe plus") }
                } label: {
                    line("Tu es devant ?", seen ?? "Dire son état", "hand.thumbsup", "chevron.up.chevron.down")
                }
            }
            .buttonStyle(.plain)
            .panel()
            Text(error ?? (seen == nil ? "Ton avis passe avant tout le reste pour juger sa fiabilité." : "Noté, merci. Sa fiabilité en tient compte."))
                .font(.footnote).foregroundStyle(Look.text2).padding(.horizontal, Look.inset)
        }
        .sensoryFeedback(.selection, trigger: touched)
        .task { tariff = try? await API().tariff(s.id) }
        .sheet(isPresented: $pricing) { TariffSheet(station: s.id, name: s.name) { t in tariff = t; changed() } }
        .alert("Quelle puissance ?", isPresented: $weak) {
            TextField("kW affichés", text: $kw).keyboardType(.decimalPad)
            Button("Enregistrer") { say("degrade", Amount.parse(kw).map { "\(Fmt.num($0)) kW seulement" } ?? "Puissance faible", kw: Amount.parse(kw)) }
            Button("Annuler", role: .cancel) {}
        } message: { Text("Celle que la borne ou la voiture affiche.") }
    }

    private func line(_ t: String, _ v: String, _ icon: String, _ mark: String) -> some View { StationLine(t, v, icon, mark) }

    private func setRank(_ r: Int?) async {
        let old = rank
        rank = r
        touched += 1
        do {
            let all = try await API().setFavorite(s.id, rank: r)
            rank = all[s.id]  // les autres glissent : la 3e sans 1re ni 2e devient la 1re
            error = nil
            changed()
        } catch { rank = old; self.error = error.shown }
    }

    private func say(_ status: String, _ label: String, kw: Double? = nil) {
        Task {
            do { try await API().checkin(s.id, status, kw: kw); seen = label; error = nil; touched += 1; changed() } catch { self.error = error.shown }
        }
    }

    /// La liste et l'accueil suivent, sans attendre.
    private func changed() { Task { try? await store.loadStations(); await store.refresh() } }
}

/// Une étiquette : du verre cerné d'un filet ; le texte en bleu allumé si c'est une bonne nouvelle, sinon blanc ou gris.
/// Une étiquette : le texte en blanc, et sa couleur en petit point devant (la lumière de l'énergie pour « Sans arrêt »,
/// « libre », rouge pour un problème) ; une étiquette neutre n'a pas de point (16/12/2026).
struct Pill: View {
    let text: String
    let color: Color
    var body: some View {
        HStack(spacing: 6) {
            if color == Look.charge {
                Circle().fill(Look.energyGlyph).frame(width: 7, height: 7)
            } else if ![Color.white, .primary, .secondary, Look.text2].contains(color) {
                Circle().fill(color).frame(width: 7, height: 7)
            }
            Text(text).font(.footnote.weight(.semibold)).foregroundStyle(.primary)
        }
        .padding(.horizontal, 10).padding(.vertical, 5)
        .background(Look.track, in: Capsule())
    }
}

struct KV: View {
    let k: String
    let v: String
    init(_ k: String, _ v: String) { self.k = k; self.v = v }
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(k).foregroundStyle(Look.text2)
            Spacer()
            Text(v).multilineTextAlignment(.trailing)
        }
        .font(.subheadline)
    }
}
