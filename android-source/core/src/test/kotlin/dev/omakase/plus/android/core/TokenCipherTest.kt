package dev.omakase.plus.android.core

import javax.crypto.AEADBadTagException
import javax.crypto.KeyGenerator
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse

class TokenCipherTest {
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private val cipher = TokenCipher { key }
    private val server = "https://media.example.invalid"

    @Test
    fun `opens what it sealed`() {
        assertEquals(FAKE_TOKEN, cipher.open(cipher.seal(FAKE_TOKEN, server), server))
    }

    @Test
    fun `seals differently every time and never in the clear`() {
        val first = cipher.seal(FAKE_TOKEN, server)
        val second = cipher.seal(FAKE_TOKEN, server)
        assertFalse(first.contentEquals(second))
        assertFalse(FAKE_TOKEN in first.decodeToString())
    }

    @Test
    fun `a token only opens for its own server`() {
        val sealed = cipher.seal(FAKE_TOKEN, server)
        assertFailsWith<AEADBadTagException> { cipher.open(sealed, "https://other.example.invalid") }
    }

    @Test
    fun `refuses changed or foreign bytes`() {
        val sealed = cipher.seal(FAKE_TOKEN, server)
        sealed[sealed.lastIndex] = (sealed.last() + 1).toByte()
        assertFailsWith<AEADBadTagException> { cipher.open(sealed, server) }
        assertFailsWith<IllegalArgumentException> { cipher.open(ByteArray(0), server) }
        assertFailsWith<IllegalArgumentException> { cipher.open(ByteArray(8), server) }
    }
}
