package dev.omakase.plus.android

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import dev.omakase.plus.android.core.DeviceLink
import dev.omakase.plus.android.core.SavedSession
import dev.omakase.plus.android.core.TokenCipher
import java.io.File
import javax.crypto.KeyGenerator
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFails
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking

private const val SERVER = "https://media.example.invalid"
private val TOKEN = "t".repeat(43)

/** A real DataStore file; only the Keystore key is replaced by a plain one. */
class SecureSessionStoreTest {
    private val file = File.createTempFile("session", ".preferences_pb").apply { delete() }
    private val scope = CoroutineScope(Dispatchers.IO + Job())
    private val data = PreferenceDataStoreFactory.create(scope = scope) { file }
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private val store = SecureSessionStore(data, TokenCipher { key })

    @AfterTest
    fun remove() {
        scope.cancel()
        file.delete()
    }

    @Test
    fun `saves the sign-in and never writes the token in the clear`() = runBlocking {
        store.saveAddress(SERVER)
        store.saveLink(DeviceLink(SERVER, TOKEN))

        assertEquals(SavedSession(SERVER, DeviceLink(SERVER, TOKEN)), store.read())
        assertTrue(file.length() > 0)
        assertFalse(TOKEN in file.readText(Charsets.ISO_8859_1))

        store.clearLink()
        assertEquals(SavedSession(SERVER, null), store.read())
    }

    @Test
    fun `a sign-in from another key cannot be read but can be forgotten`() = runBlocking {
        store.saveLink(DeviceLink(SERVER, TOKEN))
        val other = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val moved = SecureSessionStore(data, TokenCipher { other })

        assertFails { moved.read() }
        moved.clearLink()
        assertEquals(SavedSession(), moved.read())
    }
}
