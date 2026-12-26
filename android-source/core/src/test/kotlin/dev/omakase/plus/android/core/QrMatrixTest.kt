package dev.omakase.plus.android.core

import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import kotlin.test.Test
import kotlin.test.assertEquals

class QrMatrixTest {
    @Test
    fun `a phone camera reads the approval address back`() {
        val address = "https://media.example.invalid:8443/plus/native-tv-library?code=ABCD-2345"
        val matrix = QrMatrix.of(address)

        // Drawn as the TV screen draws it: four light squares around, several pixels per square.
        val margin = 4
        val scale = 4
        val width = (matrix.size + 2 * margin) * scale
        val pixels = IntArray(width * width) {
            val x = it % width / scale - margin
            val y = it / width / scale - margin
            val dark = x in 0 until matrix.size && y in 0 until matrix.size && matrix[x, y]
            if (dark) 0xFF000000.toInt() else 0xFFFFFFFF.toInt()
        }
        val image = BinaryBitmap(HybridBinarizer(RGBLuminanceSource(width, width, pixels)))

        val read = QRCodeReader().decode(image, mapOf(DecodeHintType.PURE_BARCODE to true))

        assertEquals(address, read.text)
    }
}
