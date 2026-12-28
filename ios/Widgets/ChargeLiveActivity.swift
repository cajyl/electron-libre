import ActivityKit
import SwiftUI
import WidgetKit

/// La charge en direct : écran verrouillé, Dynamic Island (et la montre, CarPlay sur iOS 26).
///
/// Elle s'ouvre dès le branchement. Refaite le 23/12/2026 : une coche à gauche et un % à droite, « on pourrait croire que
/// c'est mon téléphone ». Toujours la voiture d'un côté, sa batterie en cellules de l'autre :
/// - branchée : voiture éteinte, prise et cellules blanches ;
/// - en charge : l'éclair, la voiture et les cellules remplies de bleu jusqu'au %, la cellule en cours cernée ;
/// - terminée : la coche, et tout ce qui a été chargé reste bleu ;
/// - sans courant : l'éclair barré et « 0 kW », en rouge ;
/// - plus de nouvelles depuis une demi-heure : un point d'interrogation ambre, jamais le bleu.
///
/// Rien ne bouge tout seul : iOS n'anime une activité qu'à l'arrivée d'une nouvelle, et un minuteur qui tournerait encore
/// après une coupure mentirait.
struct ChargeLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: ChargeAttributes.self) { context in
            LockScreen(context: context)
                .activityBackgroundTint(Color.black.opacity(0.78))
                .activitySystemActionForegroundColor(.white)
                .widgetURL(URL(string: "electronlibre://open?path=/%23/voiture"))
        } dynamicIsland: { context in
            let s = context.state, phase = s.phase(stale: context.isStale)
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { PhaseTitle(phase: phase, full: s.soc >= 99.5).font(.headline).padding(.leading, 8) }
                DynamicIslandExpandedRegion(.trailing) { SpeedText(state: s, phase: phase).font(.title3.weight(.semibold)).padding(.trailing, 4) }
                DynamicIslandExpandedRegion(.bottom) {
                    // iOS coupe tout ce qui dépasse 160 points : l'heure limite, en dernière ligne, n'y tenait pas (vu le 24/12/2026)
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .bottom) {
                            Level(state: s, phase: phase, size: 30)
                            Spacer(minLength: 8)
                            LitCar(soc: s.soc, phase: phase).frame(height: 36)
                        }
                        BatteryCells(soc: s.soc, target: s.target, height: 11, gap: 3, lit: phase.powered, filling: phase == .charging)
                        Footline(state: s, phase: phase)
                    }
                    .padding(.horizontal, 8)
                }
            } compactLeading: {
                IslandCar(soc: s.soc, lit: phase.powered).padding(.leading, 3)
            } compactTrailing: {
                VStack(alignment: .trailing, spacing: 2.5) {
                    HStack(spacing: 2.5) {
                        Image(systemName: phase.symbol).font(.system(size: 9.5, weight: .bold)).foregroundStyle(phase.light)
                        Text(phase == .stopped ? "0 kW" : "\(Fmt.num(s.soc)) %").monospacedDigit()
                            .foregroundStyle(phase == .stopped || phase == .silent ? phase.color : .white)
                    }
                    .font(.system(size: 13, weight: .semibold))
                    .lineLimit(1).fixedSize()
                    BatteryCells(soc: s.soc, height: 6, gap: 1, lit: phase.powered).frame(width: 45)
                }
                .padding(.trailing, 3)
            } minimal: {
                ZStack {
                    Circle().stroke(Color.white.opacity(0.22), lineWidth: 2.5)
                    Circle().trim(from: 0, to: s.soc / 100)
                        .stroke(phase.powered ? Look.charge : phase.color, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                    Image(systemName: phase == .stopped || phase == .silent ? phase.symbol : "car.side.fill")
                        .font(.system(size: 9, weight: .bold)).foregroundStyle(phase.powered ? AnyShapeStyle(.white) : phase.light)
                }
                .padding(1)
            }
            .keylineTint(phase.powered ? Look.charge : phase == .stopped ? Look.red : nil)
            .widgetURL(URL(string: "electronlibre://open?path=/%23/voiture"))
        }
        .supplementalActivityFamilies([.small])  // la montre (Smart Stack) et CarPlay (iOS 26)
    }
}

private extension ChargeAttributes.ContentState {
    /// « 7,4 kW » : ce que le serveur a mis en mots, à condition que ce soit court (un serveur d'avant envoyait toute une
    /// phrase), sinon la puissance reçue.
    var kw: String? {
        if let v = speed, v.hasSuffix("kW"), v.count <= 9 { return v }
        return powerKW.map(Glance.Charge.kw)
    }
    /// Ce que la charge a déjà apporté : la preuve la plus simple que ça marche.
    var gain: Int? { startSOC.map { Int((soc - $0).rounded()) }.flatMap { $0 >= 1 ? $0 : nil } }
}

/// La voiture dans la Dynamic Island, remplie de lumière jusqu'au niveau : un pictogramme net, la photo n'y est plus lisible.
struct IslandCar: View {
    let soc: Double
    let lit: Bool
    var body: some View {
        let car = Image(systemName: "car.side.fill").resizable().scaledToFit()
        car.foregroundStyle(.white.opacity(lit ? 0.34 : 0.92))
            .overlay {
                if lit {
                    GeometryReader { g in
                        Rectangle().fill(LinearGradient(colors: [Look.charge, Look.chargeIce], startPoint: .leading, endPoint: .trailing))
                            .frame(width: g.size.width * max(0.04, min(1, soc / 100)))
                    }
                    .mask(car)
                }
            }
            .frame(width: 35)
            .accessibilityLabel("Voiture")
    }
}

private struct PhaseTitle: View {
    let phase: ChargePhase
    let full: Bool
    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: phase.symbol).foregroundStyle(phase.light)
            Text(phase == .ended && full ? "Batterie pleine" : phase.title).foregroundStyle(phase == .charging ? .white : phase.color)
        }
        .lineLimit(1)
    }
}

/// La vitesse de charge, seulement quand elle dit quelque chose : en charge, ou « 0 kW » sans courant.
private struct SpeedText: View {
    let state: ChargeAttributes.ContentState
    let phase: ChargePhase
    var body: some View {
        if phase == .stopped {
            Text("0 kW").foregroundStyle(Look.red)
        } else if phase == .charging, let v = state.kw {
            Text(v).monospacedDigit().foregroundStyle(state.tone == "bad" ? Look.red : Look.chargeIce)
        }
    }
}

/// Le % en grand, et ce qui a été gagné depuis le branchement.
private struct Level: View {
    let state: ChargeAttributes.ContentState
    let phase: ChargePhase
    let size: CGFloat
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 3) {
            Text(Fmt.num(state.soc)).font(.system(size: size, weight: .light)).monospacedDigit().tracking(-1)
                .contentTransition(.numericText())
            Text("%").font(.system(size: size * 0.45, weight: .light)).foregroundStyle(Look.text2)
            if let g = state.gain {
                Text("+\(g)").font(.system(size: size * 0.42, weight: .medium)).monospacedDigit().padding(.leading, 4)
                    .foregroundStyle(phase == .charging ? Look.chargeIce : Look.text2)
                    .accessibilityLabel("\(g) % de plus depuis le branchement")
            }
        }
        .fixedSize()
    }
}

/// La voiture, remplie de lumière jusqu'au niveau de la batterie quand le courant passe : l'idée de l'appli My Renault qu'il
/// a montrée le 22/12/2026. Elle le reste une fois la charge finie ; éteinte dans les autres cas.
private struct LitCar: View {
    let soc: Double
    let phase: ChargePhase
    var body: some View {
        if let ui = LiveCar.image() {
            Image(uiImage: ui).resizable().aspectRatio(contentMode: .fit)
                .opacity(phase.powered ? 1 : 0.75)
                .overlay { if phase.powered { ChargeLight(art: ui, level: max(0.02, min(1, soc / 100))) } }
                .accessibilityHidden(true)
        }
    }
}

private struct LockScreen: View {
    @Environment(\.activityFamily) private var family
    let context: ActivityViewContext<ChargeAttributes>
    var body: some View {
        let s = context.state, phase = s.phase(stale: context.isStale)
        if family == .small {
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: phase.symbol).font(.caption).foregroundStyle(phase.light)
                    Text("\(Fmt.num(s.soc)) %").font(.title3.weight(.semibold)).monospacedDigit()
                    Spacer(minLength: 0)
                    SpeedText(state: s, phase: phase).font(.caption.weight(.semibold))
                }
                if phase == .charging { Footline(state: s, phase: phase, seen: false) } else {
                    Text(phase.title).font(.caption.weight(.medium)).foregroundStyle(phase.color)
                }
            }
            .padding(10)
            .foregroundStyle(.white)
        } else {
            full(s, phase).padding(.horizontal, 16).padding(.vertical, 13)
        }
    }

    private func full(_ s: ChargeAttributes.ContentState, _ phase: ChargePhase) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline) {
                PhaseTitle(phase: phase, full: s.soc >= 99.5).font(.headline)
                Spacer(minLength: 8)
                SpeedText(state: s, phase: phase).font(.title3.weight(.semibold))
            }
            HStack(alignment: .bottom) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(context.attributes.station).font(.caption).foregroundStyle(Look.text2).lineLimit(1)
                    Level(state: s, phase: phase, size: 40)
                }
                Spacer(minLength: 8)
                LitCar(soc: s.soc, phase: phase).frame(height: 52)
            }
            BatteryCells(soc: s.soc, target: s.target, height: 13, gap: 3, lit: phase.powered, filling: phase == .charging)
            Footline(state: s, phase: phase)
        }
        .foregroundStyle(.white)
    }
}

/// Sous les cellules : ce qu'il faut faire ou l'heure de fin, puis les heures à ne pas manquer (débrancher, alarme posée).
private struct Footline: View {
    let state: ChargeAttributes.ContentState
    let phase: ChargePhase
    var seen = true
    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 12) {
                if let main { Text(main).foregroundStyle(phase == .stopped || phase == .silent ? phase.color : .white) }
                Spacer(minLength: 0)
                if seen, let a = AlarmNote.next { Hour(symbol: "alarm.fill", text: Fmt.clock(a)).accessibilityLabel("Alarme à \(Fmt.clock(a))") }
            }
            if let second { Text(second).foregroundStyle(Look.text2) }
        }
        .font(.caption.weight(.medium))
        .lineLimit(1)
        .minimumScaleFactor(0.85)
    }

    private var unplug: String? { state.unplugBy.flatMap { $0 > .now ? "Débrancher avant \(Fmt.clock($0))" : nil } }
    private var goal: String? {
        guard phase == .charging, let t = state.target, let e = state.etaTarget, e > .now else { return nil }
        return "\(t) % vers \(Fmt.clock(e))"
    }
    private var main: String? { phase == .ended ? unplug ?? phase.advice(seen: nil) : phase.advice(seen: state.seen) ?? goal ?? unplug }
    /// Petite (montre, CarPlay) : seulement l'heure limite, quand la première ligne dit déjà la fin de charge.
    private var second: String? {
        var p: [String] = []
        if let unplug, main != unplug { p.append(unplug) }
        if seen, phase == .charging, let d = state.seen { p.append("vérifié à \(Fmt.clock(d))") }
        return p.isEmpty ? nil : p.joined(separator: ", ").capitalizedFirstLetter
    }

    private struct Hour: View {
        let symbol: String
        let text: String
        var body: some View {
            HStack(spacing: 3) { Image(systemName: symbol).font(.system(size: 10, weight: .bold)); Text(text).monospacedDigit() }
                .foregroundStyle(.white)
        }
    }
}

#Preview("Charge", as: .content, using: ChargeAttributes(station: "Parking du Marché", dc: true)) {
    ChargeLiveActivity()
} contentStates: {
    ChargeAttributes.ContentState(soc: 53, status: "waiting", tone: "wait", startSOC: 53)
    ChargeAttributes.ContentState(soc: 64, target: 80, etaTarget: .now.addingTimeInterval(1500),
                                  unplugBy: .now.addingTimeInterval(2400), powerKW: 21.5, status: "charging", startSOC: 41, seen: .now)
    ChargeAttributes.ContentState(soc: 100, target: 100, unplugBy: .now.addingTimeInterval(2400), status: "ended", startSOC: 41)
    ChargeAttributes.ContentState(soc: 53, status: "waiting", tone: "bad", startSOC: 53)
    ChargeAttributes.ContentState(soc: 61, status: "silent", tone: "warn", startSOC: 53, seen: .now.addingTimeInterval(-2400))
}
