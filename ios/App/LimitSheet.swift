import SwiftUI

// La limite de charge, réglée sur la voiture elle-même : la lumière va jusqu'où elle ira (l'idée vient de l'écran « Battery
// settings » de My Renault, capture d'Augustin du 22/12/2026). En plus de lui : les km et l'heure de chaque palier, et la
// limite conseillée d'après tes vrais trajets.

struct ChargeLimit: Codable, Equatable {
    struct Advice: Codable, Equatable { var pct: Int; var why: String }
    struct Option: Codable, Equatable { var pct: Int; var km: Int?; var at: String?; var reached: Bool; var late: Bool }
    var limit: Int?
    var min: Int
    var max: Int
    var step: Int
    var daily: Int
    var soc: Double?
    var charging: Bool
    var advised: Advice
    var unplug_by: String?
    var options: [Option]

    func option(_ p: Int) -> Option? { options.first { $0.pct == p } }

    /// Sans réponse du serveur (ou avec un serveur d'avant) : la limite se règle quand même, sans km ni heure.
    init(_ g: Glance?) {
        limit = g?.limit_pct; min = 55; max = 100; step = 5; daily = 80
        soc = g?.car.soc; charging = g?.charging == true
        advised = Advice(pct: g?.limit_advice?.pct ?? 80, why: g?.limit_advice?.why ?? "80 % au quotidien, ça ménage la batterie")
        unplug_by = nil
        let perPct = g.flatMap { g in g.car.range_km.flatMap { km in g.car.soc.flatMap { $0 >= 10 ? km / $0 : nil } } }
        options = stride(from: 55, through: 100, by: 5).map { p in
            Option(pct: p, km: perPct.map { Int(($0 * Double(p)).rounded()) }, at: nil, reached: (g?.car.soc ?? 0) >= Double(p), late: false)
        }
    }

    /// La démo : la charge en cours de `Glance.demo`, un point toutes les 100 s puis plus lentement.
    static var demo: ChargeLimit {
        var l = ChargeLimit(Glance.demo)
        let iso = ISO8601DateFormatter()
        l.unplug_by = Glance.demo.charge?.unplug_by
        l.options = l.options.map { o in
            var o = o
            let soc = l.soc ?? 64
            if Double(o.pct) > soc {
                let min = Double(Swift.min(o.pct, 80)) - soc, end = Double(Swift.max(0, o.pct - 80))
                let left = min * 1.63 + end * 4.6
                o.at = iso.string(from: Date().addingTimeInterval(left * 60)); o.late = left > 31
            }
            return o
        }
        return l
    }
}

extension API {
    func chargeLimit(fresh: Bool = false) async throws -> ChargeLimit {
        if demo { return .demo }
        return try await fetch(ChargeLimit.self, "/api/v1/charge/limit" + (fresh ? "?fresh=true" : ""))
    }
}

struct LimitSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var info: ChargeLimit
    @State private var pick: Int
    @State private var touched = false
    @State private var busy = false

    init(_ g: Glance?) {
        let i = ChargeLimit(g)
        _info = State(initialValue: i)
        _pick = State(initialValue: i.limit ?? i.advised.pct)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Limite de charge").font(.title2.weight(.bold))
                    Text(context.unbreakable).font(.subheadline).foregroundStyle(Look.text2)
                }
                LimitDial(info: info, pick: $pick, touched: $touched)
                HStack(alignment: .firstTextBaseline) {
                    DisplayNumber(value: "\(pick)", unit: "%", size: 64).contentTransition(.numericText())
                    Spacer()
                    VStack(alignment: .trailing, spacing: 2) {
                        if let km = info.option(pick)?.km { Text("\(Fmt.num(Double(km))) km").font(.title3).monospacedDigit() }
                        if let at = info.option(pick)?.at { Text("vers \(Fmt.hm(at))").font(.subheadline).foregroundStyle(Look.text2).monospacedDigit() }
                    }
                }
                .accessibilityElement(children: .combine)
                if let n = note {
                    Label { Text(n.text.unbreakable) } icon: { Image(systemName: n.warn ? "exclamationmark.circle" : "info.circle") }
                        .font(.subheadline).foregroundStyle(n.warn ? AnyShapeStyle(.white) : AnyShapeStyle(Look.text2))
                        .fixedSize(horizontal: false, vertical: true)
                }
                advice
                Button {
                    busy = true
                    Task { await store.setLimit(pick); busy = false; dismiss() }
                } label: {
                    if busy { ProgressView().tint(.black) } else { Text(label.unbreakable) }
                }
                .buttonStyle(GlowButton())
                .disabled(busy || pick == info.limit)
                .opacity(pick == info.limit ? 0.4 : 1)
                Text("La voiture s'arrête d'elle-même, et garde ce réglage pour les prochaines charges.")
                    .font(.footnote).foregroundStyle(Look.text2)
            }
            .padding(.horizontal, 20).padding(.top, 28).padding(.bottom, 20)
        }
        .scrollBounceBehavior(.basedOnSize)
        .sensoryFeedback(.selection, trigger: pick)
        .task {
            // ce que sait le serveur, tout de suite ; puis la limite relue dans la voiture (elle se change aussi au combiné)
            if let i = try? await API().chargeLimit() { take(i) }
            if let i = try? await API().chargeLimit(fresh: true) { take(i) }
        }
    }

    private func take(_ i: ChargeLimit) {
        info = i
        if !touched { withAnimation(.snappy) { pick = i.limit ?? i.advised.pct } }
    }

    private var context: String {
        let now = info.soc.map { "Elle est à \(Fmt.num($0)) %" } ?? "Batterie inconnue"
        let lim = info.limit.map { ", limite réglée à \($0) %" } ?? ""
        return now + (info.charging ? " et elle charge" : "") + lim + "."
    }

    private var label: String {
        if pick == info.limit { return "Déjà réglée à \(pick) %" }
        return pick >= 100 ? "Charger jusqu'à 100 %" : "S'arrêter à \(pick) %"
    }

    /// La seule chose à savoir avant de choisir : trop peu pour le prochain trajet, trop tard, ou déjà atteint.
    private var note: (text: String, warn: Bool)? {
        if pick < info.advised.pct, info.advised.pct > info.daily { return ("Trop peu pour ton prochain trajet.", true) }
        guard let o = info.option(pick) else { return nil }
        if info.charging, o.reached { return ("Elle y est déjà : la charge s'arrêtera.", false) }
        if o.late, let by = info.unplug_by { return ("Elle finirait après \(Fmt.hm(by)), ton heure limite pour débrancher.", true) }
        return nil
    }

    @ViewBuilder private var advice: some View {
        let same = pick == info.advised.pct
        Button {
            touched = true
            withAnimation(.snappy) { pick = info.advised.pct }
        } label: {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Conseillé : \(info.advised.pct) %".unbreakable).font(.body.weight(.semibold))
                    Text((info.advised.why.prefix(1).uppercased() + info.advised.why.dropFirst() + ".").unbreakable)
                        .font(.subheadline).foregroundStyle(Look.text2).multilineTextAlignment(.leading)
                }
                Spacer(minLength: 0)
                Image(systemName: same ? "checkmark" : "arrow.uturn.backward").foregroundStyle(same ? .white : Look.text2)
            }
            .padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(Look.track, in: RoundedRectangle(cornerRadius: Look.radius, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(Pressable())
        .disabled(same)
    }
}

/// La voiture, la jauge et le repère qu'on tire du doigt, n'importe où sur la voiture. Le quotidien et le trajet sont marqués
/// dessous : on voit d'un coup d'œil de quel côté on est.
private struct LimitDial: View {
    let info: ChargeLimit
    @Binding var pick: Int
    @Binding var touched: Bool
    @State private var sideways: Bool?   // le geste est parti de côté (il règle) ou vers le bas (il ferme la feuille)
    private let knob: CGFloat = 28

    var body: some View {
        VStack(spacing: 0) {
            CarPicture(soc: info.soc, pick: pick)
            LightLine(soc: info.soc, height: 7)
            ruler.padding(.top, knob / 2 + 4)
        }
        .overlay {
            GeometryReader { geo in
                let x = geo.size.width * CGFloat(pick) / 100, y = geo.size.height - rulerHeight - knob / 2 - 4 - 3.5
                ZStack(alignment: .topLeading) {
                    Rectangle().fill(LinearGradient(colors: [.white.opacity(0), .white.opacity(0.9)], startPoint: .top, endPoint: .bottom))
                        .frame(width: 1.5, height: y).offset(x: x - 0.75)
                    Circle().fill(.white).frame(width: knob, height: knob)
                        .shadow(color: .black.opacity(0.4), radius: 6, y: 2)
                        .offset(x: x - knob / 2, y: y - knob / 2)
                }
                .frame(width: geo.size.width, height: geo.size.height, alignment: .topLeading)   // toute la voiture se tire, pas que le repère
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 6).onChanged { v in
                    if sideways == nil { sideways = abs(v.translation.width) >= abs(v.translation.height) }
                    if sideways == true { set(v.location.x / geo.size.width) }
                }.onEnded { _ in sideways = nil })
                .simultaneousGesture(SpatialTapGesture().onEnded { v in set(v.location.x / geo.size.width) })
            }
        }
        .padding(.horizontal, knob / 2 - 4)   // le repère reste entier à 100 %
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
        .accessibilityElement()
        .accessibilityLabel("Limite de charge")
        .accessibilityValue("\(pick) %")
        .accessibilityAdjustableAction { d in
            set(CGFloat(pick + (d == .increment ? info.step : -info.step)) / 100)
        }
    }

    private func set(_ part: CGFloat) {
        let p = Int((part * 100 / CGFloat(info.step)).rounded()) * info.step
        let to = min(info.max, max(info.min, p))
        touched = true
        if to != pick { withAnimation(.snappy(duration: 0.18)) { pick = to } }
    }

    private let rulerHeight: CGFloat = 32

    private var ruler: some View {
        GeometryReader { geo in
            let w = geo.size.width
            zone("Quotidien", from: info.min, to: info.daily, on: pick <= info.daily, w)
            zone("Trajet", from: info.daily, to: info.max, on: pick > info.daily, w)
        }
        .frame(height: rulerHeight)
    }

    private func zone(_ name: String, from: Int, to: Int, on: Bool, _ w: CGFloat) -> some View {
        let len = w * CGFloat(to - from) / 100 - 4
        return VStack(spacing: 6) {
            Capsule().fill(on ? Color.white : Color.white.opacity(0.22)).frame(height: 2)
            Text(name).font(.footnote).foregroundStyle(on ? .white : Look.text2).lineLimit(1).minimumScaleFactor(0.7)
        }
        .frame(width: len).offset(x: w * CGFloat(from) / 100 + 2)
        .accessibilityHidden(true)
    }
}
