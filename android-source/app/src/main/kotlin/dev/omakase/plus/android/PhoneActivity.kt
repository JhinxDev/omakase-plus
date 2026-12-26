package dev.omakase.plus.android

import android.app.UiModeManager
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.compose.ui.res.painterResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.omakase.plus.android.core.DeviceKind
import dev.omakase.plus.android.phone.PhoneApp

/** The entry on phones and tablets. */
class PhoneActivity : ComponentActivity() {
    private val viewModel: SessionViewModel by viewModels {
        SessionViewModel.factory(application, DeviceKind.Phone)
    }

    private val onTv: Boolean
        get() = getSystemService(UiModeManager::class.java).currentModeType == Configuration.UI_MODE_TYPE_TELEVISION

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        // Some TVs list this entry too.
        if (onTv) {
            startActivity(Intent(this, TvActivity::class.java))
            finish()
            return
        }
        setContent {
            val state by viewModel.session.state.collectAsStateWithLifecycle()
            PhoneApp(state, messageFor(state), viewModel.session, painterResource(R.drawable.ic_mark), ::openPage)
        }
    }

    override fun onStart() {
        super.onStart()
        if (!isFinishing) viewModel.session.refresh()
    }

    private fun openPage(url: String) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, R.string.no_browser, Toast.LENGTH_LONG).show()
        }
    }
}
