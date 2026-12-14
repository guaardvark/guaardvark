package com.guaardvark.mobile.ui.settings

import android.os.Build
import androidx.appcompat.app.AppCompatDelegate
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.os.LocaleListCompat
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.BuildConfig
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.STORAGE_LIMIT_CHOICES
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.StorageUse
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TextButton
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import com.guaardvark.mobile.data.ThemeMode
import com.guaardvark.mobile.notify.JobAlerts
import com.guaardvark.mobile.notify.QuietMode
import com.guaardvark.mobile.i18n.tr
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import java.util.Locale
import javax.inject.Inject

/** The web UI's languages, as in res/xml/locales_config.xml. */
val APP_LANGUAGES = listOf("en", "de", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt-BR", "ru", "zh-CN")

@HiltViewModel
class AppSettingsViewModel @Inject constructor(
    private val store: MachineStore,
    private val caches: MediaCaches,
    private val lists: SavedLists,
    private val appLock: com.guaardvark.mobile.lock.AppLock,
    private val demo: com.guaardvark.mobile.data.DemoMode,
) : ViewModel() {
    val demoOn = demo.on.stateIn(viewModelScope, SharingStarted.Eagerly, false)

    fun setDemo(on: Boolean) = viewModelScope.launch { if (on) demo.enter() else demo.leave() }

    /** Turns the app lock on (after the person passed the prompt once) without locking now. */
    fun enableLock() {
        appLock.armedNow()
        update { it.copy(appLock = true) }
    }

    val settings = store.settings.stateIn(viewModelScope, SharingStarted.Eagerly, AppSettings())
    fun update(t: (AppSettings) -> AppSettings) = viewModelScope.launch { store.updateSettings(t) }

    private val _use = MutableStateFlow<StorageUse?>(null)
    val use: StateFlow<StorageUse?> = _use.asStateFlow()
    private val _limit = MutableStateFlow(caches.pendingLimitMb())
    val limit: StateFlow<Int> = _limit.asStateFlow()
    /** The limit in force; a different [limit] applies after the app restarts. */
    val activeLimit: Int get() = caches.limitMb

    init { measure() }

    fun measure() = viewModelScope.launch {
        _use.value = withContext(Dispatchers.IO) { caches.use(lists.bytes()) }
    }

    fun setLimit(mb: Int) {
        caches.setLimitMb(mb)
        _limit.value = mb
    }

    /** Clear: cached pictures, clips, downloads and saved lists of every machine. Saved chats and queued items stay. */
    fun clear() = viewModelScope.launch {
        withContext(Dispatchers.IO) {
            caches.clearAll()
            lists.clearAll()
        }
        measure()
    }
}

@Composable
fun AppSettingsScreen(vm: AppSettingsViewModel = hiltViewModel()) {
    val s by vm.settings.collectAsStateWithLifecycle()
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(tr("settings.generalPanel.theme"), style = MaterialTheme.typography.titleMedium)
        listOf(ThemeMode.DARK to R.string.theme_dark, ThemeMode.LIGHT to R.string.theme_light, ThemeMode.SYSTEM to R.string.theme_system)
            .forEach { (mode, label) ->
                Row(Modifier.fillMaxWidth().clickable { vm.update { it.copy(theme = mode) } }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(s.theme == mode, { vm.update { it.copy(theme = mode) } })
                    Text(stringResource(label))
                }
            }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.dynamic_color), Modifier.weight(1f))
                Switch(s.dynamicColor, { on -> vm.update { it.copy(dynamicColor = on) } })
            }
        }
        HorizontalDivider()
        AppLockSettings(s, vm)
        HorizontalDivider()
        StorageSettings(vm)
        HorizontalDivider()
        NotificationSettings(s, vm)
        HorizontalDivider()
        Text(tr("settings.language.label"), style = MaterialTheme.typography.titleMedium)
        val current = AppCompatDelegate.getApplicationLocales().toLanguageTags()
        Row(Modifier.fillMaxWidth().clickable { AppCompatDelegate.setApplicationLocales(LocaleListCompat.getEmptyLocaleList()) },
            verticalAlignment = Alignment.CenterVertically) {
            RadioButton(current.isEmpty(), { AppCompatDelegate.setApplicationLocales(LocaleListCompat.getEmptyLocaleList()) })
            Text(stringResource(R.string.language_system))
        }
        APP_LANGUAGES.forEach { tag ->
            val locale = Locale.forLanguageTag(tag)
            val name = locale.getDisplayName(locale).replaceFirstChar { it.titlecase(locale) }
            Row(Modifier.fillMaxWidth().clickable { AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(tag)) },
                verticalAlignment = Alignment.CenterVertically) {
                RadioButton(current == tag, { AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(tag)) })
                Text(name)
            }
        }
        HorizontalDivider()
        val demoOn by vm.demoOn.collectAsStateWithLifecycle()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.demo_settings_title), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
            Switch(demoOn, vm::setDemo, Modifier.testTag("demoSwitch"))
        }
        Text(stringResource(R.string.demo_settings_body), style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        Text(stringResource(R.string.about_version, BuildConfig.VERSION_NAME), style = MaterialTheme.typography.bodySmall)
        Text(stringResource(R.string.about_home_network_only), style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        Text(stringResource(R.string.privacy_title), style = MaterialTheme.typography.titleMedium)
        Text(stringResource(R.string.privacy_text), style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        SupportProject()
        HorizontalDivider()
        ReportProblem()
    }
}

/**
 * How to help the project along: a star where other people will see it, and the app's own
 * share sheet with a line about it. Both leave the app; it sends and counts nothing itself.
 */
@Composable
private fun SupportProject() {
    val context = androidx.compose.ui.platform.LocalContext.current
    val shareText = stringResource(R.string.support_share_text, PROJECT_SITE)
    Text(stringResource(R.string.support_title), style = MaterialTheme.typography.titleMedium)
    Text(stringResource(R.string.support_body), style = MaterialTheme.typography.bodySmall)
    @OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
    androidx.compose.foundation.layout.FlowRow(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(8.dp)) {
        // The app's page in the Play Store app, where a rating is left; the web page of the same listing without it.
        androidx.compose.material3.Button(
            onClick = {
                val id = context.packageName
                val store = android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse("market://details?id=$id")).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                val web = android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse("https://play.google.com/store/apps/details?id=$id")).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                runCatching { context.startActivity(store) }.onFailure { runCatching { context.startActivity(web) } }
            },
            modifier = Modifier.testTag("supportRate"),
        ) { Text(stringResource(R.string.support_rate)) }
        androidx.compose.material3.OutlinedButton(
            onClick = {
                runCatching {
                    context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(PROJECT_REPO)).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
                }
            },
            modifier = Modifier.testTag("supportStar"),
        ) { Text(stringResource(R.string.support_star)) }
        androidx.compose.material3.OutlinedButton(
            onClick = {
                val send = android.content.Intent(android.content.Intent.ACTION_SEND).setType("text/plain").putExtra(android.content.Intent.EXTRA_TEXT, shareText)
                runCatching { context.startActivity(android.content.Intent.createChooser(send, null).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
            },
            modifier = Modifier.testTag("supportShare"),
        ) { Text(stringResource(R.string.support_share)) }
    }
}

private const val PROJECT_REPO = "https://github.com/guaardvark/guaardvark"
private const val PROJECT_SITE = "https://guaardvark.com"

/** Channels, the background poll interval, and the notification permission. */
@Composable
private fun NotificationSettings(s: AppSettings, vm: AppSettingsViewModel) {
    val context = androidx.compose.ui.platform.LocalContext.current
    var allowed by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(com.guaardvark.mobile.notify.Notifier.canPost(context)) }
    val permission = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { allowed = com.guaardvark.mobile.notify.Notifier.canPost(context) }
    Text(stringResource(R.string.notifications), style = MaterialTheme.typography.titleMedium)
    if (!allowed) {
        Text(stringResource(R.string.notifications_blocked), style = MaterialTheme.typography.bodySmall)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            androidx.compose.material3.OutlinedButton(onClick = { permission.launch(android.Manifest.permission.POST_NOTIFICATIONS) }) {
                Text(stringResource(R.string.notifications_allow))
            }
        }
    }
    Text(stringResource(R.string.notify_jobs_setting), style = MaterialTheme.typography.bodyMedium)
    val level = if (s.notifyJobs) s.jobAlerts else JobAlerts.NONE
    listOf(
        JobAlerts.ALL to R.string.notify_jobs_all,
        JobAlerts.FAILURES_AND_LONG to R.string.notify_jobs_failures_long,
        JobAlerts.NONE to R.string.notify_jobs_none,
    ).forEach { (choice, label) ->
        val pick = { vm.update { it.copy(notifyJobs = choice != JobAlerts.NONE, jobAlerts = choice) } }
        Row(Modifier.fillMaxWidth().clickable { pick() }.testTag("jobAlerts-$choice"), verticalAlignment = Alignment.CenterVertically) {
            RadioButton(level == choice, { pick() })
            Text(stringResource(label))
        }
    }
    Text(stringResource(R.string.notify_jobs_grouped), style = MaterialTheme.typography.bodySmall)
    listOf(
        Triple(R.string.notify_approvals_setting, s.notifyApprovals) { on: Boolean -> vm.update { it.copy(notifyApprovals = on) } },
        Triple(R.string.notify_agent_setting, s.notifyAgent) { on: Boolean -> vm.update { it.copy(notifyAgent = on) } },
    ).forEach { (label, value, set) ->
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(label), Modifier.weight(1f))
            Switch(value, { set(it) })
        }
    }
    QuietHoursSettings(s, vm)
    Text(stringResource(R.string.poll_interval), style = MaterialTheme.typography.bodyMedium)
    com.guaardvark.mobile.data.POLL_CHOICES.forEach { m ->
        Row(Modifier.fillMaxWidth().clickable { vm.update { it.copy(pollMinutes = m) } }, verticalAlignment = Alignment.CenterVertically) {
            RadioButton(s.pollMinutes == m, { vm.update { it.copy(pollMinutes = m) } })
            Text(if (m < 60) pluralStringResource(R.plurals.poll_minutes, m, m) else pluralStringResource(R.plurals.poll_hours, m / 60, m / 60))
        }
    }
    Text(stringResource(R.string.poll_help), style = MaterialTheme.typography.bodySmall)
    androidx.compose.material3.TextButton(onClick = {
        context.startActivity(android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.packageName))
    }) { Text(stringResource(R.string.notifications_system_settings)) }
}

/** Quiet hours: a window on the phone's clock in which notifications are silent or held back. */
@Composable
private fun QuietHoursSettings(s: AppSettings, vm: AppSettingsViewModel) {
    val context = LocalContext.current
    val is24 = android.text.format.DateFormat.is24HourFormat(context)
    fun clock(minutes: Int): String = java.time.LocalTime.of(minutes / 60, minutes % 60)
        .format(java.time.format.DateTimeFormatter.ofLocalizedTime(java.time.format.FormatStyle.SHORT))
    fun pickTime(current: Int, set: (Int) -> Unit) {
        android.app.TimePickerDialog(context, { _, h, m -> set(h * 60 + m) }, current / 60, current % 60, is24).show()
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.quiet_hours), Modifier.weight(1f))
        Switch(s.quietHours, { on -> vm.update { it.copy(quietHours = on) } }, Modifier.testTag("quietHours"))
    }
    if (!s.quietHours) return
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { pickTime(s.quietStart) { m -> vm.update { it.copy(quietStart = m) } } }, modifier = Modifier.testTag("quietStart")) {
            Text(stringResource(R.string.quiet_hours_from, clock(s.quietStart)))
        }
        OutlinedButton(onClick = { pickTime(s.quietEnd) { m -> vm.update { it.copy(quietEnd = m) } } }, modifier = Modifier.testTag("quietEnd")) {
            Text(stringResource(R.string.quiet_hours_until, clock(s.quietEnd)))
        }
    }
    listOf(QuietMode.SILENT to R.string.quiet_hours_silent, QuietMode.SUPPRESS to R.string.quiet_hours_suppress).forEach { (mode, label) ->
        Row(Modifier.fillMaxWidth().clickable { vm.update { it.copy(quietMode = mode) } }, verticalAlignment = Alignment.CenterVertically) {
            RadioButton(s.quietMode == mode, { vm.update { it.copy(quietMode = mode) } })
            Text(stringResource(label))
        }
    }
    Text(stringResource(R.string.quiet_hours_help), style = MaterialTheme.typography.bodySmall)
}

/** Storage used by type, the limit, and Clear. Everything listed lives in the app's private cache, never backed up. */
@Composable
private fun StorageSettings(vm: AppSettingsViewModel) {
    val use by vm.use.collectAsStateWithLifecycle()
    val limit by vm.limit.collectAsStateWithLifecycle()
    var confirm by remember { mutableStateOf(false) }
    val context = LocalContext.current
    fun size(b: Long) = android.text.format.Formatter.formatShortFileSize(context, b)
    Text(stringResource(R.string.storage), style = MaterialTheme.typography.titleMedium)
    use?.let { u ->
        Column(Modifier.testTag("storageUse")) {
            listOf(
                R.string.storage_images to u.images, R.string.storage_media to u.media,
                R.string.storage_files to u.files, R.string.storage_lists to u.lists,
            ).forEach { (label, bytes) ->
                Row { Text(stringResource(label), Modifier.weight(1f)); Text(size(bytes)) }
            }
            Row { Text(stringResource(R.string.storage_total), Modifier.weight(1f)); Text(size(u.total)) }
        }
    }
    Text(stringResource(R.string.storage_limit), style = MaterialTheme.typography.bodyMedium)
    STORAGE_LIMIT_CHOICES.forEach { mb ->
        Row(Modifier.fillMaxWidth().clickable { vm.setLimit(mb) }, verticalAlignment = Alignment.CenterVertically) {
            RadioButton(limit == mb, { vm.setLimit(mb) })
            Text(size(mb.toLong() * 1024 * 1024))
        }
    }
    if (limit != vm.activeLimit) Text(stringResource(R.string.storage_limit_restart), style = MaterialTheme.typography.bodySmall)
    Text(stringResource(R.string.storage_help), style = MaterialTheme.typography.bodySmall)
    OutlinedButton(onClick = { confirm = true }, modifier = Modifier.testTag("storageClear")) { Text(tr("files.manager.clear")) }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            text = { Text(stringResource(R.string.storage_clear_confirm)) },
            confirmButton = { TextButton(onClick = { confirm = false; vm.clear() }) { Text(tr("files.manager.clear")) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(tr("common.cancel")) } },
        )
    }
}

/** App lock: on only after the prompt passed once, so a lock that cannot be opened is never set. */
@Composable
private fun AppLockSettings(s: AppSettings, vm: AppSettingsViewModel) {
    val auth = com.guaardvark.mobile.ui.common.rememberStrongAuth()
    var message by remember { mutableStateOf<String?>(null) }
    val title = stringResource(R.string.app_lock)
    val subtitle = stringResource(R.string.app_lock_setting)
    val needs = stringResource(R.string.app_lock_needs_screen_lock)
    Text(title, style = MaterialTheme.typography.titleMedium)
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(subtitle, Modifier.weight(1f))
        Switch(s.appLock, { on ->
            if (!on) vm.update { it.copy(appLock = false) }
            else auth.request(title, subtitle) { r ->
                when (r) {
                    com.guaardvark.mobile.ui.common.StrongAuthResult.PASSED -> vm.enableLock()
                    com.guaardvark.mobile.ui.common.StrongAuthResult.UNAVAILABLE -> message = needs
                    com.guaardvark.mobile.ui.common.StrongAuthResult.FAILED -> Unit
                }
            }
        }, modifier = Modifier.testTag("appLock"))
    }
    Text(stringResource(R.string.app_lock_help), style = MaterialTheme.typography.bodySmall)
    message?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
    if (s.appLock) {
        Text(stringResource(R.string.app_lock_after), style = MaterialTheme.typography.bodyMedium)
        com.guaardvark.mobile.lock.LOCK_AFTER_CHOICES.forEach { sec ->
            Row(Modifier.fillMaxWidth().clickable { vm.update { it.copy(lockAfterSeconds = sec) } }, verticalAlignment = Alignment.CenterVertically) {
                RadioButton(s.lockAfterSeconds == sec, { vm.update { it.copy(lockAfterSeconds = sec) } })
                Text(
                    when {
                        sec == 0 -> stringResource(R.string.app_lock_immediately)
                        sec < 60 -> pluralStringResource(R.plurals.app_lock_seconds, sec, sec)
                        else -> pluralStringResource(R.plurals.app_lock_minutes, sec / 60, sec / 60)
                    },
                )
            }
        }
    }
}

/**
 * Opens the phone's mail app on a message to support, for a fault in the app or for something
 * a model made that should not have been made. The app sends nothing itself.
 */
@Composable
private fun ReportProblem() {
    val context = androidx.compose.ui.platform.LocalContext.current
    val subject = stringResource(R.string.report_subject, BuildConfig.VERSION_NAME)
    var noMailApp by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    Text(stringResource(R.string.report_title), style = MaterialTheme.typography.titleMedium)
    Text(stringResource(R.string.report_body, SUPPORT_EMAIL), style = MaterialTheme.typography.bodySmall)
    androidx.compose.material3.OutlinedButton(
        onClick = {
            val mail = android.content.Intent(android.content.Intent.ACTION_SENDTO, android.net.Uri.parse("mailto:"))
                .putExtra(android.content.Intent.EXTRA_EMAIL, arrayOf(SUPPORT_EMAIL))
                .putExtra(android.content.Intent.EXTRA_SUBJECT, subject)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
            noMailApp = runCatching { context.startActivity(mail) }.isFailure
        },
        modifier = Modifier.testTag("reportProblem"),
    ) { Text(stringResource(R.string.report_button)) }
    if (noMailApp) Text(stringResource(R.string.report_no_mail_app, SUPPORT_EMAIL), style = MaterialTheme.typography.bodySmall)
}

private const val SUPPORT_EMAIL = "support@guaardvark.com"
