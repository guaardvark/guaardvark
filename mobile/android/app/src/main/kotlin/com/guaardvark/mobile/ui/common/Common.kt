package com.guaardvark.mobile.ui.common

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.view.WindowManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Key
import androidx.compose.material.icons.outlined.Search
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.NativeScreen
import com.guaardvark.mobile.net.RefusalCode
import com.guaardvark.mobile.net.UnreachableReason

/** Keeps the screen out of screenshots, recents thumbnails and screen casts while shown. */
@Composable
fun SecureScreen() {
    val activity = LocalContext.current.findActivity()
    DisposableEffect(activity) {
        activity?.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        onDispose { activity?.window?.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) }
    }
}

tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/**
 * A refusal as the web UI's ApiKeyRefusalNotice shows it: the backend's own text,
 * the web UI's advice for that code (messages.access.*), and, when a key would
 * help, a way to add it here. Never retries the call another way. When the computer
 * keeps other devices out, it is the steps to let them in, with [onRetry] if the screen has one.
 */
@Composable
fun RefusalNotice(error: GxError.Refused, onAddKey: (() -> Unit)?, modifier: Modifier = Modifier, onRetry: (() -> Unit)? = null) {
    if (error.code == RefusalCode.NETWORK_ACCESS_DEVICE_REFUSED) {
        NetworkAccessCard(error, onRetry, modifier)
        return
    }
    val machine = error.machine ?: tr("messages.access.defaultMachine")
    val advice = when (error.code) {
        RefusalCode.OUTSIDE_LOCAL_NETWORK -> tr("messages.access.outsideLocalNetwork", "machine" to machine)
        RefusalCode.RUNS_CODE_KEY_REQUIRED -> tr("messages.access.runsCodeKeyRequired", "machine" to machine)
        RefusalCode.FLEET_KEY_REQUIRED -> tr("messages.access.fleetKeyRequired", "machine" to machine)
        RefusalCode.LOCAL_ONLY -> if (error.credentialRejected) {
            tr("messages.access.localOnlyKeyRemoved", "machine" to machine)
        } else {
            tr("messages.access.localOnly", "machine" to machine)
        }
        RefusalCode.API_KEY_REQUIRED, RefusalCode.WRONG_KEY -> if (error.credentialRejected || error.code == RefusalCode.WRONG_KEY) {
            tr("messages.access.keyOutOfDate", "machine" to machine)
        } else {
            tr("messages.access.keyRequired", "machine" to machine)
        }
        RefusalCode.HOST_NOT_ALLOWED -> stringResource(R.string.refusal_host_advice)
        else -> null
    }
    // A key that was never entered is a step to take, not a fault: only a rejected key or another refusal is shown as an error.
    val keyMissing = error.code == RefusalCode.API_KEY_REQUIRED && !error.credentialRejected
    val container = if (keyMissing) MaterialTheme.colorScheme.surfaceContainerHigh else MaterialTheme.colorScheme.errorContainer
    val content = if (keyMissing) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onErrorContainer
    Card(
        modifier = modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = container),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (keyMissing) Icon(Icons.Outlined.Key, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.primary)
                Text(error.serverMessage, color = content)
            }
            if (advice != null && advice != error.serverMessage) {
                Text(advice, style = MaterialTheme.typography.bodySmall, color = if (keyMissing) MaterialTheme.colorScheme.onSurfaceVariant else content)
            }
            if (onAddKey != null && error.code.keyHelps) {
                Row {
                    if (keyMissing) FilledTonalButton(onClick = onAddKey) { Text(stringResource(R.string.refusal_add_key)) }
                    else TextButton(onClick = onAddKey) { Text(stringResource(R.string.refusal_add_key)) }
                }
            }
        }
    }
}

/** The computer's Network Access setting keeps this phone out: which setting to change, in the desktop app's own labels. */
@Composable
private fun NetworkAccessCard(error: GxError.Refused, onRetry: (() -> Unit)?, modifier: Modifier) {
    Card(modifier.fillMaxWidth().testTag("networkAccessRefused"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.conn_access_title), style = MaterialTheme.typography.titleMedium)
            Text(networkAccessSteps(error), style = MaterialTheme.typography.bodyMedium)
            if (onRetry != null) FilledTonalButton(onClick = onRetry) { Text(stringResource(R.string.conn_try_again)) }
        }
    }
}

@Composable
private fun networkAccessSteps(error: GxError.Refused): String =
    stringResource(if (error.needed == "internet") R.string.conn_access_body_internet else R.string.conn_access_body_local)

/** A native screen whose routes this machine lacks: say so and offer the web UI. */
@Composable
fun NeedsUpdateCard(screen: NativeScreen, machineVersion: String?, onOpenWeb: () -> Unit, modifier: Modifier = Modifier) {
    Card(modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.needs_update_title), style = MaterialTheme.typography.titleMedium)
            Text(
                stringResource(R.string.needs_update_body, machineVersion ?: "?", screen.writtenAgainst),
                style = MaterialTheme.typography.bodyMedium,
            )
            TextButton(onClick = onOpenWeb) { Text(stringResource(R.string.open_in_web_ui)) }
        }
    }
}

/** Any failure as one line: the backend's text when it sent one. */
@Composable
fun errorText(e: GxError): String = when (e) {
    is GxError.Refused -> if (e.code == RefusalCode.NETWORK_ACCESS_DEVICE_REFUSED) networkAccessSteps(e) else e.serverMessage
    is GxError.NotFound -> stringResource(R.string.error_not_found, e.path)
    is GxError.Server -> e.serverMessage ?: stringResource(R.string.error_server, e.status)
    is GxError.HomeNetworkOnly -> stringResource(R.string.error_home_network_only)
    is GxError.Unreachable -> unreachableText(e.reason, onMobileData(LocalContext.current))
    is GxError.Untrusted -> stringResource(R.string.error_untrusted)
    is GxError.Malformed -> stringResource(R.string.error_malformed)
}

/** Why nothing answered, and what to do about it. On mobile data that is the reason, unless a computer did refuse (one on this phone's hotspot). */
@Composable
internal fun unreachableText(reason: UnreachableReason, onMobileData: Boolean): String = stringResource(
    when {
        reason == UnreachableReason.REFUSED -> R.string.conn_refused
        onMobileData -> R.string.conn_mobile_data
        reason == UnreachableReason.NAME_NOT_FOUND -> R.string.conn_name_not_found
        reason == UnreachableReason.NO_ANSWER -> R.string.conn_no_answer
        else -> R.string.error_unreachable
    }
)

/** True when the phone's connection is the mobile network alone, with no VPN (Tailscale) over it. */
internal fun onMobileData(context: Context): Boolean {
    val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
    val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
    return caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) && !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
}

/**
 * The quiet line over a saved copy: the machine did not answer, this is what it
 * showed last, and a way to try now. The screen keeps retrying on its own.
 */
@Composable
fun SavedCopyBar(savedAt: Long, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val at = android.text.format.DateUtils.getRelativeTimeSpanString(
        savedAt, System.currentTimeMillis(), android.text.format.DateUtils.MINUTE_IN_MILLIS,
    ).toString()
    Row(
        modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 2.dp).testTag("savedCopy"),
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
    ) {
        Text(
            stringResource(R.string.saved_copy, at), Modifier.weight(1f),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        TextButton(onClick = onRetry) { Text(tr("common.retry")) }
    }
}

/**
 * The search box every list uses: one compact pill with the magnifier and, once there
 * is text, a clear button. Shorter than an outlined field so the list keeps the screen.
 */
@Composable
fun SearchField(value: String, onValueChange: (String) -> Unit, placeholder: String, modifier: Modifier = Modifier) {
    val colors = MaterialTheme.colorScheme
    androidx.compose.foundation.text.BasicTextField(
        value, onValueChange, modifier.fillMaxWidth(),
        singleLine = true,
        textStyle = MaterialTheme.typography.bodyMedium.copy(color = colors.onSurface),
        cursorBrush = androidx.compose.ui.graphics.SolidColor(colors.primary),
        keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Search),
        decorationBox = { inner ->
            Row(
                Modifier.background(colors.surfaceContainer, androidx.compose.foundation.shape.CircleShape)
                    .heightIn(min = 44.dp).padding(start = 14.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
            ) {
                androidx.compose.material3.Icon(Icons.Outlined.Search, null, Modifier.size(20.dp), tint = colors.onSurfaceVariant)
                androidx.compose.foundation.layout.Box(Modifier.weight(1f).padding(horizontal = 10.dp), contentAlignment = androidx.compose.ui.Alignment.CenterStart) {
                    if (value.isEmpty()) Text(placeholder, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                    inner()
                }
                if (value.isNotEmpty()) {
                    androidx.compose.material3.IconButton(onClick = { onValueChange("") }, modifier = Modifier.size(40.dp)) {
                        androidx.compose.material3.Icon(Icons.Outlined.Close, tr("documents.page.clearSearch"), Modifier.size(18.dp), tint = colors.onSurfaceVariant)
                    }
                }
            }
        },
    )
}
