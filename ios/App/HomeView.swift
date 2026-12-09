import SwiftUI

/// L'onglet Voiture, tableau de bord : la voiture sous son projecteur, la batterie en ligne de lumière, le mot du jour
/// (ou la charge en cours), les commandes, les mesures en grand (dedans, dehors, compteur), puis un rappel de chaque
/// autre onglet (ma borne, le prochain trajet, le mois) qui l'ouvre d'un toucher.
struct HomeView: View {
    @Environment(Store.self) private var store
    @State private var station: Station?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    if !store.configured && store.glance == nil {
                        Welcome { store.showSettings = true }
                    } else if let g = store.glance ?? (store.error == nil ? nil : Server.cached) {
                        Hero(g: g)
                        if let c = g.charge, g.car.plugged == true || g.car.charging == true {
                            ChargeCard(c: c, soc: g.car.soc, power: g.car.power_kw)
                        } else {
                            BriefLine(brief: g.brief)
                        }
                        Controls(limit: g.limit_pct, car: g.car)
                        Readings(g: g)
                        Shortcuts(g: g) { station = $0 }
                    } else if store.loading {
                        ProgressView().frame(maxWidth: .infinity, minHeight: 300)
                    }
                    if let e = store.error { ErrorBanner(text: e) { store.showSettings = true } }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 40)
            }
            .scrollIndicators(.hidden)
            .background(Showroom())
            .overlay {
                // le contenu s'efface sous la barre d'état au lieu de passer sous l'heure
                GeometryReader { geo in
                    let top = geo.safeAreaInsets.top  // la hauteur de la barre d'état (la zone n'est pas ignorée ici)
                    LinearGradient(stops: [.init(color: .black, location: 0), .init(color: .black.opacity(0.85), location: 0.65),
                                           .init(color: .black.opacity(0), location: 1)], startPoint: .top, endPoint: .bottom)
                        .frame(height: top + 18)
                        .offset(y: -top)
                }
                .allowsHitTesting(false)
            }
            .refreshable { await store.refresh() }
            .toolbarBackground(.hidden, for: .navigationBar)
            .sheet(item: $station) { s in
                StationSheet(s: s)
                    .presentationDetents([.medium, .large])
                    .presentationBackground(.ultraThinMaterial)
            }
        }
    }
}

// ---- le fond : noir, un projecteur en haut, la lumière bleue qui monte du sol quand la voiture charge
private struct Showroom: View {
    @Environment(Store.self) private var store
    var body: some View {
        let charging = store.glance?.car.charging == true
        ZStack {
            Color.black
            RadialGradient(colors: [Color.white.opacity(0.10), .clear], center: .init(x: 0.5, y: -0.05),
                           startRadius: 0, endRadius: 420)
            RadialGradient(colors: [Look.charge.opacity(charging ? 0.22 : 0.07), .clear], center: .init(x: 0.5, y: 0.34),
                           startRadius: 0, endRadius: 260)
        }
        .ignoresSafeArea()
    }
}

// ---- le héros : nom, photo officielle et reflet, gros pourcentage, ligne de lumière
private struct Hero: View {
    let g: Glance

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(g.name)
                .font(.system(size: 34, weight: .bold))
                .tracking(0.4)
            Text(subtitle).font(.subheadline).foregroundStyle(Look.text2)
            CarPicture(plugged: g.car.plugged == true, charging: g.car.charging == true)
                .padding(.vertical, 8)
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(Fmt.num(g.car.soc))
                    .font(.system(size: 76, weight: .thin))
                    .monospacedDigit()
                    .tracking(-1.5)
                    .contentTransition(.numericText())
                Text("%").font(.system(size: 28, weight: .light)).foregroundStyle(Look.text2)
                Spacer()
                VStack(alignment: .trailing, spacing: 2) {
                    Text("\(Fmt.num(g.car.range_km)) km").font(.title3.weight(.medium)).monospacedDigit()
                    Text("d'autonomie").font(.caption).foregroundStyle(Look.text2)
                }
            }
            LightLine(soc: g.car.soc, height: 5)
                .overlay(alignment: .leading) { LimitMark(limit: g.limit_pct) }
                .padding(.top, 4)
        }
        .accessibilityElement(children: .combine)
    }

    private var subtitle: String {
        var parts: [String] = []
        if g.car.charging == true { parts.append("En charge") } else if g.car.plugged == true { parts.append("Branchée") }
        if let p = g.car.place { parts.append(p) }
        if let a = g.car.age_min { parts.append(a < 2 ? "relevé à l'instant" : "relevé il y a \(Age.text(a))") }
        return parts.joined(separator: ", ")
    }
}

/// La limite de charge, petit trait sur la ligne de lumière.
private struct LimitMark: View {
    let limit: Int?
    var body: some View {
        GeometryReader { geo in
            if let l = limit, l < 100 {
                Rectangle().fill(Color.white.opacity(0.55)).frame(width: 1.5, height: 12)
                    .offset(x: geo.size.width * CGFloat(l) / 100, y: -4)
            }
        }
        .allowsHitTesting(false)
    }
}

enum Age {
    static func text(_ minutes: Double) -> String {
        if minutes < 60 { return "\(Int(minutes)) min" }
        let h = Int(minutes / 60)
        return h < 48 ? "\(h) h" : "\(h / 24) jours"
    }
}

/// Le rendu officiel de la voiture, gardé par le serveur, posé sur un sol noir où il se reflète.
private struct CarPicture: View {
    let plugged: Bool
    let charging: Bool
    @State private var art: CarArt? = CarPicture.cachedArt()

    var body: some View {
        Group {
            if let art {
                let ratio = art.full.size.height / max(1, art.full.size.width)
                let g = art.ground  // ligne des pneus, en fraction de la hauteur
                GeometryReader { geo in
                    let w = geo.size.width, h = w * ratio
                    ZStack(alignment: .top) {
                        // le reflet : la voiture jusqu'aux pneus, retournée sous la ligne du sol, qui s'efface vite
                        Image(uiImage: art.body).resizable().frame(width: w, height: h * g)
                            .scaleEffect(x: 1, y: -1)
                            .mask(LinearGradient(stops: [.init(color: .white.opacity(0.28), location: 0),
                                                         .init(color: .clear, location: 0.30)],
                                                 startPoint: .top, endPoint: .bottom))
                            .frame(width: w, height: h * g * 0.30, alignment: .top)
                            .clipped()
                            .offset(y: h * g)
                        // la voiture avec son ombre douce, par-dessus ; le halo de charge déborde librement
                        Image(uiImage: art.full).resizable().frame(width: w, height: h)
                            .shadow(color: charging ? Look.charge.opacity(0.5) : .clear, radius: 26, y: 6)
                    }
                    .frame(width: w, height: h * g * 1.30, alignment: .top)
                }
                .aspectRatio(1 / (ratio * art.ground * 1.30), contentMode: .fit)
                .padding(.horizontal, 6)
            } else {
                Color.clear.frame(height: 10)
            }
        }
        .frame(maxWidth: .infinity)
        .task { await load() }
        .accessibilityHidden(true)
    }

    private static var file: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?.appendingPathComponent("voiture-droite.png")
    }

    private static func cachedArt() -> CarArt? {
        guard let f = file, let d = try? Data(contentsOf: f), let ui = UIImage(data: d) else { return nil }
        return CarArt(ui)
    }

    private func load() async {
        guard art == nil, let d = try? await API().image("droite"), let ui = UIImage(data: d) else { return }
        if let f = Self.file { try? d.write(to: f) }
        art = CarArt(ui)
    }
}

/// Le rendu préparé : sans marges transparentes, et la ligne où les pneus touchent le sol.
struct CarArt {
    let full: UIImage
    let body: UIImage
    let ground: CGFloat

    init?(_ source: UIImage) {
        guard let cg = source.cgImage else { return nil }
        let w = cg.width, h = cg.height
        var px = [UInt8](repeating: 0, count: w * h)
        guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w, space: CGColorSpaceCreateDeviceGray(),
                                  bitmapInfo: CGImageAlphaInfo.alphaOnly.rawValue) else { return nil }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        // les marges : tout ce qui n'est pas transparent (ombre douce comprise) ; le sol : le dernier rang bien opaque
        var minX = w, minY = h, maxX = -1, maxY = -1, solid = -1
        for y in 0..<h {
            var opaque = 0
            for x in 0..<w {
                let a = px[y * w + x]
                if a > 12 { minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y) }
                if a > 245 { opaque += 1 }
            }
            if opaque > w / 50 { solid = y }
        }
        guard maxX > minX, maxY > minY, solid > minY,
              let full = cg.cropping(to: CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)),
              let body = cg.cropping(to: CGRect(x: minX, y: minY, width: maxX - minX + 1, height: solid - minY + 1)) else { return nil }
        self.full = UIImage(cgImage: full)
        self.body = UIImage(cgImage: body)
        self.ground = CGFloat(solid - minY + 1) / CGFloat(maxY - minY + 1)
    }
}

// ---- le mot du jour
private struct BriefLine: View {
    let brief: Glance.Brief
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            let c = Look.tone(brief.tone)
            Text(brief.title).font(.title3.weight(.semibold)).foregroundStyle(c).glow(c, radius: 6, on: c == Look.charge)
            if let d = brief.detail { Text(d).font(.subheadline).foregroundStyle(Look.text2) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// ---- une plaque de verre fumé
struct Plate<Content: View>: View {
    var title: String?
    var systemImage: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title {
                Label(title, systemImage: systemImage ?? "circle").font(.footnote.weight(.semibold))
                    .foregroundStyle(Look.text2)
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous)
            .strokeBorder(LinearGradient(colors: [.white.opacity(0.16), .white.opacity(0.03)],
                                         startPoint: .top, endPoint: .bottom), lineWidth: 1))
    }
}

// ---- la charge en cours
struct ChargeCard: View {
    let c: Glance.Charge
    let soc: Double?
    let power: Double?

    var body: some View {
        Plate(title: c.station ?? "Charge", systemImage: c.dc == true ? "bolt.fill" : "powerplug.fill") {
            HStack(alignment: .firstTextBaseline) {
                if let t = c.target_pct {
                    Text("\(t) %").font(.title2.weight(.semibold)).monospacedDigit()
                    if let eta = c.eta_target { Text("vers \(Fmt.hm(eta))").font(.body).foregroundStyle(Look.text2) }
                }
                Spacer()
                if let p = power { Text("\(Fmt.num(p, 1)) kW").font(.body.weight(.medium)).monospacedDigit() }
            }
            if let u = c.unplug_by {
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "clock.badge.exclamationmark").foregroundStyle(.white)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Débrancher avant \(Fmt.hm(u))").font(.body.weight(.semibold))
                        if let r = c.unplug_reason { Text(r).font(.footnote).foregroundStyle(Look.text2) }
                    }
                }
            }
            if let full = c.eta_full, c.target_pct != 100 {
                Text("100 % vers \(Fmt.hm(full))").font(.footnote).foregroundStyle(Look.text3)
            }
        }
    }
}

// ---- les commandes : la clim (jamais lancée d'un seul toucher : une feuille la confirme), la limite de charge
private struct Controls: View {
    @Environment(Store.self) private var store
    let limit: Int?
    let car: Glance.Car
    @State private var climate = false
    @State private var find = false
    @Environment(\.openURL) private var openURL

    var body: some View {
        HStack(spacing: 14) {
            RoundControl(title: car.climateTitle, systemImage: car.climateOn ? "fan.fill" : "fan",
                         active: car.climateOn, busy: false) { climate = true }
            Menu {
                ForEach([80, 90, 100], id: \.self) { p in
                    Button { Task { await store.setLimit(p) } } label: {
                        if p == limit { Label("\(p) %", systemImage: "checkmark") } else { Text("\(p) %") }
                    }
                }
            } label: {
                RoundLabel(title: "Limite \(limit.map { "\($0) %" } ?? "?")", systemImage: "battery.75percent",
                           active: false, busy: false)
            }
            // retrouver la voiture : jamais d'un seul toucher (le klaxon s'entend dans toute la rue)
            RoundControl(title: "Retrouver", systemImage: "headlight.high.beam", active: false, busy: false) { find = true }
                .confirmationDialog("Retrouver la voiture", isPresented: $find, titleVisibility: .visible) {
                    Button("Faire clignoter les feux") { Task { await store.findCar(horn: false) } }
                    Button("Klaxonner") { Task { await store.findCar(horn: true) } }
                    if let lat = car.lat, let lon = car.lon,
                       let u = URL(string: "https://maps.apple.com/?daddr=\(lat),\(lon)&dirflg=w") {
                        Button("Itinéraire à pied") { openURL(u) }
                    }
                    Button("Annuler", role: .cancel) {}
                } message: {
                    Text("La voiture répond en quelques secondes, parfois plus si elle dort.")
                }
        }
        .sheet(isPresented: $climate) {
            ClimateSheet().environment(store)
                .presentationDetents([.medium, .large])
                .presentationBackground(.ultraThinMaterial)
        }
    }
}

/// La clim de la voiture : elle chauffe ou refroidit l'habitacle jusqu'à la température choisie (Renault
/// « hvac-start »). On choisit, puis on lance ; si elle tourne, on peut l'arrêter.
struct ClimateSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @AppStorage("clim.temp") private var temp = 21.0
    @State private var busy = false
    @State private var leave = ClimateSheet.inAnHour()

    var body: some View {
        let car = store.glance?.car
        let on = car?.climateOn == true
        let stoppable = car?.climateStoppable == true
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Climatisation").font(.title2.weight(.bold))
                    Text(context(car, on)).font(.subheadline).foregroundStyle(Look.text2)
                }
                HStack(spacing: 28) {
                    RoundIcon("minus", label: "Moins chaud") { temp = max(16, temp - 1) }
                    Text("\(Fmt.num(temp)) °C").font(.system(size: 52, weight: .thin)).monospacedDigit()
                        .contentTransition(.numericText()).frame(minWidth: 150)
                    RoundIcon("plus", label: "Plus chaud") { temp = min(26, temp + 1) }
                }
                .frame(maxWidth: .infinity)
                .sensoryFeedback(.selection, trigger: temp)
                Button {
                    busy = true
                    Task { await store.startClimate(temp); busy = false; dismiss() }
                } label: {
                    if busy { ProgressView().tint(.white) } else { Text(on ? "Relancer à \(Fmt.num(temp)) °C" : "Lancer maintenant") }
                }
                .buttonStyle(GlowButton())
                .disabled(busy)
                if stoppable {
                    Button {
                        busy = true
                        Task { await store.stopClimate(); busy = false; dismiss() }
                    } label: {
                        Text(car?.hvac_state == "stopping" ? "Renvoyer l'arrêt" : "Arrêter la clim").glassCapsule()
                    }
                    .buttonStyle(Pressable())
                    .disabled(busy)
                }

                // ---- la voiture prête au départ : l'esprit du projet
                VStack(alignment: .leading, spacing: 10) {
                    Text("Prépare-la pour un départ").font(.headline)
                    HStack(spacing: 12) {
                        DatePicker("Heure de départ", selection: $leave, displayedComponents: .hourAndMinute)
                            .labelsHidden()
                            .environment(\.locale, Locale(identifier: "fr_FR"))
                        Button {
                            busy = true
                            Task { await addDeparture(); busy = false }
                        } label: {
                            Text("Je pars à \(Fmt.hm(ISO8601DateFormatter().string(from: leave)))").glassCapsule()
                        }
                        .buttonStyle(Pressable())
                        .disabled(busy)
                    }
                    Text("Elle se met à \(Fmt.num(temp)) °C juste avant, si le temps le demande.")
                        .font(.footnote).foregroundStyle(Look.text3)
                }
                .padding(.top, 8)

                if let plan = store.climate {
                    if !plan.planned.isEmpty || !plan.departures.isEmpty { planned(plan) }
                    auto(plan)
                }
            }
            .padding(.horizontal, 24).padding(.top, 28).padding(.bottom, 30)
        }
        .scrollIndicators(.hidden)
        .task { try? await store.loadClimate() }
    }

    // ---- ce qui est prévu : chaque lancement, avec « Pas cette fois »
    private func planned(_ plan: ClimatePlan) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Prévu").font(.headline)
            VStack(spacing: 0) {
                ForEach(Array(plan.planned.enumerated()), id: \.element.key) { k, p in
                    if k > 0 { Divider().overlay(Look.hairline).padding(.leading, 16) }
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: "fan").foregroundStyle(Look.charge).glow().padding(.top, 2)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(p.title).font(.body.weight(.semibold)).lineLimit(2)
                            Text("Départ \(Fmt.short(p.depart).lowercased()) : clim à \(Fmt.hm(p.start))"
                                 + (p.temp.map { ", \(Fmt.num($0)) °C visés" } ?? "") + (p.why.map { " (\($0))" } ?? ""))
                                .font(.subheadline).foregroundStyle(Look.text2)
                            Button(p.manual ? "Retirer ce départ" : "Pas cette fois") { Task { await skip(p, plan) } }
                                .font(.subheadline.weight(.semibold)).foregroundStyle(.white).padding(.top, 4)
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 16).padding(.vertical, 12)
                }
                if plan.planned.isEmpty {
                    ForEach(plan.departures) { d in
                        HStack {
                            Text("\(d.title), \(Fmt.short(d.depart).lowercased()) : rien à lancer, il ne fait ni froid ni chaud")
                                .font(.subheadline).foregroundStyle(Look.text2)
                            Spacer()
                            Button("Retirer") { Task { store.climate = try? await API().removeDeparture(d.id) } }
                                .font(.subheadline.weight(.semibold))
                        }
                        .padding(.horizontal, 16).padding(.vertical, 12)
                    }
                }
            }
            .panel()
        }
    }

    // ---- le mode auto
    private func auto(_ plan: ClimatePlan) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: Binding(get: { plan.auto }, set: { v in Task { await setAuto(v) } })) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Mode auto").font(.headline)
                    Text("Avant chaque départ connu (ton calendrier « Charge Voiture », tes trajets), la voiture est prête quand tu pars, sans rien demander.")
                        .font(.footnote).foregroundStyle(Look.text2)
                }
            }
            .tint(Look.charge)
            Text("Elle ne chauffe que s'il fait moins de \(Fmt.num(plan.heat_below_c)) °C dehors, et ne climatise qu'au-dessus de \(Fmt.num(plan.cool_above_c)) °C. Une notification arrive avant, pour dire « Pas cette fois ».")
                .font(.footnote).foregroundStyle(Look.text3)
        }
        .padding(16)
        .panel()
    }

    private func addDeparture() async {
        let hhmm = String(format: "%02d:%02d", Calendar.current.component(.hour, from: leave), Calendar.current.component(.minute, from: leave))
        do {
            let r = try await API().addDeparture(hhmm, temperature: temp)
            store.climate = r.plan
            store.toast = r.detail
        } catch { store.toast = error.localizedDescription }
    }

    private func skip(_ p: ClimatePlan.Planned, _ plan: ClimatePlan) async {
        do {
            if p.manual, let id = Int(p.key.split(separator: ":")[1].dropFirst(3)) {
                store.climate = try await API().removeDeparture(id)
            } else {
                store.climate = try await API().skipClimate(p.key)
            }
        } catch { store.toast = error.localizedDescription }
    }

    private func setAuto(_ on: Bool) async {
        do {
            store.climate = try await API().setClimateAuto(on)
            store.toast = on ? "Mode auto : la voiture sera prête avant chaque départ connu" : "Mode auto coupé"
        } catch { store.toast = error.localizedDescription }
    }

    static func inAnHour() -> Date {
        let d = Date().addingTimeInterval(3600)
        let m = Calendar.current.component(.minute, from: d)
        return Calendar.current.date(byAdding: .minute, value: (5 - m % 5) % 5, to: d) ?? d
    }

    private func context(_ c: Glance.Car?, _ on: Bool) -> String {
        var p: [String] = []
        if let t = c?.inside_temp { p.append("\(Fmt.num(t)) °C dans l'habitacle") }
        if let t = c?.outside_temp ?? store.glance?.weather?.temp { p.append("\(Fmt.num(t)) °C dehors") }
        var s = p.isEmpty ? "Température de l'habitacle inconnue" : p.joined(separator: ", ").capitalizedFirst
        if let l = c?.hvac_label { s += ".\nClim : " + l + "." } else if c?.hvac_state == nil, c?.hvac == "on" { s += ".\nClim en marche." }
        return s
    }
}

extension View {
    /// Un bouton secondaire : du verre cerné d'un filet, texte blanc.
    func glassCapsule() -> some View {
        font(.body.weight(.semibold)).frame(maxWidth: .infinity).padding(.vertical, 14)
            .background(Color.white.opacity(0.08), in: Capsule())
            .overlay(Capsule().strokeBorder(Look.hairline, lineWidth: 1))
    }
}

private struct RoundControl: View {
    let title: String
    let systemImage: String
    let active: Bool
    let busy: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) { RoundLabel(title: title, systemImage: systemImage, active: active, busy: busy) }
            .buttonStyle(Pressable())
            .disabled(busy)
    }
}

private struct RoundLabel: View {
    let title: String
    let systemImage: String
    let active: Bool
    let busy: Bool
    var body: some View {
        VStack(spacing: 8) {
            ZStack {
                // éteint : du verre cerné d'un filet, l'icône blanche ; actif : un rond allumé, pas un aplat
                if active { NeonDisc() } else {
                    Circle().fill(.ultraThinMaterial).overlay(Circle().strokeBorder(.white.opacity(0.14), lineWidth: 1))
                }
                if busy { ProgressView() } else {
                    Image(systemName: systemImage).font(.system(size: 22, weight: .regular)).foregroundStyle(.white)
                }
            }
            .frame(width: 64, height: 64)
            Text(title).font(.footnote).foregroundStyle(Look.text2).lineLimit(1)
        }
        .frame(maxWidth: .infinity)
    }
}

/// Le bouton s'enfonce dès le toucher, pas au relâcher.
struct Pressable: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.94 : 1)
            .animation(.spring(response: 0.25, dampingFraction: 1), value: configuration.isPressed)
    }
}

/// Les mesures, en grand : la température dedans (voiture), dehors (météo à la voiture), le compteur.
private struct Readings: View {
    let g: Glance

    var body: some View {
        HStack(spacing: 0) {
            cell(g.car.inside_temp.map { "\(Fmt.num($0)) °C" }, "dedans", "thermometer.medium")
            Divider().overlay(Look.hairline)
            if let t = g.car.outside_temp ?? g.weather?.temp {
                cell("\(Fmt.num(t)) °C", g.weather?.label ?? "dehors", g.weather?.symbol ?? "thermometer.low")
            } else {
                cell(nil, "dehors", "thermometer.low")
            }
            Divider().overlay(Look.hairline)
            cell(g.car.mileage_km.map { Fmt.num($0) }, "km au compteur", "road.lanes")
        }
        .fixedSize(horizontal: false, vertical: true)
        .panel()
    }

    private func cell(_ value: String?, _ label: String, _ icon: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Image(systemName: icon).font(.system(size: 15)).foregroundStyle(Look.text2).frame(height: 18)
            Text(value ?? "?").font(.title2.weight(.regular)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.7)
            Text(label).font(.footnote).foregroundStyle(Look.text2).lineLimit(1).minimumScaleFactor(0.85)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 14).padding(.vertical, 13)
        .accessibilityElement(children: .combine)
    }
}

/// Un rappel de chaque autre onglet, qui l'ouvre d'un toucher : ma borne (sa fiche), le prochain trajet ou la
/// prochaine recharge, le mois. Les données viennent du préchargement fait à l'ouverture.
private struct Shortcuts: View {
    @Environment(Store.self) private var store
    let g: Glance
    let openStation: (Station) -> Void

    var body: some View {
        VStack(spacing: 0) {
            borne
            Divider().overlay(Look.hairline).padding(.leading, 62)
            trajet
            Divider().overlay(Look.hairline).padding(.leading, 62)
            mois
        }
        .panel()
    }

    // ---- ma borne : la favorite que le serveur juge la meilleure à portée, sinon la meilleure autour
    @ViewBuilder private var borne: some View {
        let near = store.stations ?? []
        if let f = g.favorite {
            let full = near.first { $0.id_station == f.id_station }
            ShortcutRow(icon: "ev.charger", label: "Ma borne", title: f.name,
                        sub: freeText(f.free, f.total) + (f.distance_km.map { ", à \(Dist.text($0))" } ?? ""),
                        value: f.eur_kwh.map { "\(Fmt.num($0, 2)) €" }, unit: f.eur_kwh == nil ? nil : "le kWh",
                        lit: f.free > 0) {
                if let full { openStation(full) } else { store.goTo = .bornes }
            }
        } else if let s = near.first {
            ShortcutRow(icon: "ev.charger", label: "Autour de la voiture", title: s.name,
                        sub: (s.free.flatMap { f in s.total.map { freeText(f, $0) } } ?? "\(s.dc ? "Rapide" : "Lente") \(Fmt.num(s.max_kw)) kW")
                            + (s.distance_km.map { ", à \(Dist.text($0))" } ?? ""),
                        value: s.eur_kwh.map { "\(Fmt.num($0, 2)) €" }, unit: s.eur_kwh == nil ? nil : "le kWh",
                        lit: (s.free ?? 0) > 0) { openStation(s) }
        } else {
            ShortcutRow(icon: "ev.charger", label: "Bornes", title: "Les bornes autour de la voiture",
                        sub: "Choisis tes favorites depuis la fiche d'une borne") { store.goTo = .bornes }
        }
    }

    private func freeText(_ free: Int, _ total: Int) -> String {
        total <= 0 ? "État inconnu" : free > 0 ? "\(free) libre\(free > 1 ? "s" : "") sur \(total)" : "Toutes prises"
    }

    // ---- le prochain grand trajet et son verdict ; sinon, à ton rythme, quand rebrancher
    @ViewBuilder private var trajet: some View {
        if let t = store.trips?.trips.first {
            let v = Verdict.label(t)
            ShortcutRow(icon: "point.topleft.down.to.point.bottomright.curvepath", label: "Prochain trajet",
                        title: t.title + (t.leg == "aller" ? ", aller" : t.leg == "retour" ? ", retour" : ""),
                        sub: Fmt.short(t.depart) + (t.distance_km.map { ", \(Fmt.num($0)) km" } ?? ""),
                        pill: v) { store.goTo = .trajets }
        } else if let n = g.next_trip {
            ShortcutRow(icon: "point.topleft.down.to.point.bottomright.curvepath", label: "Prochain trajet", title: n.title,
                        sub: Fmt.short(n.depart)) { store.goTo = .trajets }
        } else if let f = store.trips?.forecast, let a = Fmt.date(f.advise) {
            ShortcutRow(icon: "battery.25percent", label: "Prochaine recharge", title: Self.evening(a),
                        sub: f.pct_per_day.map { "À ton rythme, \(Fmt.num($0, 1)) % par jour" } ?? "À ton rythme",
                        value: nil, unit: nil) { store.goTo = .trajets }
        } else {
            ShortcutRow(icon: "point.topleft.down.to.point.bottomright.curvepath", label: "Trajets",
                        title: "Aucun grand trajet prévu", sub: "Ton calendrier « Charge Voiture » les annonce ici") {
                store.goTo = .trajets
            }
        }
    }

    static func evening(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return "Brancher ce soir" }
        if Calendar.current.isDateInTomorrow(d) { return "Brancher demain soir" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "EEEE"
        return "Brancher \(f.string(from: d)) soir"
    }

    // ---- le mois en cours : ce qu'a coûté la recharge, et la conso
    @ViewBuilder private var mois: some View {
        let m = store.months[Store.thisMonth]
        let name = BilanView.monthName(Store.thisMonth).capitalizedFirst
        if let m {
            ShortcutRow(icon: "chart.bar", label: name,
                        title: m.eur.map { "\(Fmt.num($0)) € de recharge" } ?? "\(Fmt.num(m.kwh)) kWh rechargés",
                        sub: "\(m.charges_count) recharge\(m.charges_count > 1 ? "s" : "")" + (m.eur_kwh.map { ", \(Fmt.num($0, 2)) €/kWh" } ?? ""),
                        value: m.kwh_100.map { Fmt.num($0, 1) }, unit: m.kwh_100 == nil ? nil : "kWh/100") { store.goTo = .bilan }
        } else {
            ShortcutRow(icon: "chart.bar", label: name, title: "Le bilan du mois", sub: "Coût, conso, recharges") { store.goTo = .bilan }
        }
    }
}

/// Une ligne du tableau de bord : l'icône blanche cernée, de quoi il s'agit, l'essentiel, et à droite un chiffre ou un
/// verdict. Un toucher ouvre l'onglet (ou la fiche).
private struct ShortcutRow: View {
    let icon: String
    let label: String
    let title: String
    let sub: String
    var value: String? = nil
    var unit: String? = nil
    var pill: (String, Color)? = nil
    var lit = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(alignment: .center, spacing: 14) {
                Image(systemName: icon).font(.system(size: 15)).foregroundStyle(.white)
                    .frame(width: 34, height: 34)
                    .overlay(Circle().strokeBorder(Look.hairline, lineWidth: 1))
                    .overlay(alignment: .topTrailing) {
                        if lit { Circle().fill(Look.charge).frame(width: 8, height: 8).glow(radius: 5).offset(x: 1, y: -1) }
                    }
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).font(.footnote).foregroundStyle(Look.text2)
                    Text(title).font(.body.weight(.semibold)).lineLimit(2)
                    Text(sub).font(.subheadline).foregroundStyle(Look.text2).lineLimit(2)
                }
                Spacer(minLength: 6)
                if let pill {
                    Pill(text: pill.0, color: pill.1)
                } else if let value {
                    VStack(alignment: .trailing, spacing: 1) {
                        Text(value).font(.title3.weight(.regular)).monospacedDigit()
                        if let unit { Text(unit).font(.caption).foregroundStyle(Look.text2) }
                    }
                }
                Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(Look.text3)
            }
            .padding(.horizontal, 14).padding(.vertical, 12)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

extension View {
    /// Une plaque de verre cernée d'un filet (mesures, tableau de bord).
    func panel() -> some View {
        background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Look.hairline, lineWidth: 1))
    }
}

private struct Welcome: View {
    @Environment(Store.self) private var store
    let open: () -> Void
    @State private var scan = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Électron libre").font(.system(size: 34, weight: .bold))
            Text("Ta voiture, sa batterie et ses bornes, sur ton propre serveur. Pour commencer, relie cet iPhone : sur le serveur, Plus, Appareils, « Relier un iPhone », puis vise le QR code.")
                .font(.body).foregroundStyle(Look.text2)
            Button("Scanner le QR code du serveur") { scan = true }.buttonStyle(GlowButton()).padding(.top, 8)
            Button {
                Server.url = Server.demoURL
                store.epoch += 1
                Task { await store.refresh() }
            } label: { Text("Essayer avec des données d'exemple").glassCapsule() }
                .buttonStyle(Pressable())
            Button("Saisir l'adresse et la clé à la main", action: open)
                .font(.footnote).foregroundStyle(Look.text2).frame(maxWidth: .infinity)
        }
        .padding(.top, 60)
        .sheet(isPresented: $scan) { PairingScanner().environment(store) }
    }
}

private struct ErrorBanner: View {
    let text: String
    let fix: () -> Void
    var body: some View {
        Plate {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "exclamationmark.triangle").foregroundStyle(.white)
                VStack(alignment: .leading, spacing: 6) {
                    Text(text).font(.subheadline)
                    Button("Réglages", action: fix).font(.subheadline.weight(.semibold))
                }
            }
        }
    }
}

struct Toast: View {
    @Environment(Store.self) private var store
    var body: some View {
        if let t = store.toast {
            Text(t)
                .font(.subheadline.weight(.medium))
                .padding(.horizontal, 18).padding(.vertical, 12)
                .background(.thinMaterial, in: Capsule())
                .padding(.top, 8)
                .transition(.move(edge: .top).combined(with: .opacity))
                .task(id: t) {
                    try? await Task.sleep(for: .seconds(3))
                    withAnimation(.spring(response: 0.35, dampingFraction: 1)) { store.toast = nil }
                }
        }
    }
}

extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}
