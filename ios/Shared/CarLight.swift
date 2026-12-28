#if os(iOS)
import SwiftUI
import UIKit

/// La lumière dans la carrosserie : la teinte garde le modelé de la voiture (mode « couleur »), un peu de lumière la
/// réveille, et le bord du niveau est un trait net. Aucun halo : tout reste dans la silhouette.
///
/// `art` est la voiture détourée (`CarArt.cut`), jamais le rendu entier : son ombre au sol, noire et presque opaque, se
/// remplissait de bleu entre les roues (vu par Augustin le 22/12/2026).
struct ChargeLight: View {
    let art: UIImage
    let level: CGFloat
    var wave = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var shape: some View { Image(uiImage: art).resizable() }

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width, h = geo.size.height
            let tint = LinearGradient(stops: [.init(color: Look.chargeDeep, location: 0), .init(color: Look.charge, location: 0.75),
                                              .init(color: Look.chargeIce, location: 1)], startPoint: .leading, endPoint: .trailing)
            ZStack(alignment: .leading) {
                shape.frame(width: w, height: h)  // la voiture elle-même : les modes de fusion agissent sur elle
                Rectangle().fill(tint).frame(width: w * level).blendMode(.color)
                Rectangle().fill(tint).frame(width: w * level).opacity(0.30).blendMode(.plusLighter)
                Rectangle().fill(Look.chargeIce).frame(width: 1.5).offset(x: w * level - 1.5).opacity(0.9)
                if wave, !reduceMotion {
                    TimelineView(.animation(minimumInterval: 1 / 30)) { ctx in
                        // une onde toutes les 2,4 s : elle traverse en 1,1 s, puis la voiture se repose
                        let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2.4) / 1.1
                        let band = w * 0.34
                        if t < 1 {
                            LinearGradient(colors: [.clear, Look.chargeIce.opacity(0.75), .clear], startPoint: .leading, endPoint: .trailing)
                                .frame(width: band, height: h)
                                .offset(x: -band + (w + band) * t)
                                .frame(width: w, height: h, alignment: .leading)
                                // vive dans la part chargée, à peine visible au-delà
                                .mask(alignment: .leading) {
                                    HStack(spacing: 0) {
                                        Rectangle().frame(width: w * level)
                                        Rectangle().opacity(0.22)
                                    }
                                }
                                .blendMode(.plusLighter)
                        }
                    }
                }
            }
            .frame(width: w, height: h, alignment: .leading)
            .compositingGroup()
            .mask(shape)
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// Le rendu préparé : sans marges transparentes, la ligne où les pneus touchent le sol, et la voiture sans son ombre.
struct CarArt {
    /// La hauteur du reflet sous les pneus, en fraction de la voiture (10/12/2026 : 16 % à 30 % d'opacité ne se
    /// voyait pas, d'où un vide sous la voiture ; 45 %, plus marqué près des pneus, comme l'appli web).
    static let reflection: CGFloat = 0.45
    let full: UIImage
    let body: UIImage
    /// Au cadre de `body`, la voiture seule : carrosserie et roues, sans l'ombre peinte dessous par Renault.
    let cut: UIImage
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
              let body = cg.cropping(to: CGRect(x: minX, y: minY, width: maxX - minX + 1, height: solid - minY + 1)),
              let cut = Self.cutOut(body) else { return nil }
        self.full = UIImage(cgImage: full)
        self.body = UIImage(cgImage: body)
        self.cut = UIImage(cgImage: cut)
        self.ground = CGFloat(solid - minY + 1) / CGFloat(maxY - minY + 1)
    }

    /// La voiture est opaque, son ombre ne l'est jamais tout à fait (247 sur 255 au plus sombre, mesuré le 22/12/2026) :
    /// on garde ce qui est plein, avec un bord adouci d'un pixel pour ne pas dessiner d'escalier.
    private static func cutOut(_ cg: CGImage) -> CGImage? {
        let w = cg.width, h = cg.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let solid = (0..<w * h).map { px[$0 * 4 + 3] > 250 }
        for y in 0..<h {
            for x in 0..<w {
                let i = y * w + x
                var near = 0
                if solid[i] {
                    // hors de l'image compte comme plein : les pneus, coupés au ras du sol, restent nets
                    for dy in -1...1 {
                        for dx in -1...1 {
                            let nx = x + dx, ny = y + dy
                            if nx < 0 || ny < 0 || nx >= w || ny >= h || solid[ny * w + nx] { near += 1 }
                        }
                    }
                }
                for c in 0..<4 { px[i * 4 + c] = UInt8(Int(px[i * 4 + c]) * near / 9) }
            }
        }
        return ctx.makeImage()
    }
}

/// La voiture pour l'écran verrouillé et la Dynamic Island : la sienne, préparée par l'appli et déposée dans le dossier
/// partagé avec les widgets ; sinon la voiture dessinée. Petite exprès : iOS refuse une activité dont l'image est plus
/// grande que l'écran où elle s'affiche.
enum LiveCar {
    static let pixels: CGFloat = 600

    private static var file: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: Server.group)?
            .appendingPathComponent("voiture-detouree.png")  // l'ancienne, voiture-activite.png, portait l'ombre
    }

    static func save(_ art: CarArt?, ifMissing: Bool = false) {
        guard let art, let file, !(ifMissing && FileManager.default.fileExists(atPath: file.path)) else { return }
        try? FileManager.default.removeItem(at: file.deletingLastPathComponent().appendingPathComponent("voiture-activite.png"))
        let ratio = art.cut.size.height / max(1, art.cut.size.width)
        let size = CGSize(width: pixels, height: (pixels * ratio).rounded())
        let f = UIGraphicsImageRendererFormat()
        f.scale = 1
        let small = UIGraphicsImageRenderer(size: size, format: f).image { _ in art.cut.draw(in: CGRect(origin: .zero, size: size)) }
        try? small.pngData()?.write(to: file, options: .atomic)
    }

    /// Un autre serveur : sans photo de sa voiture, l'écran verrouillé gardait celle d'avant (24/12/2026).
    static func forget() { if let file { try? FileManager.default.removeItem(at: file) } }

    static func image() -> UIImage? {
        if !Server.isDemo, let file, let d = try? Data(contentsOf: file), let ui = UIImage(data: d) { return ui }
        return UIImage(named: "VoitureActivite")
    }
}
#endif
