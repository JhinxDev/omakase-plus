package dev.omakase.plus.android

import android.app.Application
import android.content.Context
import android.os.SystemClock
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.preferencesDataStore
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.omakase.plus.android.core.DeviceKind
import dev.omakase.plus.android.core.HttpLibraryApi
import dev.omakase.plus.android.core.SessionController
import dev.omakase.plus.android.core.TokenCipher
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient

/** The only file the app writes. It is excluded from backups in the manifest. */
private val Context.sessionData by preferencesDataStore(
    name = "session",
    corruptionHandler = ReplaceFileCorruptionHandler { emptyPreferences() },
)

private val httpClient by lazy {
    OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(12, TimeUnit.SECONDS)
        .build()
}

/** Keeps the session through screen rebuilds. The work itself is in :core. */
class SessionViewModel(application: Application, kind: DeviceKind) : AndroidViewModel(application) {
    val session = SessionController(
        // Main thread, as SessionController asks; OkHttp and DataStore do their work elsewhere.
        scope = viewModelScope,
        store = SecureSessionStore(application.sessionData, TokenCipher(KeystoreKey::get)),
        apiFor = { HttpLibraryApi(it, httpClient) },
        kind = kind,
        clock = { SystemClock.elapsedRealtime() },
    )

    init {
        session.restore()
    }

    companion object {
        fun factory(application: Application, kind: DeviceKind): ViewModelProvider.Factory =
            viewModelFactory { initializer { SessionViewModel(application, kind) } }
    }
}
