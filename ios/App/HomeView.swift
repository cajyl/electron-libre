import SwiftUI

/// L'onglet Voiture, tableau de bord : le titre et le sous-titre de la barre d'iOS, la voiture et son reflet, la
/// batterie, le mot du jour (ou la charge en cours), les commandes en verre, les mesures, puis un rappel de chaque
/// autre onglet (ma borne, le prochain trajet, le mois) qui l'ouvre d'un toucher. Standards d'iOS 26 (10/12/2026).
struct HomeView: View {
    @Environment(Store.self) private var store
    @State private var station: Station?
    @State private var charge = false

    var body: some View {
        NavigationStack {
            let g = store.glance ?? (store.error == nil ? nil : Server.cached)
            // tant qu'aucune relève n'a échoué, une nouvelle est en route ; `now` avance à chaque relève : les âges aussi
            let now = store.now, brief = g?.phrase(at: now, loading: store.error == nil)
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    if !store.configured && store.glance == nil {
                        Welcome { store.showSettings = true }
                    } else if let g {
                        Hero(g: g, now: now)
                        // avant tout le reste : ce qui suit date peut-être d'il y a des heures (24/12/2026)
                        if let e = store.error { ErrorBanner(text: e) { store.showSettings = true } }
                        // la voiture n'est plus relevée : on dit pourquoi et quoi faire (16/12/2026)
                        if let h = g.health, h.needsAttention, let t = h.text { HealthBanner(text: t) }
                        // le mot du jour (en charge : l'objectif et l'heure) ; en roulant, la ligne utile du trajet
                        if let brief { BriefLine(brief: brief) }
                        // les boutons disent aussi où ça en est : pas de ligne qui le répète dessous (22/12/2026)
                        Controls(limit: g.limit_pct, car: g.car, seen: g.aged(g.car.gps_age_min, at: now))
                        // sous les commandes, des lignes simples comme l'appli Tesla : pas de cadres (10/12/2026)
                        InfoRows(g: g, openStation: { station = $0 }, openCharge: { charge = true })
                    } else if let e = store.error {
                        ErrorBanner(text: e) { store.showSettings = true }
                    } else if store.loading {
                        ProgressView().frame(maxWidth: .infinity, minHeight: 300)
                    }
                }
                .padding(.horizontal, Look.margin)
                .padding(.bottom, 40)
            }
            .scrollIndicators(.hidden)
            .modifier(PinnedWeather(g: store.configured || store.glance != nil ? g : nil))
            .background(Showroom())
            .navigationTitle(g?.name ?? (store.configured ? "" : "Électron libre"))
            .navigationSubtitle(g.map { Self.subtitle($0, at: now, charging: brief?.tone == "charge") } ?? "")
            // le grand titre sur la ligne de la barre : sans vide au-dessus, et le même à chaque ouverture (22/12/2026)
            .toolbarTitleDisplayMode(.inlineLarge)
            .toolbar { CarMenuItem(store: store) }
            .refreshable { await store.refresh() }
            .sheet(item: $station) { s in
                StationSheet(s: s)
                    .presentationDetents([.medium, .large])
            }
            .sheet(isPresented: $charge) {
                ChargeSheet().environment(store).presentationDetents([.medium, .large])
            }
        }
    }

    /// Sous le titre : où en est la voiture, où elle est, l'âge du relevé.
    static func subtitle(_ g: Glance, at now: Date, charging: Bool) -> String {
        var parts: [String] = []
        // en charge, le mot du jour le dit déjà en grand, avec l'heure ; sans nouvelle, on n'en dit rien
        if g.car.plugged == true, !charging, let p = g.phase(at: now), p != .silent { parts.append(p == .charging ? "En charge" : "Branchée") }
        if let p = g.car.place { parts.append(p) }
        if let a = g.aged(g.car.age_min, at: now) { parts.append(a < 2 ? "relevé à l'instant" : "relevé il y a \(Age.text(a))") }
        return parts.joined(separator: ", ").capitalizedFirstLetter
    }
}

// ---- le fond : le noir d'iOS, un projecteur neutre en haut (la voiture se détache), aucune lueur de couleur
struct Showroom: View {
    var body: some View {
        ZStack {
            Color.black
            RadialGradient(colors: [Color.white.opacity(0.09), .clear], center: .init(x: 0.5, y: 0.12),
                           startRadius: 0, endRadius: 380)
        }
        .ignoresSafeArea()
    }
}

/// Dehors, à la voiture : la température, le temps qu'il fait et ce qui arrive. Posée sous le titre et fixe comme lui :
/// quand on tire pour rafraîchir, seule la voiture descend (Augustin, 22/12/2026). Quand on fait défiler, elle s'efface
/// avec le haut de la page.
private struct PinnedWeather: ViewModifier {
    let g: Glance?
    /// De combien la page est remontée, borné : au-delà la ligne est déjà partie, plus rien à redessiner.
    @State private var scrolled: CGFloat = 0

    private var text: String? {
        guard let g, let t = g.weather?.temp ?? g.car.outside_temp else { return nil }
        return (["\(Fmt.num(t)) °C"] + [g.weather?.label, g.weather?.trend].compactMap { $0 }).joined(separator: ", ")
    }

    func body(content: Content) -> some View {
        content
            .onScrollGeometryChange(for: CGFloat.self) { min(40, max(0, $0.contentOffset.y + $0.contentInsets.top)) } action: { _, y in scrolled = y }
            .safeAreaInset(edge: .top, spacing: 0) {
                if let text {
                    Label(text, systemImage: g?.weather?.symbol ?? "thermometer.medium")
                        .font(.subheadline).foregroundStyle(Look.text2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Look.margin)
                        .padding(.bottom, 26)  // de l'air avant le toit de la voiture
                        .offset(y: -scrolled)
                        .opacity(1 - scrolled / 24)
                        .allowsHitTesting(false)
                }
            }
    }
}

// ---- le héros : la voiture et son reflet, le pourcentage et l'autonomie, la jauge
private struct Hero: View {
    let g: Glance
    let now: Date
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        let on = g.phase(at: now) == .charging
        VStack(alignment: .leading, spacing: 6) {
            CarPicture(soc: g.car.soc, limit: g.limit_pct, charging: on)
                .id(Store.shared.epoch)  // un autre serveur : sa voiture, pas le dessin de la précédente
                .overlay(alignment: .topTrailing) { ChargePill(g: g, now: now) }  // au-dessus du capot, là où l'image est vide
            // en très grand texte, l'autonomie passe sous le % au lieu de pousser l'écran
            let line = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 4))
            line {
                DisplayNumber(value: Fmt.num(g.car.soc), unit: "%")
                if !type.isAccessibilitySize { Spacer() }
                VStack(alignment: type.isAccessibilitySize ? .leading : .trailing, spacing: 2) {
                    Text("\(Fmt.num(g.car.range_km)) km").font(.title3.weight(.regular)).monospacedDigit()
                    Text("d'autonomie").font(.footnote).foregroundStyle(Look.text2)
                }
            }
            LightLine(soc: g.car.soc, height: 7, charging: on)
                .overlay(alignment: .leading) { LimitMark(limit: g.limit_pct) }
                .padding(.top, 2)
        }
        .accessibilityElement(children: .combine)
    }
}

/// Sur la voiture, une fois branchée : la vitesse, la seule question qui compte (« si je suis en 7, je ne m'inquiète
/// pas », 22/12/2026), et sinon où elle en est : attend le courant, aucun courant, sans nouvelle, terminée.
private struct ChargePill: View {
    let g: Glance
    let now: Date
    var body: some View {
        if let c = g.charge, let phase = g.phase(at: now) {
            let slow = phase == .charging && c.speed_tone == "bad"
            // une vitesse ne se dit que si le courant passe, ou devrait passer
            let v = (phase == .silent ? nil : c.speedText) ?? phase.title
            HStack(spacing: 6) {
                Image(systemName: phase.symbol).foregroundStyle(slow ? AnyShapeStyle(Look.red) : phase.light)
                Text(v).monospacedDigit().foregroundStyle(.white)
            }
            .font(.subheadline.weight(.semibold))
            .padding(.horizontal, 12).padding(.vertical, 7)
            .glassEffect(.regular, in: .capsule)
            .dynamicTypeSize(...DynamicTypeSize.accessibility1)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(phase == .charging ? "Vitesse de charge : \(v)" : phase.title)
        }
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

/// Le rendu officiel de la voiture, gardé par le serveur, posé sur un sol noir où il se reflète. Sans rendu (mode démo,
/// voiture que Renault n'illustre pas) : la voiture dessinée de l'appli web (ios/tools/dessin_voiture.mjs).
///
/// Pendant une charge, elle se remplit de lumière jusqu'au niveau de la batterie, pile au-dessus de la jauge, et une onde
/// la parcourt : au premier coup d'œil, on sait que ça charge (idée de l'appli My Renault montrée par Augustin le
/// 22/12/2026, dans notre matière). Seulement quand le courant passe vraiment ; immobile si « Réduire les animations ».
struct CarPicture: View {
    /// Laquelle : celle de l'écran, sauf dans le garage.
    var car: Int
    var soc: Double? = nil
    var limit: Int? = nil
    var charging = false
    /// Pendant le réglage de la limite : jusqu'où la charge irait, d'une lumière plus sourde que ce qu'elle a déjà.
    var pick: Int? = nil
    @State private var art: CarArt?

    init(car: Int = Server.car, soc: Double? = nil, limit: Int? = nil, charging: Bool = false, pick: Int? = nil) {
        self.car = car; self.soc = soc; self.limit = limit; self.charging = charging; self.pick = pick
        _art = State(initialValue: Self.ready[Server.isDemo ? 0 : car])
    }

    var body: some View {
        Group {
            if let art {
                let ratio = art.full.size.height / max(1, art.full.size.width)
                let g = art.ground  // ligne des pneus, en fraction de la hauteur
                GeometryReader { geo in
                    let w = geo.size.width, h = w * ratio, body = h * g
                    ZStack(alignment: .top) {
                        // le sol, éclairé sous la voiture comme un plateau de showroom : sans lui, le reflet d'une
                        // voiture sombre se perd dans le noir (retour d'Augustin du 10/12/2026)
                        Rectangle()
                            .fill(EllipticalGradient(stops: [.init(color: .white.opacity(0.12), location: 0),
                                                             .init(color: .white.opacity(0.04), location: 0.55),
                                                             .init(color: .clear, location: 1)],
                                                     center: .center, startRadiusFraction: 0, endRadiusFraction: 0.5))
                            .frame(width: w * 1.3, height: body * 1.0)
                            .offset(y: body * 0.5)
                            .allowsHitTesting(false)
                        // le reflet : la voiture retournée sous la ligne des pneus, nette près du sol, qui s'efface
                        Image(uiImage: art.body).resizable().frame(width: w, height: body)
                            .overlay { if charging { ChargeLight(art: art.cut, level: level, wave: false) } else if pick != nil { choice(art) } }
                            .scaleEffect(x: 1, y: -1)
                            .mask(LinearGradient(stops: [.init(color: .white.opacity(0.62), location: 0),
                                                         .init(color: .white.opacity(0.22), location: CarArt.reflection * 0.45),
                                                         .init(color: .clear, location: CarArt.reflection)],
                                                 startPoint: .top, endPoint: .bottom))
                            .frame(width: w, height: body * CarArt.reflection, alignment: .top)
                            .clipped()
                            .offset(y: body)
                        // l'ombre de contact sous les pneus, qui pose la voiture sur le sol
                        Ellipse().fill(Color.black.opacity(0.75))
                            .frame(width: w * 0.86, height: body * 0.07)
                            .blur(radius: 6)
                            .offset(y: body * 0.965)
                        Image(uiImage: art.full).resizable().frame(width: w, height: h)
                        if charging {
                            ChargeLight(art: art.cut, level: level, wave: true).frame(width: w, height: body)
                            if let limit, limit < 100 { LimitLine(limit: limit).frame(width: w, height: body) }
                        } else if pick != nil {
                            choice(art).frame(width: w, height: body)
                        }
                    }
                    .frame(width: w, height: body * (1 + CarArt.reflection), alignment: .top)
                }
                .aspectRatio(1 / (ratio * art.ground * (1 + CarArt.reflection)), contentMode: .fit)
            } else {
                Color.clear.aspectRatio(2, contentMode: .fit)  // sa place, dès la première image : rien ne saute quand elle arrive
            }
        }
        .frame(maxWidth: .infinity)
        // serveur en panne à l'ouverture : on redemande l'image à chaque nouvelle relève, jusqu'à l'avoir
        .task(id: art == nil ? Store.shared.glance?.updated_at ?? "" : "là") { await load() }
        .accessibilityHidden(true)
    }

    private var level: CGFloat { max(0.02, min(1, (soc ?? 0) / 100)) }

    private func choice(_ art: CarArt) -> some View {
        // chaque couche redessine la voiture : on ne garde de chacune que sa part
        GeometryReader { geo in
            if let pick, Double(pick) > soc ?? 0 {
                ChargeLight(art: art.cut, level: CGFloat(pick) / 100).opacity(0.5)
                    .mask(alignment: .leading) { Rectangle().frame(width: geo.size.width * CGFloat(pick) / 100) }
            }
            if soc != nil {
                ChargeLight(art: art.cut, level: level)
                    .mask(alignment: .leading) { Rectangle().frame(width: geo.size.width * level) }
            }
        }
    }

    private static func file(_ car: Int) -> URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent(car == 1 ? "voiture-droite.png" : "voiture-\(car)-droite.png")
    }

    /// Découper l'image coûte cher : une fois par voiture suffit (0 : le dessin de la démonstration).
    private static var ready: [Int: CarArt] = [:]
    /// Compte les changements de serveur : une découpe commencée avant ne se range pas dans les voitures d'après.
    private static var round = 0

    /// Un autre serveur : ses voitures portent les mêmes numéros, pas les mêmes photos.
    static func forget() {
        for car in 1...99 { if let f = file(car) { try? FileManager.default.removeItem(at: f) } }
        LiveCar.forget()
        ready = ready.filter { $0.key == 0 }
        round += 1
    }

    /// Le dessin de la démonstration, ou la photo gardée de cette voiture, découpée hors du fil de l'écran : l'appli restait noire
    /// à l'ouverture le temps de la découpe (24/12/2026).
    private static func kept(_ car: Int) async -> CarArt? {
        if Server.isDemo { return await drawing() }
        if let a = ready[car] { return a }
        let at = round
        guard let f = file(car), let d = try? Data(contentsOf: f), let ui = UIImage(data: d) else { return nil }
        let art = await cut(ui)
        guard at == round else { return nil }
        ready[car] = art
        if car == Server.mine { LiveCar.save(art, ifMissing: true) }
        return art
    }

    /// « Ma voiture » a changé : l'écran verrouillé et la Dynamic Island montrent la nouvelle.
    static func deposit(_ car: Int) async {
        let api = API(car: car)
        var art = await kept(car)
        if art == nil, let d = try? await api.image("droite"), let ui = UIImage(data: d) {
            if let f = file(car) { try? d.write(to: f) }
            art = await cut(ui)
            guard api.isCurrent else { return }
            ready[car] = art
        }
        guard api.isCurrent, car == Server.mine else { return }   // un autre serveur ou une autre voiture suivie, pendant l'attente
        if art == nil { art = await drawing() }
        guard api.isCurrent else { return }
        LiveCar.save(art)
    }

    private func load() async {
        guard art == nil || Server.isDemo else { return }  // jamais la voiture d'un ancien serveur dans la démo
        let demo = Server.isDemo
        if let a = await Self.kept(car) {
            if demo == Server.isDemo { art = a }
            return
        }
        do {
            let api = API(car: car), d = try await api.image("droite")
            guard let ui = UIImage(data: d) else { return }
            if let f = Self.file(car) { try? d.write(to: f) }
            let cut = await Self.cut(ui)
            guard api.isCurrent else { return }   // la clé retirée pendant le détourage : `forget` est déjà passé
            art = cut
            Self.ready[car] = art
            if car == Server.mine { LiveCar.save(art) }
        } catch APIError.http(404, _) {
            art = await Self.drawing()
        } catch {}  // hors ligne : on réessaiera, sans montrer une autre voiture que la sienne
    }

    /// Le détourage parcourt chaque point de l'image : hors du fil de l'écran.
    private static func cut(_ ui: UIImage) async -> CarArt? { await Task.detached(priority: .userInitiated) { CarArt(ui) }.value }

    private static func drawing() async -> CarArt? {
        if ready[0] == nil, let ui = UIImage(named: "VoitureDessin") { ready[0] = await cut(ui) }
        return ready[0]
    }
}

/// Jusqu'où la charge ira : un pointillé sur la voiture, à l'aplomb du petit trait de la jauge.
private struct LimitLine: View {
    let limit: Int
    var body: some View {
        GeometryReader { geo in
            let x = geo.size.width * CGFloat(limit) / 100
            Path { p in p.move(to: CGPoint(x: x, y: geo.size.height * 0.3)); p.addLine(to: CGPoint(x: x, y: geo.size.height)) }
                .stroke(.white.opacity(0.5), style: StrokeStyle(lineWidth: 1, dash: [3, 4]))
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

// ---- le mot du jour
private struct BriefLine: View {
    let brief: Glance.Brief
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                // en charge : un éclair de lumière devant la phrase, qui reste blanche (16/12/2026)
                if brief.tone == "charge" { Image(systemName: "bolt.fill").foregroundStyle(Look.energyGlyph).accessibilityHidden(true) }
                Text(brief.title.unbreakable).foregroundStyle(Look.tone(brief.tone))
            }
            .font(.title3.weight(.medium))
            if let d = brief.detail { Text(d.unbreakable).font(.subheadline).foregroundStyle(Look.text2) }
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
                Label(title, systemImage: systemImage ?? "circle").font(.subheadline.weight(.semibold))
                    .foregroundStyle(Look.text2)
            }
            content
        }
        .padding(Look.inset)
        .frame(maxWidth: .infinity, alignment: .leading)
        .panel()
    }
}

// ---- la charge en cours
struct ChargeCard: View {
    let c: Glance.Charge
    let soc: Double?
    let power: Double?

    var body: some View {
        Plate(title: c.stationName ?? "Charge", systemImage: c.dc == true ? "bolt.fill" : "powerplug.fill") {
            HStack(alignment: .firstTextBaseline) {
                if let t = c.target_pct {
                    Text("\(t) %").font(.title2.weight(.semibold)).monospacedDigit()
                    if let eta = c.eta_target { Text("vers \(Fmt.hm(eta))").font(.body).foregroundStyle(Look.text2) }
                }
                Spacer()
                if let p = power { Text(Glance.Charge.kw(p)).font(.body.weight(.medium)).monospacedDigit() }
            }
            if c.stuck {
                Text("La borne ne donne pas de courant : change de prise, ou de borne.").font(.subheadline).foregroundStyle(Look.red)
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
                Text("100 % vers \(Fmt.hm(full))").font(.footnote).foregroundStyle(Look.text2)
            }
        }
    }
}

// ---- les commandes : la clim (jamais lancée d'un seul toucher : une feuille la confirme), la limite de charge
private struct Controls: View {
    @Environment(Store.self) private var store
    let limit: Int?
    let car: Glance.Car
    /// L'âge de sa position, à l'instant.
    let seen: Double?
    @State private var climate = false
    @State private var limiting = false
    @State private var find = false
    @Environment(\.openURL) private var openURL
    @Environment(\.dynamicTypeSize) private var type

    /// La clim : son état quand elle tourne ou qu'un ordre est en route, sinon la température de l'habitacle.
    private var climateDetail: String? {
        if car.climateStoppable, let l = car.hvac_label { return l.capitalizedFirstLetter }
        return car.inside_temp.map { "\(Fmt.num($0)) °C dedans" }
    }

    /// Où est la voiture et de quand date sa position (elle l'envoie surtout en se garant), puis ce que valent feux et klaxon.
    private var findMessage: String {
        var parts: [String] = []
        if let p = car.place, let f = p.first { parts.append(f.uppercased() + p.dropFirst()) }
        if let a = seen { parts.append(a < 2 ? "position relevée à l'instant" : "position relevée il y a \(Age.text(a))") }
        let head = parts.isEmpty ? "" : parts.joined(separator: ", ") + ". "
        return head + "La voiture répond en quelques secondes, parfois plus si elle dort."
    }

    var body: some View {
        // en très grand texte, une commande par ligne : trois colonnes coupaient les mots
        let line = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            : AnyLayout(HStackLayout(alignment: .top, spacing: 14))
        line {
            RoundControl(title: "Clim", detail: climateDetail, systemImage: car.climateOn ? "fan.fill" : "fan",
                         active: car.climateOn) { climate = true }
            RoundControl(title: "Limite", detail: limit.map { "\($0) %" } ?? "inconnue", systemImage: "battery.75percent",
                         active: false) { limiting = true }
            // retrouver la voiture : jamais d'un seul toucher (le klaxon s'entend dans toute la rue)
            RoundControl(title: "Retrouver", detail: seen.map { $0 < 2 ? "vue à l'instant" : "vue il y a \(Age.text($0))" },
                         systemImage: "mappin.and.ellipse", active: false) { find = true }
                .confirmationDialog("Retrouver la voiture", isPresented: $find, titleVisibility: .visible) {
                    if let lat = car.lat, let lon = car.lon {
                        // lien public de Google Maps, sans clé ni frais : son appli l'ouvre si elle est installée (21/12/2026)
                        if let u = URL(string: "https://www.google.com/maps/search/?api=1&query=" + String(format: "%.6f,%.6f", lat, lon)) {
                            Button("Voir sur Google Maps") { openURL(u) }
                        }
                        if let u = URL(string: "https://maps.apple.com/?daddr=\(lat),\(lon)&dirflg=w") {
                            Button("Itinéraire à pied") { openURL(u) }
                        }
                    }
                    Button("Faire clignoter les feux") { Task { await store.findCar(horn: false) } }
                    Button("Klaxonner") { Task { await store.findCar(horn: true) } }
                    Button("Annuler", role: .cancel) {}
                } message: {
                    Text(findMessage)
                }
        }
        .sheet(isPresented: $climate) {
            ClimateSheet().environment(store)
                .presentationDetents([.medium, .large])
        }
        .sheet(isPresented: $limiting) {
            LimitSheet(store.glance).environment(store)
                .presentationDetents([.fraction(0.8), .large])
                .presentationDragIndicator(.visible)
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
    @State private var program: ProgramEdit?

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
                    Text("\(Fmt.num(temp)) °C").font(Look.display(52)).monospacedDigit()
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
                            Text("Je pars à \(Fmt.clock(leave))").glassCapsule()
                        }
                        .buttonStyle(Pressable())
                        .disabled(busy)
                    }
                    Text("Elle se met à \(Fmt.num(temp)) °C juste avant, si le temps le demande.")
                        .font(.footnote).foregroundStyle(Look.text2)
                    if let p = store.programs, p.items.count < p.max {
                        Button("Souvent à cette heure ? En faire un programme") {
                            program = ProgramEdit(draft: ProgramDraft(time: Clock.hm(leave), temperature: temp))
                        }
                        .font(.subheadline.weight(.semibold)).foregroundStyle(.white)
                    }
                }
                .padding(.top, 8)

                if let plan = store.climate {
                    if !plan.planned.isEmpty || !plan.departures.isEmpty { planned(plan) }
                    auto(plan)
                }
            }
            .padding(.horizontal, Look.margin).padding(.top, 28).padding(.bottom, 30)
        }
        .scrollIndicators(.hidden)
        .task {
            async let programs: Void? = try? store.loadPrograms()
            try? await store.loadClimate()
            _ = await programs
        }
        .sheet(item: $program) { e in ProgramSheet(edit: e, target: temp).environment(store) }
    }

    // ---- ce qui est prévu : chaque lancement, avec « Pas cette fois »
    private func planned(_ plan: ClimatePlan) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Prévu").font(.headline)
            VStack(spacing: 0) {
                ForEach(Array(plan.planned.enumerated()), id: \.element.key) { k, p in
                    if k > 0 { Divider().overlay(Look.hairline).padding(.leading, 16) }
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: "fan").foregroundStyle(Look.energyGlyph).padding(.top, 2)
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
                    Text("Avant chaque départ connu (\(calendar)tes trajets), la voiture est prête quand tu pars, sans rien demander.")
                        .font(.footnote).foregroundStyle(Look.text2)
                }
            }
            .tint(Look.toggle)
            Text("Elle ne chauffe que s'il fait moins de \(Fmt.num(plan.heat_below_c)) °C dehors, et ne climatise qu'au-dessus de \(Fmt.num(plan.cool_above_c)) °C. Une notification arrive avant, pour dire « Pas cette fois ».")
                .font(.footnote).foregroundStyle(Look.text2)
        }
        .padding(16)
        .panel()
    }

    /// Le calendrier relié, par son nom ; rien sans calendrier.
    private var calendar: String {
        guard let t = store.trips, t.calendar_connected else { return "" }
        return (t.calendar_name.map { "ton calendrier « \($0) »" } ?? "ton calendrier") + ", "
    }

    private func addDeparture() async {
        let hhmm = String(format: "%02d:%02d", Calendar.current.component(.hour, from: leave), Calendar.current.component(.minute, from: leave))
        do {
            let r = try await API().addDeparture(hhmm, temperature: temp)
            store.climate = r.plan
            store.toast = r.detail
        } catch { store.toast = error.shown }
    }

    private func skip(_ p: ClimatePlan.Planned, _ plan: ClimatePlan) async {
        do {
            if p.manual, let id = Int(p.key.split(separator: ":")[1].dropFirst(3)) {
                store.climate = try await API().removeDeparture(id)
            } else {
                store.climate = try await API().skipClimate(p.key)
            }
        } catch { store.toast = error.shown }
    }

    private func setAuto(_ on: Bool) async {
        do {
            store.climate = try await API().setClimateAuto(on)
            store.toast = on ? "Mode auto : la voiture sera prête avant chaque départ connu" : "Mode auto coupé"
        } catch { store.toast = error.shown }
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

private struct RoundControl: View {
    let title: String
    let detail: String?
    let systemImage: String
    let active: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) { RoundLabel(title: title, detail: detail, systemImage: systemImage, active: active) }
            .buttonStyle(Pressable())
    }
}

/// Une commande : le rond de verre, son nom, et où ça en est.
private struct RoundLabel: View {
    let title: String
    let detail: String?
    let systemImage: String
    let active: Bool
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        let big = type.isAccessibilitySize
        let stack = big ? AnyLayout(HStackLayout(spacing: 16)) : AnyLayout(VStackLayout(spacing: 8))
        stack {
            Image(systemName: systemImage).font(.system(size: 22, weight: .light)).foregroundStyle(.white)
                .frame(width: 64, height: 64)
                // le verre d'iOS 26 ; traversé par la lumière de l'énergie quand la commande est active (clim en marche)
                .glassEffect(active ? .regular.tint(Look.charge.opacity(0.7)).interactive() : .regular.interactive(),
                             in: .circle)
            VStack(alignment: big ? .leading : .center, spacing: 1) {
                Text(title).font(.subheadline.weight(.medium)).foregroundStyle(.white)
                if let detail {
                    Text(detail.unbreakable).font(.footnote).foregroundStyle(Look.text2)
                        .lineLimit(big ? nil : 2).multilineTextAlignment(big ? .leading : .center)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: big ? .leading : .center)
        .accessibilityElement(children: .combine)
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

/// Sous les commandes, des lignes simples posées sur le fond, comme l'appli Tesla et les listes d'iOS, et seulement ce
/// qui n'est pas déjà dit plus haut (22/12/2026) : la borne où elle charge, ma borne, le prochain trajet, le mois, le
/// compteur. Un toucher ouvre la fiche ou l'onglet. Les données viennent du préchargement fait à l'ouverture.
private struct InfoRows: View {
    @Environment(Store.self) private var store
    let g: Glance
    let openStation: (Station) -> Void
    let openCharge: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            if store.inCharge, let c = g.charge {
                charging(c)
                Sep()
            }
            if let f = g.favorites?.stations, !f.isEmpty, let first = f.first(where: { $0.plugs != nil }), first.plugs?.isEmpty == false {
                MyStations(favs: g.favorites!, seen: g.stationsSeen, now: store.now, open: { id in
                    if let s = (store.stations ?? []).first(where: { $0.id_station == id }) { openStation(s) } else { store.goTo = .bornes }
                })
                Sep()
            } else if !chargingAtFavorite {
                borne
                Sep()
            }
            trajet
            Sep()
            mois
            Sep()
            ShortcutRow(icon: "gauge.with.needle", label: "Compteur", title: "", sub: "",
                        value: g.car.mileage_km.map { "\(Fmt.num($0)) km" }, unit: nil, action: nil)
        }
    }

    /// Elle charge sur ma borne : la ligne de la charge la montre déjà.
    private var chargingAtFavorite: Bool { store.inCharge && g.charge?.station != nil && g.charge?.station == g.favorite?.name }

    // ---- la charge en cours : la borne, l'heure limite, la puissance (l'objectif et son heure sont dans le mot du jour)
    private func charging(_ c: Glance.Charge) -> some View {
        var parts: [String] = []
        if let phase = g.phase(at: store.now), phase != .charging {
            return ShortcutRow(icon: phase.symbol, tint: phase.light, label: c.stationName ?? "Branchée", title: "",
                               sub: phase.advice(seen: g.lastNews) ?? "Branchée", unit: nil, action: openCharge)
        }
        // la vitesse est sur la voiture : ici, ce qu'il faut en penser
        if c.speed_tone == "ok" { parts.append("vitesse normale pour cette borne") } else if let n = c.speedNote { parts.append(n.lowercasedFirst) }
        if g.brief.tone != "charge", let t = c.target_pct { parts.append("\(t) %" + (c.eta_target.map { " vers \(Fmt.hm($0))" } ?? "")) }
        if g.brief.tone != "charge", let u = c.unplug_by { parts.append("débrancher avant \(Fmt.hm(u))") }
        return ShortcutRow(icon: c.dc == true ? "bolt.fill" : "powerplug.fill", tint: AnyShapeStyle(Look.energyGlyph),
                           label: c.stationName ?? "Charge", title: "", sub: parts.joined(separator: ", ").capitalizedFirstLetter,
                           value: c.speedText == nil ? g.car.power_kw.map(Glance.Charge.kw) : nil, unit: nil, action: openCharge)
    }

    // ---- ma borne : la favorite que le serveur juge la meilleure à portée, sinon la meilleure autour
    @ViewBuilder private var borne: some View {
        let near = store.stations ?? []
        if let f = g.favorite {
            let full = near.first { $0.id_station == f.id_station }
            ShortcutRow(icon: "ev.charger", label: "Ma borne", title: f.name,
                        sub: freeText(f.free, f.total) + (f.distance_km.map { ", à \(Dist.text($0))" } ?? ""),
                        value: f.eur_kwh.map(Fmt.kwh), unit: (f.eur_kwh ?? 0) == 0 ? nil : "le kWh",
                        lit: f.free > 0) {
                if let full { openStation(full) } else { store.goTo = .bornes }
            }
        } else if let s = near.first(where: { $0.reliability_label != "à éviter" }) {
            ShortcutRow(icon: "ev.charger", label: "Autour de la voiture", title: s.name,
                        sub: (s.free.flatMap { f in s.total.map { freeText(f, $0) } } ?? "\(s.dc ? "Rapide" : "Lente") \(Fmt.num(s.max_kw)) kW")
                            + (s.distance_km.map { ", à \(Dist.text($0))" } ?? ""),
                        value: s.eur_kwh.map(Fmt.kwh), unit: (s.eur_kwh ?? 0) == 0 ? nil : "le kWh",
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
                        sub: Fmt.short(t.depart, dayOnly: t.all_day == true) + (t.kmText.map { ", \($0)" } ?? ""),
                        pill: v) { store.goTo = .trajets }
        } else if let n = g.next_trip, Fmt.date(n.depart).map({ $0 > store.now }) ?? true {
            ShortcutRow(icon: "point.topleft.down.to.point.bottomright.curvepath", label: "Prochain trajet", title: n.title,
                        sub: Fmt.short(n.depart, dayOnly: n.all_day == true)) { store.goTo = .trajets }
        } else if let f = store.trips?.forecast, let a = Fmt.date(f.advise) {
            ShortcutRow(icon: "battery.25percent", label: "Prochaine recharge", title: Self.evening(a),
                        sub: f.pct_per_day.map { "À ton rythme, \(Fmt.num($0, 1)) % par jour" } ?? "À ton rythme",
                        value: nil, unit: nil) { store.goTo = .trajets }
        } else {
            // pas encore reçus n'est pas « aucun »
            let known = store.trips != nil
            ShortcutRow(icon: "point.topleft.down.to.point.bottomright.curvepath", label: "Trajets",
                        title: known ? "Aucun grand trajet prévu" : store.error == nil ? "Chargement…" : "Pas encore reçus de ton serveur",
                        sub: known ? calendarHint : "") { store.goTo = .trajets }
        }
    }

    private var calendarHint: String {
        guard let t = store.trips, t.calendar_connected else { return "Ajoute-les dans Trajets" }
        return (t.calendar_name.map { "Ton calendrier « \($0) »" } ?? "Ton calendrier") + " les annonce ici"
    }

    static func evening(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return "Brancher ce soir" }
        if Calendar.current.isDateInTomorrow(d) { return "Brancher demain soir" }
        return "Brancher \(Fmt.dayName(d)) soir"
    }

    // ---- le mois en cours : ce qu'a coûté la recharge, et la conso
    @ViewBuilder private var mois: some View {
        let m = store.months[Store.thisMonth]
        let name = BilanView.monthName(Store.thisMonth).capitalizedFirst
        if let m {
            ShortcutRow(icon: "chart.bar", label: name,
                        title: m.eur.map { "\(Fmt.eur($0, 0)) de recharge" } ?? "\(Fmt.num(m.kwh)) kWh rechargés",
                        sub: "\(m.charges_count) recharge\(m.charges_count > 1 ? "s" : "")" + (m.eur_kwh.map { ", \(Fmt.eur($0))/kWh" } ?? ""),
                        value: m.kwh_100.map { Fmt.num($0, 1) }, unit: m.kwh_100 == nil ? nil : "kWh/100") { store.goTo = .bilan }
        } else {
            ShortcutRow(icon: "chart.bar", label: name, title: "Le bilan du mois", sub: "Coût, conso, recharges") { store.goTo = .bilan }
        }
    }
}

/// « Mes bornes » en une vue (22/12/2026 : « j'ai dû faire le tour du quartier pour vérifier ») : chaque favorite, et pour
/// chaque type de prise, libre, occupée, douteuse ou sans état. L'état se rafraîchit à la demande.
struct MyStations: View {
    @Environment(Store.self) private var store
    let favs: Glance.Favorites
    let seen: Date?
    let now: Date
    let open: (String) -> Void
    @State private var busy = false
    @Environment(\.dynamicTypeSize) private var type

    private var age: String? {
        guard let seen else { return nil }
        let a = max(0, now.timeIntervalSince(seen) / 60)
        return a < 2 ? "à l'instant" : "il y a \(Age.text(a))"
    }
    /// Trop vieux pour dire « libre » : les pastilles s'éteignent.
    private var old: Bool { seen.map { now.timeIntervalSince($0) > Glance.Favorites.staleAfter } == true }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 16) {
                // pas d'icône ici : chaque borne a déjà la sienne, allumée ou éteinte
                Text("Mes bornes").font(.headline)
                Spacer(minLength: 8)
                Button { Task { await refresh() } } label: {
                    HStack(spacing: 6) {
                        if let age { Text(age) }
                        if busy { ProgressView().controlSize(.small) } else { Image(systemName: "arrow.clockwise") }
                    }
                    .font(.footnote).foregroundStyle(.secondary)
                    .frame(minHeight: 44).contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(busy)
                .accessibilityLabel("Rafraîchir l'état de mes bornes" + (age.map { ", vu \($0)" } ?? ""))
            }
            .padding(.vertical, -10)
            ForEach(favs.stations.prefix(4)) { f in
                Button { open(f.id_station) } label: {
                    let mark: PlugMark = old ? .sans_etat : .of(f.plugs ?? [])
                    HStack(spacing: 12) {
                        PlugBadge(mark: mark, size: 32)
                        VStack(alignment: .leading, spacing: 3) {
                            // en très gros caractères, la distance et le prix passent sous le nom, qui était coupé
                            let big = type.isAccessibilitySize
                            let line = big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 3)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
                            line {
                                Text(f.name).font(.body).lineLimit(big ? nil : 1).foregroundStyle(mark.off || old ? .secondary : .primary)
                                if !big { Spacer(minLength: 8) }
                                Text([f.distance_km.map(Dist.text), f.eur_kwh.map { $0 == 0 ? "gratuite" : Fmt.eur($0) }].compactMap { $0 }.joined(separator: ", "))
                                    .font(.footnote).foregroundStyle(.secondary).monospacedDigit()
                            }
                            PlugLine(plugs: f.plugs ?? [], closed: old)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.vertical, 12)
    }

    private func refresh() async {
        busy = true
        defer { busy = false }
        await store.recheckStations()
    }
}

/// Une ligne, comme celles de l'appli Tesla et des listes d'iOS : le pictogramme à gauche (blanc, bleu quand ça
/// tourne), le titre, la précision en gris, à droite une valeur ou une étiquette, le chevron quand on peut l'ouvrir.
private struct ShortcutRow: View {
    let icon: String
    var tint: AnyShapeStyle = AnyShapeStyle(.primary)
    let label: String
    let title: String
    let sub: String
    var value: String? = nil
    var unit: String? = nil
    var pill: (String, Color)? = nil
    var lit = false
    let action: (() -> Void)?
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        if let action {
            Button(action: action) { content(chevron: true) }.buttonStyle(.plain)
        } else {
            content(chevron: false)
        }
    }

    private func content(chevron: Bool) -> some View {
        HStack(alignment: .center, spacing: 16) {
            Image(systemName: icon).font(.title3.weight(.light)).foregroundStyle(tint)
                .frame(width: 28)
                .overlay(alignment: .topTrailing) {
                    if lit { Circle().fill(Look.charge).frame(width: 7, height: 7).offset(x: 3, y: -2) }
                }
            VStack(alignment: .leading, spacing: 2) {
                Text(label).font(.body)
                let line = title.isEmpty ? sub : sub.isEmpty ? title : "\(title), \(sub.prefix(1).lowercased() + sub.dropFirst())"
                if !line.isEmpty { Text(line.unbreakable).font(.subheadline).foregroundStyle(.secondary).lineLimit(type.isAccessibilitySize ? nil : 2) }
                if type.isAccessibilitySize { end }  // en très grand texte, la valeur passe dessous au lieu d'écraser le titre
            }
            Spacer(minLength: 8)
            if !type.isAccessibilitySize { end }
            if chevron {
                Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 13)
        .contentShape(Rectangle())
    }

    @ViewBuilder private var end: some View {
        if let pill {
            Pill(text: pill.0, color: pill.1)
        } else if let value {
            VStack(alignment: type.isAccessibilitySize ? .leading : .trailing, spacing: 1) {
                Text(value).font(.body).monospacedDigit().foregroundStyle(.secondary)
                if let unit { Text(unit).font(.caption).foregroundStyle(.secondary) }
            }
        }
    }
}

/// Le filet entre deux lignes : fin, il commence au texte (après le pictogramme), comme dans iOS.
private struct Sep: View {
    var body: some View { Divider().overlay(Look.hairline).padding(.leading, 44) }
}

private struct Welcome: View {
    @Environment(Store.self) private var store
    let open: () -> Void
    @State private var scan = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Ta voiture, sa batterie et ses bornes, sur ton propre serveur. Pour commencer, relie cet iPhone : sur le serveur, Plus, Appareils, « Relier un iPhone », puis vise le QR code.")
                .font(.body).foregroundStyle(Look.text2)
            Button("Scanner le QR code du serveur") { scan = true }.buttonStyle(GlowButton()).padding(.top, 8)
            Button { Task { await store.enterDemo() } } label: { Text("Essayer avec des données d'exemple").glassCapsule() }
                .buttonStyle(Pressable())
            Button("Saisir l'adresse et la clé à la main", action: open)
                .font(.footnote).foregroundStyle(Look.text2).frame(maxWidth: .infinity)
        }
        .padding(.top, 12)
        .sheet(isPresented: $scan) { PairingScanner().environment(store) }
    }
}

private struct HealthBanner: View {
    let text: String
    var body: some View {
        Plate {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "exclamationmark.triangle").foregroundStyle(.white)
                Text(text).font(.subheadline).textSelection(.enabled)   // la commande se copie
            }
        }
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

/// Un message bref, en haut de l'écran : le temps de le lire, puis il s'en va.
private struct Toast: View {
    @Environment(Store.self) private var store
    var body: some View {
        ZStack(alignment: .top) {
            Color.clear
            if let t = store.toast {
                Text(t)
                    .font(.subheadline.weight(.medium)).multilineTextAlignment(.center)
                    .padding(.horizontal, 18).padding(.vertical, 12)
                    .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                    .padding(.top, 8).padding(.horizontal, Look.margin)
                    .transition(.move(edge: .top).combined(with: .opacity))
                    .task(id: t) {
                        try? await Task.sleep(for: .seconds(max(3, Double(t.count) / 15)))
                        guard !Task.isCancelled else { return }
                        store.toast = nil
                    }
            }
        }
        .animation(.spring(response: 0.35, dampingFraction: 1), value: store.toast)
    }
}

/// Sa fenêtre : posé dans l'écran, une feuille ouverte (limite, clim, trajet) le cachait. Au-dessus des feuilles, sous le verrou
/// Face ID ; elle laisse passer les touchers, et VoiceOver dit le message (24/12/2026).
@MainActor
final class ToastWindow {
    static let shared = ToastWindow()
    private var window: UIWindow?

    func show(_ text: String?) {
        guard let text else {
            Task { try? await Task.sleep(for: .seconds(0.5)); if Store.shared.toast == nil { window?.isHidden = true } }
            return
        }
        if window == nil, let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            let w = UIWindow(windowScene: scene)
            w.windowLevel = .normal + 1
            w.isUserInteractionEnabled = false
            w.overrideUserInterfaceStyle = .dark
            let host = UIHostingController(rootView: Toast().environment(Store.shared))
            host.view.backgroundColor = .clear
            w.rootViewController = host
            window = w
        }
        window?.isHidden = false
        AccessibilityNotification.Announcement(text).post()
    }
}

extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}
