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
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    map
                    if let error { Notice(text: error) }
                    let favs = stations.filter { $0.favorite_rank != nil }
                    let others = stations.filter { $0.favorite_rank == nil }
                    VStack(alignment: .leading, spacing: 12) {
                        SectionTitle("Mes bornes")
                        if favs.isEmpty && (loaded || store.stations != nil) {
                            Plate {
                                Text("Choisis tes bornes préférées depuis la fiche d'une borne, dans l'appli web : elles s'affichent ici en premier, avec leur état en direct.")
                                    .font(.subheadline).foregroundStyle(Look.text2)
                            }
                        } else {
                            Rows(items: favs) { s in StationRow(s: s) } tap: { selected = $0 }
                        }
                    }
                    if !others.isEmpty {
                        VStack(alignment: .leading, spacing: 12) {
                            SectionTitle("Autour de la voiture")
                            Rows(items: others) { s in StationRow(s: s) } tap: { selected = $0 }
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 30)
            }
            .navigationTitle("Bornes")
            .background(Color.black)
            .refreshable { await load() }
            .task(id: store.epoch) { await load() }
            .sheet(item: $selected) { s in
                StationSheet(s: s)
                    .presentationDetents([.medium, .large])
                    .presentationBackground(.ultraThinMaterial)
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
                    Circle().fill(Look.charge).frame(width: 14, height: 14)
                        .overlay(Circle().strokeBorder(.white, lineWidth: 2.5))
                        .glow(radius: 10)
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
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(.white.opacity(0.1), lineWidth: 1))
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
            Text(text).font(.title2.weight(.bold))
            Spacer()
            if let trailing { Text(trailing).font(.subheadline).foregroundStyle(Look.text3) }
        }
    }
}

/// Une plaque de verre avec des lignes séparées par un filet, chacune touchable.
struct Rows<Item: Identifiable, Row: View>: View {
    let items: [Item]
    @ViewBuilder let row: (Item) -> Row
    let tap: (Item) -> Void

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { k, it in
                if k > 0 { Divider().overlay(Color.white.opacity(0.06)).padding(.leading, 16) }
                Button { tap(it) } label: { row(it).padding(.horizontal, 16).padding(.vertical, 13).contentShape(Rectangle()) }
                    .buttonStyle(.plain)
            }
        }
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(.white.opacity(0.08), lineWidth: 1))
    }
}

private struct Pin: View {
    let s: Station
    var body: some View {
        HStack(spacing: 4) {
            Dot(s: s, size: 7)
            if s.dc { Image(systemName: "bolt.fill").font(.system(size: 9)) }
            Text(s.eur_kwh.map { Fmt.num($0, 2) } ?? "\(Fmt.num(s.max_kw)) kW").font(.caption2.weight(.semibold)).monospacedDigit()
        }
        .padding(.horizontal, 7).padding(.vertical, 5)
        .background(Color(white: 0.06).opacity(0.92), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous)
            .strokeBorder(.white.opacity(s.favorite_rank != nil ? 0.85 : 0.16), lineWidth: s.favorite_rank != nil ? 1.5 : 1))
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
                if f > 0 { Circle().fill(Look.charge).glow(radius: 5) } else { Circle().strokeBorder(.white.opacity(0.8), lineWidth: 1.5) }
            } else {
                Circle().fill(Look.text3)
            }
        }
        .frame(width: size, height: size)
    }
}

struct StationRow: View {
    let s: Station
    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            if let r = s.favorite_rank {
                // une favorite : son rang dans un rond cerné, et son état juste à côté
                Text("\(r)").font(.footnote.weight(.semibold)).monospacedDigit()
                    .frame(width: 24, height: 24).overlay(Circle().strokeBorder(.white.opacity(0.7), lineWidth: 1))
                    .overlay(alignment: .bottomTrailing) { Dot(s: s, size: 8).offset(x: 2, y: 2) }
            } else {
                Dot(s: s).frame(width: 24)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(s.name).font(.body.weight(.semibold)).lineLimit(2)
                Text(detail).font(.subheadline).foregroundStyle(Look.text2).lineLimit(2)
            }
            Spacer(minLength: 6)
            VStack(alignment: .trailing, spacing: 3) {
                Text(s.eur_kwh.map { "\(Fmt.eur($0))/kWh" } ?? "?").font(.body.weight(.semibold)).monospacedDigit()
                if let d = s.distance_km { Text(Dist.text(d)).font(.footnote).foregroundStyle(Look.text3) }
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
struct Pill: View {
    let text: String
    let color: Color
    var body: some View {
        Text(text).font(.footnote.weight(.semibold)).foregroundStyle(color)
            .glow(color, radius: 5, on: color == Look.charge)
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(Color.white.opacity(0.07), in: Capsule())
            .overlay(Capsule().strokeBorder(Look.hairline, lineWidth: 1))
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
