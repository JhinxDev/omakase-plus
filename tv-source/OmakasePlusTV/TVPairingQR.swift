import CoreImage.CIFilterBuiltins
import SwiftUI
import UIKit

struct TVPairingQR: View {
    let url: URL
    private static let sharedContext = CIContext()
    @State private var renderedImage: UIImage?

    var body: some View {
        Group {
            if let image = renderedImage ?? makeImage() {
                Image(uiImage: image).resizable().interpolation(.none)
                    .frame(width: 400, height: 400)
                    .padding(36)
                    .background(.white, in: .rect(cornerRadius: 32))
                    .accessibilityLabel("QR code for Omakase Plus Apple TV setup")
            }
        }
        .task(id: url) {
            renderedImage = makeImage()
        }
    }

    private func makeImage() -> UIImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(url.absoluteString.utf8)
        guard let code = filter.outputImage,
              let cgImage = Self.sharedContext.createCGImage(code, from: code.extent) else { return nil }
        return UIImage(cgImage: cgImage)
    }
}
