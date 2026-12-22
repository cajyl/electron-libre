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
    @State private var position: MapCameraPosition = .automatic
    @State private var filter: StationFilter = .all
    /// Les bornes d'une autre zone que celle de la voiture (« Chercher ici »), et le centre de cette recherche.
    @State private var elsewhere: [Station]?
    @State private var searched: CLLocationCoordinate2D?
    @State private var center: CLLocationCoordinate2D?
    @State private var span: Double = 0
    @State private var busy = false
    @State private var detent: DrawerDetent = .medium

    var body: some View {
        GeometryReader { geo in
            let insets = geo.safeAreaInsets
            let full = geo.size.height + insets.top + insets.bottom
            ZStack(alignment: .bottom) {
                map(bottom: (detent == .small ? DrawerDetent.small : .medium).height(full: full, insets: insets) + 12)
                Drawer(detent: $detent, full: full, insets: insets) {
                    DrawerHead(title: elsewhere == nil ? "Mes bornes" : "Bornes ici", trailing: elsewhere == nil ? "prix du kWh" : "depuis le centre de la carte")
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
        .task(id: store.epoch) {
            await load()
            // l'état des bornes change vite : relu toutes les 2 min tant que l'onglet est ouvert, comme l'appli web
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(120))
                if !Task.isCancelled, elsewhere == nil { await load(recenter: false) }
            }
        }
        .sheet(item: $selected) { s in
            StationSheet(s: s)
                .presentationDetents([.medium, .large])
        }
    }

    private var shown: [Station] { (elsewhere ?? store.stations ?? []).filter(filter.keeps) }

    private var car: CLLocationCoordinate2D? {
        guard let c = store.glance?.car, let lat = c.lat, let lon = c.lon else { return nil }
        return CLLocationCoordinate2D(latitude: lat, longitude: lon)
    }

    // ---- sur la carte : les filtres, « Chercher ici » quand on l'a déplacée, et le retour à la voiture
    private var tools: some View {
        VStack(spacing: 12) {
            HStack(spacing: 8) {
                ForEach(StationFilter.allCases) { f in
                    Button { withAnimation(.snappy) { filter = f } } label: { FilterChip(text: f.label, on: filter == f) }
                        .buttonStyle(Pressable())
                        .accessibilityAddTraits(filter == f ? .isSelected : [])
                }
                Spacer(minLength: 0)
                if car != nil {
                    Button { backToCar() } label: {
                        Image(systemName: "location").font(.body.weight(.medium)).foregroundStyle(.white)
                            .frame(width: 44, height: 44).glassEffect(.regular.interactive(), in: .circle)
                    }
                    .accessibilityLabel("Revenir à la voiture")
                }
            }
            if moved {
                Button { Task { await searchHere() } } label: {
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

    // ---- la carte : sans couleur, comme l'appli web ; ce qui ressort, c'est la voiture et les bornes libres
    private func map(bottom: CGFloat) -> some View {
        Map(position: $position) {
            ForEach(shown) { s in
                Annotation(s.name, coordinate: CLLocationCoordinate2D(latitude: s.lat, longitude: s.lon)) {
                    Button { selected = s } label: { Pin(s: s, far: far && s.favorite_rank == nil) }.buttonStyle(.plain)
                }
                .annotationTitles(.hidden)
            }
            if let car {
                Annotation("Ta voiture", coordinate: car) { CarMark() }.annotationTitles(.hidden)
            }
        }
        .mapStyle(.standard(emphasis: .muted, pointsOfInterest: .excludingAll))
        .mapControlVisibility(.hidden)
        .environment(\.colorScheme, .dark)
        .saturation(0)
        .safeAreaPadding(.top, 84)         // les filtres, et la moitié d'un repère
        .safeAreaPadding(.horizontal, 44)  // un repère centré près du bord reste entier
        .safeAreaPadding(.bottom, bottom)
        .onMapCameraChange(frequency: .onEnd) { c in
            center = c.region.center
            span = c.region.span.latitudeDelta * 111
        }
        // l'heure et la batterie de l'iPhone restent lisibles sur les noms de rues
        .overlay(alignment: .top) {
            LinearGradient(colors: [.black.opacity(0.75), .clear], startPoint: .top, endPoint: .bottom)
                .frame(height: 110).allowsHitTesting(false)
        }
        .ignoresSafeArea()
    }

    // ---- la liste du tiroir
    @ViewBuilder private var list: some View {
        let favs = elsewhere == nil ? shown.filter { $0.favorite_rank != nil } : []
        let others = elsewhere == nil ? shown.filter { $0.favorite_rank == nil } : shown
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
            } else if elsewhere == nil, filter == .all, loaded || store.stations != nil {
                Text("Touche une borne, puis « Borne favorite » : elle s'affiche ici en premier, avec son état en direct.")
                    .font(.subheadline).foregroundStyle(.secondary)
                    .padding(Look.inset).frame(maxWidth: .infinity, alignment: .leading).panel()
            }
            if !others.isEmpty {
                if elsewhere == nil {
                    Text("Autour de la voiture").font(.title3.weight(.bold)).padding(.top, 14).padding(.leading, 4)
                        .accessibilityAddTraits(.isHeader)
                }
                Rows(items: others, dividerInset: StationRow.textInset) { StationRow(s: $0) } tap: { selected = $0 }
            }
            if shown.isEmpty, loaded, error == nil, filter != .all || elsewhere != nil {
                Text(filter == .all ? "Aucune borne ici." : "Aucune borne ne correspond à ce filtre.")
                    .font(.subheadline).foregroundStyle(.secondary).padding(.horizontal, Look.inset)
            }
        }
    }

    private func load(recenter: Bool = true) async {
        // déjà chargées à l'ouverture de l'appli (prefetch) : affichées aussitôt, rafraîchies ici
        do {
            try await store.loadStations()
            error = nil
            if recenter, elsewhere == nil { withAnimation { position = home } }
        } catch {
            if store.stations == nil { self.error = error.localizedDescription }
        }
        loaded = true
    }

    private func searchHere() async {
        guard let c = center else { return }
        busy = true
        defer { busy = false }
        do {
            let found = try await API().near(lat: c.latitude, lon: c.longitude, radius: min(50, max(2, span * 0.6)), limit: 20)
            withAnimation(.snappy) { elsewhere = found; searched = c; error = nil }
        } catch { store.toast = error.localizedDescription }
    }

    private func backToCar() {
        withAnimation(.snappy) { elsewhere = nil; searched = nil; position = home }
    }

    /// Le cadrage de départ : la voiture et mes favorites à portée ; sans favorite, les trois bornes les plus proches.
    /// Cadrer sur toutes les bornes de la liste (8 km) empilait les repères sur la voiture.
    private var home: MapCameraPosition {
        guard let car else { return .automatic }
        let all = store.stations ?? []
        let favs = all.filter { $0.favorite_rank != nil }.compactMap(\.distance_km).filter { $0 <= 5 }
        let near = all.compactMap(\.distance_km).sorted().prefix(3)
        let reach = min(8, max(1, (favs.max() ?? near.last ?? 2) * 1.25))
        return .region(MKCoordinateRegion(center: car, latitudinalMeters: reach * 2000, longitudinalMeters: reach * 2000))
    }

    /// Vu de loin, les prix se couvriraient : les autres bornes que mes favorites deviennent des points.
    private var far: Bool { span > 14 }
}

enum StationFilter: String, CaseIterable, Identifiable {
    case all, fast, free
    var id: String { rawValue }
    var label: String { self == .all ? "Toutes" : self == .fast ? "Rapides" : "Libres" }
    func keeps(_ s: Station) -> Bool {
        switch self {
        case .all: true
        case .fast: s.dc
        case .free: (s.free ?? 0) > 0
        }
    }
}

private struct FilterChip: View {
    let text: String
    let on: Bool
    var body: some View {
        Text(text).font(.subheadline.weight(on ? .semibold : .medium)).foregroundStyle(on ? .black : .white)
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
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title).font(.title2.weight(.bold)).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            Text(trailing).font(.footnote).foregroundStyle(.secondary)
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

/// Le titre d'une section, comme les blocs de l'appli web.
struct SectionTitle: View {
    let text: String
    var trailing: String?
    init(_ text: String, trailing: String? = nil) { self.text = text; self.trailing = trailing }
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).font(.title3.weight(.bold))
            Spacer()
            if let trailing { Text(trailing).font(.subheadline).foregroundStyle(.secondary) }
        }
    }
}

/// L'en-tête d'une section de liste d'iOS, avec au besoin une précision à droite (une unité commune).
struct SectionHeader: View {
    let text: String
    var trailing: String?
    init(_ text: String, trailing: String? = nil) { self.text = text; self.trailing = trailing }
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text)
            Spacer()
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
    private var free: Bool { (s.free ?? 0) > 0 }

    var body: some View {
        Group {
            if far {
                Circle().fill(free ? Color.white : Color(white: 0.16)).frame(width: 12, height: 12)
                    .overlay(Circle().strokeBorder(free ? .black.opacity(0.4) : .white.opacity(0.8), lineWidth: 1))
                    .padding(8)
            } else {
                capsule
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(s.name), \(StationRow.detail(s))" + (s.eur_kwh.map { ", \(Fmt.eur($0)) le kilowattheure" } ?? ""))
    }

    private var capsule: some View {
        HStack(spacing: 4) {
            if s.dc { Image(systemName: "bolt.fill").font(.system(size: 9)) }
            Text(s.eur_kwh.map { Fmt.num($0, 2) } ?? "\(Fmt.num(s.max_kw)) kW").fontWeight(.semibold)
            if let f = s.free, let t = s.total, t > 0 { Text("\(f)/\(t)").opacity(0.6) }
        }
        .font(.caption).monospacedDigit().fixedSize()
        .foregroundStyle(free ? Color.black : .white.opacity(0.85))
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(free ? Color.white : Color(white: 0.16), in: Capsule())
        .overlay(Capsule().strokeBorder(.white.opacity(free ? 0 : 0.3), lineWidth: 0.5))
        .padding(6)  // la zone touchable dépasse la capsule
        .dynamicTypeSize(...DynamicTypeSize.xLarge)  // au-delà, les repères se couvriraient et le prix devenait « … »
    }
}

/// L'état d'une borne en un point, comme l'appli web : bleu allumé, une place libre ; rond vide, tout est pris (le rouge
/// est gardé pour une panne, 22/12/2026) ; gris, la borne ne publie pas son état. Le texte d'à côté le dit aussi.
struct Dot: View {
    let s: Station
    var size: CGFloat = 9
    var body: some View {
        Group {
            if let f = s.free, let t = s.total, t > 0 {
                if f > 0 { Circle().fill(Look.energyGlyph) } else { Circle().fill(.black).overlay(Circle().strokeBorder(.white, lineWidth: 1.5)) }
            } else {
                Circle().fill(Look.text3)
            }
        }
        .frame(width: size, height: size)
    }
}

struct StationRow: View {
    let s: Station
    @Environment(\.dynamicTypeSize) private var type
    static let textInset = Look.inset + Look.badge + 14
    var body: some View {
        // en très grand texte, le prix passe sous le nom au lieu de le couper
        let big = type.isAccessibilitySize
        let line = big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6)) : AnyLayout(HStackLayout(alignment: .center, spacing: 6))
        HStack(alignment: big ? .top : .center, spacing: 14) {
            if let r = s.favorite_rank {
                // une favorite : son rang dans un rond cerné, et son état juste à côté
                // dans le même rond que les pictogrammes des autres lignes : les textes s'alignent d'une liste à l'autre
                Text("\(r)").font(.subheadline.weight(.bold)).monospacedDigit().foregroundStyle(.black)
                    .dynamicTypeSize(...DynamicTypeSize.xLarge)
                    .frame(width: Look.badge, height: Look.badge).background(.white, in: Circle())
                    .overlay(alignment: .bottomTrailing) { Dot(s: s, size: 9).offset(x: 2, y: 2) }
            } else {
                Dot(s: s).frame(width: Look.badge)
            }
            line {
                VStack(alignment: .leading, spacing: 3) {
                    Text(s.name).font(.body).lineLimit(big ? nil : 2)
                    Text(Self.detail(s)).font(.subheadline).foregroundStyle(.secondary).lineLimit(big ? nil : 2)
                }
                if !big { Spacer(minLength: 0) }
                VStack(alignment: big ? .leading : .trailing, spacing: 3) {
                    Text(s.eur_kwh.map { Fmt.eur($0) } ?? "?").font(.body).monospacedDigit()
                    if let d = s.distance_km { Text(Dist.text(d)).font(.footnote).foregroundStyle(.secondary) }
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    static func detail(_ s: Station) -> String {
        var p = ["\(s.dc ? "Rapide" : "Lente") \(Fmt.num(s.max_kw)) kW"]
        if let f = s.free, let t = s.total, t > 0 { p.append(f > 0 ? "\(f) libre\(f > 1 ? "s" : "") sur \(t)" : "toutes prises") }
        if s.open == false { p.append("fermée") }
        return p.joined(separator: ", ")
    }
}

enum Dist {
    /// « 38 min », « 4 h 50 » : 290 minutes ne parlent à personne.
    static func duration(_ min: Int) -> String {
        min < 60 ? "\(min) min" : min % 60 == 0 ? "\(min / 60) h" : "\(min / 60) h " + String(format: "%02d", min % 60)
    }

    static func text(_ km: Double) -> String { km < 1 ? "\(Fmt.num(km * 1000)) m" : "\(Fmt.num(km, km < 10 ? 1 : 0)) km" }
}

/// La fiche d'une borne : fiabilité et raisons, prix et durée pour la voiture, « Y aller ».
struct StationSheet: View {
    private let given: Station
    @Environment(Store.self) private var store
    @Environment(\.openURL) private var openURL

    init(s: Station) { given = s }
    /// La borne telle qu'elle est maintenant : un prix relevé ou un avis donné ici change tout de suite sa fiche.
    private var s: Station { store.stations?.first { $0.id == given.id } ?? given }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let a = s.address { Text(a + (s.distance_km.map { ", à \(Dist.text($0))" } ?? "")).foregroundStyle(Look.text2) }
                    HStack(spacing: 8) {
                        if let r = s.reliability { Pill(text: "\(s.reliability_label ?? "fiabilité"), \(r)/100", color: r >= 70 ? Look.charge : .white) }
                        Pill(text: "\(s.dc ? "DC" : "AC") \(Fmt.num(s.max_kw)) kW", color: Look.text2)
                        if let f = s.free, let t = s.total, t > 0 { Pill(text: f > 0 ? "\(f)/\(t) libre\(f > 1 ? "s" : "")" : "toutes prises", color: f > 0 ? Look.charge : .white) }
                    }
                    Plate {
                        KV("Pour ta voiture", s.minutes.map { "\(Dist.duration($0)) jusqu'à 80 %" } ?? "?")
                        KV("Coût", s.eur.map { "\(Fmt.eur($0)), \(Fmt.eur(s.eur_kwh))/kWh" } ?? "prix non publié")
                        if let h = s.hours, h.trimmingCharacters(in: .whitespaces) != "24/7" { KV("Horaires", h) }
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
                }
                .padding(20)
            }
            .navigationTitle(s.name)
            .navigationBarTitleDisplayMode(.inline)
        }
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

    private func line(_ t: String, _ v: String, _ icon: String, _ mark: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).frame(width: 24).foregroundStyle(.white)
            Text(t).foregroundStyle(.primary).layoutPriority(1)
            Spacer(minLength: 8)
            Text(v).foregroundStyle(Look.text2).multilineTextAlignment(.trailing)
            Image(systemName: mark).font(.footnote.weight(.semibold)).foregroundStyle(Look.text3)
        }
        .font(.body)
        .padding(.horizontal, Look.inset).padding(.vertical, 13)
        .contentShape(Rectangle())
    }

    private func setRank(_ r: Int?) async {
        let old = rank
        rank = r
        touched += 1
        do {
            let all = try await API().setFavorite(s.id, rank: r)
            rank = all[s.id]  // les autres glissent : la 3e sans 1re ni 2e devient la 1re
            error = nil
            changed()
        } catch { rank = old; self.error = error.localizedDescription }
    }

    private func say(_ status: String, _ label: String, kw: Double? = nil) {
        Task {
            do { try await API().checkin(s.id, status, kw: kw); seen = label; error = nil; touched += 1; changed() } catch { self.error = error.localizedDescription }
        }
    }

    /// La liste et l'accueil suivent, sans attendre.
    private func changed() { Task { try? await store.loadStations(); await store.refresh() } }
}

/// Une étiquette : du verre cerné d'un filet ; le texte en bleu allumé si c'est une bonne nouvelle, sinon blanc ou gris.
/// Une étiquette : le texte en blanc, et sa couleur en petit point devant (la lumière de l'énergie pour « ça passe »,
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
