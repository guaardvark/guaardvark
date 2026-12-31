package com.guaardvark.mobile.ui.home

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import androidx.core.net.toUri
import com.guaardvark.mobile.R

/**
 * One request for a rating, on Home, after [AFTER] renders started here have finished on the
 * person's own machine. Either answer ends it for good. The count stays on the phone.
 */
object RatePrompt {
    const val AFTER = 3
    private fun prefs(context: Context) = context.getSharedPreferences("gx_rate", Context.MODE_PRIVATE)

    /** Counts the finished render [id] once, however often its card is drawn. */
    fun finished(context: Context, id: String) {
        val p = prefs(context)
        val seen = p.getStringSet("seen", emptySet()).orEmpty()
        if (seen.size < AFTER && id !in seen) p.edit { putStringSet("seen", seen + id) }
    }

    fun due(context: Context): Boolean = prefs(context).let { !it.getBoolean("answered", false) && it.getStringSet("seen", emptySet()).orEmpty().size >= AFTER }

    fun answered(context: Context) = prefs(context).edit { putBoolean("answered", true) }
}

/** The app's page in the Play Store app, where a rating is left; the web page of the same listing without it. */
internal fun openStoreListing(context: Context) {
    fun view(uri: String) = context.startActivity(Intent(Intent.ACTION_VIEW, uri.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    runCatching { view("market://details?id=${context.packageName}") }
        .onFailure { runCatching { view("https://play.google.com/store/apps/details?id=${context.packageName}") } }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun RateCard() {
    val context = LocalContext.current
    var due by remember { mutableStateOf(RatePrompt.due(context)) }
    if (!due) return
    Card(Modifier.fillMaxWidth().padding(16.dp).testTag("rateCard")) {
        Column(Modifier.padding(14.dp)) {
            Text(stringResource(R.string.rate_body))
            FlowRow {
                TextButton(onClick = { RatePrompt.answered(context); due = false; openStoreListing(context) }, modifier = Modifier.testTag("rateYes")) {
                    Text(stringResource(R.string.support_rate))
                }
                TextButton(onClick = { RatePrompt.answered(context); due = false }) { Text(stringResource(R.string.rate_not_now)) }
            }
        }
    }
}
