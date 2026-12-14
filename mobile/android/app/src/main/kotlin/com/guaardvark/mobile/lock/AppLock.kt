package com.guaardvark.mobile.lock

import android.os.SystemClock
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.MachineStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

enum class LockState { CHECKING, LOCKED, OPEN }

/** The timeouts offered, in seconds; 0 locks every time the app leaves the screen. */
val LOCK_AFTER_CHOICES = listOf(0, 30, 60, 300, 900)

/**
 * Whether the app must ask before showing anything: on with [AppSettings.appLock], at a cold
 * start ([backgroundedAt] null), or after the app was away at least the chosen time.
 */
fun lockNeeded(settings: AppSettings, backgroundedAt: Long?, now: Long): Boolean =
    settings.appLock && (backgroundedAt == null || now - backgroundedAt >= settings.lockAfterSeconds * 1000L)

/**
 * The optional app lock: BiometricPrompt (or the screen lock) before the app's screens show,
 * after the timeout the person picked. It is separate from the confirmations on risky
 * approvals, which ask every time whatever this is set to.
 */
@Singleton
class AppLock @Inject constructor(private val store: MachineStore) : DefaultLifecycleObserver {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val settings: StateFlow<AppSettings?> = store.settings.stateIn(scope, SharingStarted.Eagerly, null)
    private val _state = MutableStateFlow(LockState.CHECKING)
    val state: StateFlow<LockState> = _state.asStateFlow()
    private var backgroundedAt: Long? = null

    override fun onStart(owner: LifecycleOwner) {
        val now = SystemClock.elapsedRealtime()
        val cached = settings.value
        if (cached != null) {
            _state.value = if (_state.value == LockState.LOCKED || lockNeeded(cached, backgroundedAt, now)) LockState.LOCKED else LockState.OPEN
        } else {
            scope.launch {
                val s = store.settings.first()
                _state.value = if (lockNeeded(s, backgroundedAt, now)) LockState.LOCKED else LockState.OPEN
            }
        }
    }

    override fun onStop(owner: LifecycleOwner) {
        if (_state.value == LockState.OPEN) backgroundedAt = SystemClock.elapsedRealtime()
    }

    fun unlocked() {
        backgroundedAt = SystemClock.elapsedRealtime()
        _state.value = LockState.OPEN
    }

    /** Turning the lock on while using the app does not lock it now. */
    fun armedNow() {
        backgroundedAt = SystemClock.elapsedRealtime()
    }
}
