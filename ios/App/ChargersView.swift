import MapKit
import SwiftUI

/// L'onglet Bornes : la carte autour de la voiture, puis tes favorites et les meilleures bornes autour.
/// Un appui sur une borne (repère ou ligne) ouvre sa fiche, avec « Y aller » dans Plans.
struct ChargersView: View {
    @Environment(Store.self) private var store
    @State private var error: String?
    @State private var loaded = false
    @State private var selected: Station?
    @State private var position: MapCameraPosition = .automatic

    var body: some View {
        NavigationStack {
            // une liste groupée d'iOS : la carte en tête, puis tes favorites et les bornes autour de la voiture
            List {
                Section {
                    map.listRowInsets(EdgeInsets())
                }
                if let error { Section { Notice(text: error) } }
                let favs = stations.filter { $0.favorite_rank != nil }
                let others = stations.filter { $0.favorite_rank == nil }
                Section {
                    if favs.isEmpty && (loaded || store.stations != nil) {
                        Text("Choisis tes bornes préférées depuis la fiche d'une borne, dans l'appli web : elles s'affichent ici en premier, avec leur état en direct.")
                            .font(.subheadline).foregroundStyle(.secondary)
                    } else {
                        ForEach(favs) { s in
                            Button { selected = s } label: { StationRow(s: s).contentShape(Rectangle()) }.buttonStyle(.plain)
                        }
                    }
                } header: {
                    SectionHeader("Mes bornes", trailing: "prix du kWh")
                }
                if !others.isEmpty {
                    Section {
                        ForEach(others) { s in
                            Button { selected = s } label: { StationRow(s: s).contentShape(Rectangle()) }.buttonStyle(.plain)
                        }
                    } header: {
                        SectionHeader("Autour de la voiture", trailing: "prix du kWh")
                    }
                }
            }
            .navigationTitle("Bornes")
            .refreshable { await load() }
            .task(id: store.epoch) { await load() }
            .sheet(item: $selected) { s in
                StationSheet(s: s)
                    .presentationDetents([.medium, .large])
            }
        }
    }

    private var stations: [Station] { store.stations ?? [] }

    private var car: CLLocationCoordinate2D? {
        guard let c = store.glance?.car, let lat = c.lat, let lon = c.lon else { return nil }
        return CLLocationCoordinate2D(latitude: lat, longitude: lon)
    }

    private var map: some View {
        Map(position: $position) {
            if let car {
                Annotation("Ta voiture", coordinate: car) {
                    Circle().fill(Look.charge).frame(width: 16, height: 16)
                        .overlay(Circle().strokeBorder(.white, lineWidth: 3))
                        .shadow(color: .black.opacity(0.3), radius: 3, y: 1)
                }
            }
            ForEach(stations) { s in
                Annotation(s.name, coordinate: CLLocationCoordinate2D(latitude: s.lat, longitude: s.lon)) {
                    Button { selected = s } label: { Pin(s: s) }.buttonStyle(.plain)
                }
                .annotationTitles(.hidden)
            }
        }
        .mapStyle(.standard(emphasis: .muted, pointsOfInterest: .excludingAll))  // carte en sourdine : pas de couleurs qui jurent
        .environment(\.colorScheme, .dark)
        .frame(height: 300)
    }

    private func load() async {
        // déjà chargées à l'ouverture de l'appli (prefetch) : affichées aussitôt, rafraîchies ici
        do {
            try await store.loadStations()
            error = nil
            withAnimation { position = .automatic }
        } catch {
            if store.stations == nil { self.error = error.localizedDescription }
        }
        loaded = true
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

private struct Pin: View {
    let s: Station
    var body: some View {
        HStack(spacing: 4) {
            Dot(s: s, size: 7)
            if s.dc { Image(systemName: "bolt.fill").font(.system(size: 9)) }
            Text(s.eur_kwh.map { Fmt.num($0, 2) } ?? "\(Fmt.num(s.max_kw)) kW").font(.caption2.weight(.semibold)).monospacedDigit()
                .foregroundStyle(s.favorite_rank != nil ? Look.accent : .primary)
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .glassEffect(.regular, in: .capsule)
    }
}

/// L'état d'une borne en un point, sans couleur de plus : bleu allumé, un point libre ; rond blanc vide, tout est
/// pris ; gris, la borne ne publie pas son état.
struct Dot: View {
    let s: Station
    var size: CGFloat = 9
    var body: some View {
        Group {
            if let f = s.free, let t = s.total, t > 0 {
                if f > 0 { Circle().fill(Look.charge) } else { Circle().fill(Look.red) }
            } else {
                Circle().fill(Look.text3)
            }
        }
        .frame(width: size, height: size)
    }
}

struct StationRow: View {
    let s: Station
    static let textInset = Look.inset + Look.badge + 14
    var body: some View {
        HStack(alignment: .center, spacing: 14) {
            if let r = s.favorite_rank {
                // une favorite : son rang dans un rond cerné, et son état juste à côté
                // dans le même rond que les pictogrammes des autres lignes : les textes s'alignent d'une liste à l'autre
                Text("\(r)").font(.subheadline.weight(.bold)).monospacedDigit().foregroundStyle(.black)
                    .frame(width: Look.badge, height: Look.badge).background(.white, in: Circle())
                    .overlay(alignment: .bottomTrailing) { Dot(s: s, size: 9).offset(x: 2, y: 2) }
            } else {
                Dot(s: s).frame(width: Look.badge)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(s.name).font(.body).lineLimit(2)
                Text(detail).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
            }
            Spacer(minLength: 6)
            VStack(alignment: .trailing, spacing: 3) {
                Text(s.eur_kwh.map { Fmt.eur($0) } ?? "?").font(.body).monospacedDigit()
                if let d = s.distance_km { Text(Dist.text(d)).font(.footnote).foregroundStyle(.secondary) }
            }
        }
    }

    private var detail: String {
        var p = ["\(s.dc ? "Rapide" : "Lente") \(Fmt.num(s.max_kw)) kW"]
        if let f = s.free, let t = s.total, t > 0 { p.append(f > 0 ? "\(f)/\(t) libre\(f > 1 ? "s" : "")" : "toutes prises") }
        if s.open == false { p.append("fermée") }
        return p.joined(separator: ", ")
    }
}

enum Dist {
    static func text(_ km: Double) -> String { km < 1 ? "\(Fmt.num(km * 1000)) m" : "\(Fmt.num(km, km < 10 ? 1 : 0)) km" }
}

/// La fiche d'une borne : fiabilité et raisons, prix et durée pour la voiture, « Y aller ».
struct StationSheet: View {
    let s: Station
    @Environment(\.openURL) private var openURL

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
                        KV("Pour ta voiture", s.minutes.map { "\(Fmt.num(Double($0))) min jusqu'à 80 %" } ?? "?")
                        KV("Coût", s.eur.map { "\(Fmt.eur($0)), \(Fmt.eur(s.eur_kwh))/kWh" } ?? "prix non publié")
                        if let h = s.hours, h.trimmingCharacters(in: .whitespaces) != "24/7" { KV("Horaires", h) }
                    }
                    ForEach(s.reasons, id: \.self) { r in
                        Label(r, systemImage: "checkmark.seal").font(.subheadline).foregroundStyle(Look.text2)
                    }
                    Button {
                        if let u = URL(string: "https://maps.apple.com/?daddr=\(s.lat),\(s.lon)&dirflg=d") { openURL(u) }
                    } label: {
                        Text("Y aller")
                    }
                    .buttonStyle(GlowButton())
                }
                .padding(20)
            }
            .navigationTitle(s.name)
            .navigationBarTitleDisplayMode(.inline)
        }
    }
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
