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
                    .frame(width: 310, height: 310)
                    .padding(24)
                    .background(.white, in: RoundedRectangle(cornerRadius: 14))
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
