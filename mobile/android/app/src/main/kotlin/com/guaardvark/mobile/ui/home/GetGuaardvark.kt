package com.guaardvark.mobile.ui.home

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import com.guaardvark.mobile.R

/** Where a person without a machine gets Guaardvark; opened in the phone's browser, never inside the app. */
internal const val GUAARDVARK_SITE = "https://guaardvark.com"

internal fun openGuaardvarkSite(context: Context) {
    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, GUAARDVARK_SITE.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** Guaardvark installs on a computer, not on the phone being held: the share sheet carries its address there. */
internal fun sendInstallLink(context: Context) {
    val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, context.getString(R.string.get_share_text, GUAARDVARK_SITE))
    runCatching { context.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** From the demo: what the real thing needs and how to get it onto a computer. */
@Composable
fun GetGuaardvarkDialog(onDismiss: () -> Unit) {
    val context = LocalContext.current
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.get_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(stringResource(R.string.get_body))
                Text(stringResource(R.string.get_needs))
            }
        },
        confirmButton = {
            TextButton(onClick = { onDismiss(); sendInstallLink(context) }, modifier = Modifier.testTag("getSendLink")) { Text(stringResource(R.string.get_send)) }
        },
        dismissButton = { TextButton(onClick = { onDismiss(); openGuaardvarkSite(context) }) { Text(stringResource(R.string.welcome_get_link)) } },
    )
}
