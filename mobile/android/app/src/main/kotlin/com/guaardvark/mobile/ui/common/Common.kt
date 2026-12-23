package com.guaardvark.mobile.ui.common

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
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
 * help, a way to add it here. Never retries the call another way.
 */
@Composable
fun RefusalNotice(error: GxError.Refused, onAddKey: (() -> Unit)?, modifier: Modifier = Modifier) {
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
    is GxError.Refused -> e.serverMessage
    is GxError.NotFound -> stringResource(R.string.error_not_found, e.path)
    is GxError.Server -> e.serverMessage ?: stringResource(R.string.error_server, e.status)
    is GxError.HomeNetworkOnly -> stringResource(R.string.error_home_network_only)
    is GxError.Unreachable -> stringResource(R.string.error_unreachable)
    is GxError.Untrusted -> stringResource(R.string.error_untrusted)
    is GxError.Malformed -> stringResource(R.string.error_malformed)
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
