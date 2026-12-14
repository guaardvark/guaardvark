package com.guaardvark.mobile

import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.compose.material3.Surface
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.i18n.I18n
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.ui.AppRoot
import com.guaardvark.mobile.ui.machines.CurrentMachineViewModel
import com.guaardvark.mobile.ui.theme.GxTheme
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject

/** The only activity. AppCompat so the per-app language works below Android 13 too. */
@AndroidEntryPoint
class MainActivity : AppCompatActivity() {
    @Inject lateinit var i18n: I18n
    @Inject lateinit var appLock: com.guaardvark.mobile.lock.AppLock

    private val current: CurrentMachineViewModel by viewModels()

    /** The screen a notification asked for; only a route name, never data. */
    private val pendingRoute = kotlinx.coroutines.flow.MutableStateFlow<String?>(null)

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        pendingRoute.value = intent.getStringExtra(com.guaardvark.mobile.notify.Notifier.EXTRA_ROUTE)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // The launch screen stays until the saved theme is read, so the first frame is already right.
        installSplashScreen().setKeepOnScreenCondition { current.settings.value == null }
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        pendingRoute.value = intent?.getStringExtra(com.guaardvark.mobile.notify.Notifier.EXTRA_ROUTE)
        setContent {
            val route by pendingRoute.collectAsStateWithLifecycle()
            val settings by current.settings.collectAsStateWithLifecycle()
            CompositionLocalProvider(LocalI18n provides i18n) {
                GxTheme(settings ?: AppSettings()) {
                    val lock by appLock.state.collectAsStateWithLifecycle()
                    Surface(color = MaterialTheme.colorScheme.background) {
                        // The app stays composed under the lock (a hands-free session keeps its chat),
                        // hidden from sight and from accessibility services until unlocked.
                        androidx.compose.foundation.layout.Box(
                            if (lock == com.guaardvark.mobile.lock.LockState.OPEN) androidx.compose.ui.Modifier
                            else androidx.compose.ui.Modifier.clearAndSetSemantics { },
                        ) {
                            AppRoot(pendingRoute = route.takeIf { lock == com.guaardvark.mobile.lock.LockState.OPEN }, onRouteHandled = { pendingRoute.value = null })
                        }
                        if (lock != com.guaardvark.mobile.lock.LockState.OPEN) {
                            com.guaardvark.mobile.lock.LockScreen(checking = lock == com.guaardvark.mobile.lock.LockState.CHECKING, onUnlocked = appLock::unlocked)
                        }
                    }
                }
            }
        }
    }
}
