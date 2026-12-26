package dev.omakase.plus.android

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.byteArrayPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import dev.omakase.plus.android.core.DeviceLink
import dev.omakase.plus.android.core.SavedSession
import dev.omakase.plus.android.core.SessionStore
import dev.omakase.plus.android.core.TokenCipher
import kotlinx.coroutines.flow.first

private val SERVER = stringPreferencesKey("server")
private val LINK_SERVER = stringPreferencesKey("link_server")
private val LINK_TOKEN = byteArrayPreferencesKey("link_token")

/** The saved sign-in. The token is only ever written encrypted. */
class SecureSessionStore(
    private val data: DataStore<Preferences>,
    private val cipher: TokenCipher,
) : SessionStore {
    override suspend fun read(): SavedSession {
        val saved = data.data.first()
        val server = saved[LINK_SERVER]
        val sealed = saved[LINK_TOKEN]
        // A token that cannot be opened throws; the person can then forget the sign-in.
        val link = if (server != null && sealed != null) DeviceLink(server, cipher.open(sealed, server)) else null
        return SavedSession(saved[SERVER], link)
    }

    override suspend fun saveAddress(address: String) {
        data.edit { it[SERVER] = address }
    }

    override suspend fun saveLink(link: DeviceLink) {
        val sealed = cipher.seal(link.token, link.address)
        data.edit {
            it[LINK_SERVER] = link.address
            it[LINK_TOKEN] = sealed
        }
    }

    override suspend fun clearLink() {
        data.edit {
            it.remove(LINK_SERVER)
            it.remove(LINK_TOKEN)
        }
    }
}
