// L'icône de l'appli (iPhone et montre), dessinée ici pour pouvoir la refaire à l'identique :
//   swift ios/Icone/generer.swift ios/Assets.xcassets/AppIcon.appiconset/icon-1024.png
// Carré plein sans transparence (iOS et watchOS arrondissent eux-mêmes), fond noir éclairé au centre, l'éclair blanc
// centré sur sa boîte englobante, un halo du bleu de l'appli (Look.charge). Refaite le 10/12/2026 : l'éclair était
// 57 px au-dessus du centre, avec un trait gris dessous.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let size = 1024
let out = CommandLine.arguments.dropFirst().first ?? "icon-1024.png"
let p3 = CGColorSpace(name: CGColorSpace.displayP3)!
let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0, space: p3,
                    bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
// repère en haut à gauche, comme une image
ctx.translateBy(x: 0, y: CGFloat(size))
ctx.scaleBy(x: 1, y: -1)

// le fond : presque noir, une lumière douce au centre
let bg = CGGradient(colorsSpace: p3, colors: [CGColor(colorSpace: p3, components: [0.13, 0.145, 0.17, 1])!,
                                               CGColor(colorSpace: p3, components: [0.02, 0.022, 0.03, 1])!] as CFArray,
                    locations: [0, 1])!
ctx.setFillColor(CGColor(colorSpace: p3, components: [0.02, 0.022, 0.03, 1])!)
ctx.fill(CGRect(x: 0, y: 0, width: size, height: size))
ctx.drawRadialGradient(bg, startCenter: CGPoint(x: 512, y: 470), startRadius: 0,
                       endCenter: CGPoint(x: 512, y: 512), endRadius: 720, options: [.drawsAfterEndLocation])

// l'éclair (le dessin d'origine), centré et un peu agrandi
let raw: [CGPoint] = [CGPoint(x: 541, y: 256), CGPoint(x: 579, y: 256), CGPoint(x: 512, y: 408), CGPoint(x: 628, y: 408),
                      CGPoint(x: 464, y: 655), CGPoint(x: 500, y: 470), CGPoint(x: 392, y: 470)]
let minX = raw.map(\.x).min()!, maxX = raw.map(\.x).max()!, minY = raw.map(\.y).min()!, maxY = raw.map(\.y).max()!
let scale: CGFloat = 1.08
let cx = (minX + maxX) / 2, cy = (minY + maxY) / 2
let bolt = CGMutablePath()
bolt.addLines(between: raw.map { CGPoint(x: 512 + ($0.x - cx) * scale, y: 512 + ($0.y - cy) * scale) })
bolt.closeSubpath()

// le halo bleu, puis l'éclair blanc par-dessus
let blue = CGColor(colorSpace: p3, components: [0.08, 0.53, 1.0, 0.75])!
for (blur, alpha) in [(CGFloat(90), CGFloat(0.55)), (36, 0.6)] {
    ctx.saveGState()
    ctx.setShadow(offset: .zero, blur: blur, color: blue.copy(alpha: alpha))
    ctx.addPath(bolt)
    ctx.setFillColor(CGColor(colorSpace: p3, components: [0.95, 0.96, 0.97, 1])!)
    ctx.fillPath()
    ctx.restoreGState()
}
ctx.addPath(bolt)
ctx.setFillColor(CGColor(colorSpace: p3, components: [0.96, 0.965, 0.975, 1])!)
ctx.fillPath()

let img = ctx.makeImage()!
let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: out) as CFURL, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dest, img, nil)
precondition(CGImageDestinationFinalize(dest))
print("icône écrite : \(out)")
