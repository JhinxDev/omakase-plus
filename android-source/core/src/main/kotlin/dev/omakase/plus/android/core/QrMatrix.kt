package dev.omakase.plus.android.core

import io.nayuki.qrcodegen.QrCode

/** The dark and light squares of a QR code, without the light margin around them. */
class QrMatrix private constructor(val size: Int, private val dark: BooleanArray) {
    operator fun get(x: Int, y: Int): Boolean = dark[y * size + x]

    companion object {
        fun of(text: String): QrMatrix {
            val code = QrCode.encodeText(text, QrCode.Ecc.MEDIUM)
            val dark = BooleanArray(code.size * code.size) { code.getModule(it % code.size, it / code.size) }
            return QrMatrix(code.size, dark)
        }
    }
}
