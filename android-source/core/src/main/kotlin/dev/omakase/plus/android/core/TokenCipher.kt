package dev.omakase.plus.android.core

import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

private const val TRANSFORMATION = "AES/GCM/NoPadding"
private const val TAG_BITS = 128

/**
 * AES-GCM for the sign-in token. The app passes a key from the Android Keystore.
 * The context (the server address) is authenticated, so a token only opens for its own server.
 */
class TokenCipher(private val key: () -> SecretKey) {
    /** One byte with the IV length, the IV, then the encrypted text and its tag. */
    fun seal(plain: String, context: String): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // The provider picks a fresh IV each time; a Keystore key accepts nothing else.
        cipher.init(Cipher.ENCRYPT_MODE, key())
        cipher.updateAAD(context.encodeToByteArray())
        val sealed = cipher.doFinal(plain.encodeToByteArray())
        val iv = cipher.iv
        return byteArrayOf(iv.size.toByte()) + iv + sealed
    }

    /** Throws when the bytes, the key or the context do not match. */
    fun open(sealed: ByteArray, context: String): String {
        val ivSize = sealed.firstOrNull()?.toInt() ?: 0
        require(ivSize in 12..16 && sealed.size > 1 + ivSize) { "Not a sealed token" }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(TAG_BITS, sealed, 1, ivSize))
        cipher.updateAAD(context.encodeToByteArray())
        return cipher.doFinal(sealed, 1 + ivSize, sealed.size - 1 - ivSize).decodeToString()
    }
}
