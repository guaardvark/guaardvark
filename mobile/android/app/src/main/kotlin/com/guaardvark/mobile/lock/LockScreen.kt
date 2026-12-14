package com.guaardvark.mobile.lock

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.ui.common.StrongAuth
import com.guaardvark.mobile.ui.common.StrongAuthResult
import com.guaardvark.mobile.ui.common.rememberStrongAuth

/**
 * Covers the app until the person proves it is them; asks at once when shown. A phone whose
 * screen lock was removed cannot pass, so it says so and lets the app open: the lock is never
 * stronger than the phone's own, and a lock nobody can open would strand the person's data.
 */
@Composable
fun LockScreen(checking: Boolean, onUnlocked: () -> Unit, auth: StrongAuth = rememberStrongAuth()) {
    var unavailable by remember { mutableStateOf(false) }
    val title = stringResource(R.string.app_lock_title)
    val subtitle = stringResource(R.string.app_lock_subtitle)
    fun ask() = auth.request(title, subtitle) { r ->
        when (r) {
            StrongAuthResult.PASSED -> onUnlocked()
            StrongAuthResult.FAILED -> Unit
            StrongAuthResult.UNAVAILABLE -> unavailable = true
        }
    }
    LaunchedEffect(checking) { if (!checking) ask() }
    Surface(Modifier.fillMaxSize().testTag("lockScreen"), color = MaterialTheme.colorScheme.background) {
        if (checking) return@Surface
        Column(
            Modifier.fillMaxSize().padding(32.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(title, style = MaterialTheme.typography.titleLarge)
            if (unavailable) {
                Text(stringResource(R.string.app_lock_no_screen_lock), style = MaterialTheme.typography.bodyMedium)
                TextButton(onClick = onUnlocked) { Text(stringResource(R.string.app_lock_open_anyway)) }
            } else {
                Button(onClick = { ask() }, modifier = Modifier.testTag("unlock")) { Text(stringResource(R.string.app_lock_unlock)) }
            }
        }
    }
}
