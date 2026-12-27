package com.guaardvark.mobile.ui.machines

import androidx.compose.foundation.shape.RoundedCornerShape
import com.guaardvark.mobile.data.isDemo
import androidx.compose.ui.platform.testTag
import com.guaardvark.mobile.i18n.tr
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.MachineStatusEntity
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.HomeNetwork
import com.guaardvark.mobile.pair.API_37
import com.guaardvark.mobile.pair.LOCAL_NETWORK_PERMISSION
import com.guaardvark.mobile.pair.TailscaleApp
import com.guaardvark.mobile.pair.granted
import com.guaardvark.mobile.net.AuthStatusDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.InvalidAddress
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.NativeScreen
import com.guaardvark.mobile.net.ProbeResult
import com.guaardvark.mobile.ui.common.NeedsUpdateCard
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SecureScreen
import com.guaardvark.mobile.ui.common.errorText

/** Android 17 (API 37) lets an app reach the home network only after the person agreed. */
internal fun localNetworkMissing(sdk: Int, granted: Boolean): Boolean = sdk >= API_37 && !granted

private fun localNetworkMissing(context: Context) = localNetworkMissing(Build.VERSION.SDK_INT, granted(context, LOCAL_NETWORK_PERMISSION))

/**
 * Asks for the home network when a saved computer does not answer and the permission is what is
 * missing: taken back in the system settings, or never asked for on a phone updated to Android 17.
 */
@Composable
private fun LocalNetworkPrompt(unreachable: Boolean, onAllowed: () -> Unit) {
    val context = LocalContext.current
    var missing by remember { mutableStateOf(localNetworkMissing(context)) }
    var refused by remember { mutableStateOf(false) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        refused = !ok
        missing = !ok
        if (ok) onAllowed()
    }
    // Back from the system settings, where it may have been allowed.
    LifecycleResumeEffect(Unit) {
        val now = localNetworkMissing(context)
        if (missing && !now) onAllowed()
        missing = now
        onPauseOrDispose { }
    }
    if (unreachable && missing) LocalNetworkCard(refused, onAllow = { launcher.launch(LOCAL_NETWORK_PERMISSION) })
}

/** The reason for the home-network permission with a way to allow it, or, once refused, the way to the system settings. */
@Composable
internal fun LocalNetworkCard(refused: Boolean, onAllow: () -> Unit) {
    val context = LocalContext.current
    Card(
        Modifier.fillMaxWidth().testTag("localNetworkCard"),
        colors = CardDefaults.cardColors(containerColor = if (refused) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.surfaceContainerHigh),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(if (refused) R.string.local_network_refused else R.string.local_network_reason))
            if (refused) {
                TextButton(onClick = {
                    context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
                }) { Text(stringResource(R.string.open_system_settings)) }
            } else {
                Button(onClick = onAllow) { Text(stringResource(R.string.conn_allow_network)) }
            }
        }
    }
}

@Composable
fun MachinesScreen(onOpen: (String) -> Unit, onAdd: () -> Unit, vm: MachinesViewModel = hiltViewModel()) {
    val rows by vm.rows.collectAsStateWithLifecycle()
    val refreshing by vm.refreshing.collectAsStateWithLifecycle()
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val demoOn by vm.demoOn.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.refreshAll() }
    Box(Modifier.fillMaxSize()) {
        when {
            rows == null -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            rows!!.isEmpty() -> Column(
                Modifier.align(Alignment.Center).padding(32.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(stringResource(R.string.machines_empty_title), style = MaterialTheme.typography.titleLarge)
                Text(stringResource(R.string.machines_empty_body), style = MaterialTheme.typography.bodyMedium)
                Button(onClick = onAdd) { Text(stringResource(R.string.machine_add)) }
                OutlinedButton(onClick = vm::enterDemo, modifier = Modifier.testTag("tryDemo")) { Text(stringResource(R.string.demo_try)) }
            }
            else -> com.guaardvark.mobile.ui.common.RefreshBox(pulling, { vm.pull() }, Modifier.fillMaxSize()) { LazyColumn(
                Modifier.fillMaxSize().testTag("machineList"),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp, 8.dp, 16.dp, 96.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.machines_title), style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                        if (refreshing && !pulling) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                        IconButton(onClick = { vm.refreshAll() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                    }
                    LocalNetworkPrompt(rows!!.any { !it.machine.isDemo && it.status?.reachable == false }) { vm.refreshAll() }
                }
                items(rows!!, key = { it.machine.id }) { row ->
                    MachineCard(row) { vm.select(row.machine.id); onOpen(row.machine.id) }
                }
                item {
                    if (demoOn) OutlinedButton(onClick = vm::leaveDemo, modifier = Modifier.testTag("leaveDemo")) { Text(stringResource(R.string.demo_leave)) }
                    else OutlinedButton(onClick = vm::enterDemo, modifier = Modifier.testTag("tryDemo")) { Text(stringResource(R.string.demo_try)) }
                }
            } }
        }
        if (!rows.isNullOrEmpty()) {
            ExtendedFloatingActionButton(
                onClick = onAdd,
                icon = { Icon(Icons.Default.Add, null) },
                text = { Text(stringResource(R.string.machine_add)) },
                modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp),
            )
        }
    }
}

@Composable
private fun MachineCard(row: MachineRow, onClick: () -> Unit) {
    val s = row.status
    Card(
        Modifier.fillMaxWidth().clickable(onClick = onClick),
        colors = if (row.selected) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
        else CardDefaults.cardColors(),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(s?.reachable)
                Spacer(Modifier.width(8.dp))
                Text(row.machine.name, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                if (row.machine.isDemo) {
                    DemoChip()
                    Spacer(Modifier.width(8.dp))
                }
                if (row.selected) Text(stringResource(R.string.machine_current), style = MaterialTheme.typography.labelSmall)
            }
            if (row.machine.isDemo) Text(stringResource(R.string.demo_address), style = MaterialTheme.typography.bodySmall)
            else {
                Text(row.machine.addresses.joinToString { "${it.host}:${it.apiPort}" }, style = MaterialTheme.typography.bodySmall)
                StatusLines(s, row.keySaved, row.machine.paired, row.error)
            }
        }
    }
}

/** The word "Demo" as a small filled label, wherever the demo machine is named. */
@Composable
fun DemoChip(modifier: Modifier = Modifier) {
    Text(
        stringResource(R.string.demo_label),
        modifier.background(MaterialTheme.colorScheme.tertiary, RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 2.dp).testTag("demoChip"),
        color = MaterialTheme.colorScheme.onTertiary, style = MaterialTheme.typography.labelMedium,
    )
}

@Composable
fun StatusDot(reachable: Boolean?) {
    val color = when (reachable) {
        true -> Color(0xFF66BB6A)
        false -> Color(0xFFEF5350)
        null -> Color(0xFF9E9E9E)
    }
    Box(Modifier.size(10.dp).background(color, CircleShape))
}

@Composable
private fun StatusLines(s: MachineStatusEntity?, keySaved: Boolean, paired: Boolean = false, error: GxError? = null) {
    val style = MaterialTheme.typography.bodySmall
    if (s == null) {
        Text(stringResource(R.string.status_not_checked), style = style)
        return
    }
    // A saved failure holds only the error's internal English text, so without this session's error the general line stands in.
    if (!s.reachable) {
        Text(error?.let { errorText(it) } ?: stringResource(R.string.error_unreachable), style = style)
        return
    }
    if (error is GxError.Refused && s.version == null) {
        Text(errorText(error), style = style)
        return
    }
    Text(stringResource(R.string.status_answers, s.version ?: "?", s.latencyMs ?: 0), style = style)
    val key = when {
        paired -> stringResource(R.string.pair_paired_line)
        !keySaved -> stringResource(R.string.key_none_saved)
        s.keyOk == true -> stringResource(R.string.key_saved_ok)
        else -> stringResource(R.string.key_saved_not_accepted)
    }
    Text(key, style = style)
    Text(
        if (s.canRunProtected == true) stringResource(R.string.can_run_protected_yes) else stringResource(R.string.can_run_protected_no),
        style = style,
    )
    Text(
        if (s.gpuName != null) stringResource(R.string.gpu_line, s.gpuName, ((s.vramUsedMb ?: 0.0) / 1024), ((s.vramTotalMb ?: 0.0) / 1024))
        else stringResource(R.string.gpu_unknown),
        style = style,
    )
    if (s.needsUpdate) Text(stringResource(R.string.needs_update_title), style = style, color = MaterialTheme.colorScheme.error)
}

/**
 * The address first, since that is all most computers need; ports, key and name wait under
 * More options. What went wrong is said between the address and the buttons.
 */
@Composable
fun AddMachineScreen(onSaved: (String) -> Unit, onScan: () -> Unit = {}, vm: AddMachineViewModel = hiltViewModel()) {
    SecureScreen()
    val context = LocalContext.current
    val check by vm.check.collectAsStateWithLifecycle()
    var address by rememberSaveable { mutableStateOf("") }
    var apiPort by rememberSaveable { mutableStateOf(MachineAddress.DEFAULT_API_PORT.toString()) }
    var uiPort by rememberSaveable { mutableStateOf(MachineAddress.DEFAULT_UI_PORT.toString()) }
    var name by rememberSaveable { mutableStateOf("") }
    var key by remember { mutableStateOf("") }
    var showWhere by rememberSaveable { mutableStateOf(false) }
    var showMore by rememberSaveable { mutableStateOf(false) }
    var permissionRefused by remember { mutableStateOf(false) }
    var saveAfterCheck by remember { mutableStateOf(false) }

    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        permissionRefused = !ok
        if (ok) vm.check(address, apiPort, uiPort, key)
    }
    fun runCheck() {
        if (localNetworkMissing(context)) launcher.launch(LOCAL_NETWORK_PERMISSION) else vm.check(address, apiPort, uiPort, key)
    }
    fun typeAddress(text: String) {
        val port = MachineAddress.typedApiPort(text)
        if (port != null) apiPort = port.toString()
        else if (MachineAddress.typedApiPort(address) != null) apiPort = MachineAddress.DEFAULT_API_PORT.toString()
        address = text
        vm.reset()
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.add_intro), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(address, ::typeAddress, Modifier.fillMaxWidth().testTag("machineAddress"),
            label = { Text(stringResource(R.string.field_address)) },
            supportingText = { Text(stringResource(R.string.field_address_help)) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        TextButton(onClick = { showWhere = !showWhere }) { Text(stringResource(R.string.conn_find_address)) }
        if (showWhere) Text(stringResource(R.string.conn_find_address_body), style = MaterialTheme.typography.bodyMedium)

        if (permissionRefused) LocalNetworkCard(refused = true, onAllow = {})
        else if (Build.VERSION.SDK_INT >= API_37) Text(stringResource(R.string.local_network_reason), style = MaterialTheme.typography.bodySmall)

        val done = check as? AddMachineViewModel.Check.Done
        val running = check is AddMachineViewModel.Check.Running
        CheckOutcome(check)

        // Save checks the address first when that has not been done, so one press is enough.
        LaunchedEffect(check) {
            if (done != null) {
                apiPort = done.address.apiPort.toString()
                // The key is what stands in the way, and its field is under More options.
                if (done.result.reachable && !done.canSave && done.keyGiven) showMore = true
            }
            if (!saveAfterCheck || running) return@LaunchedEffect
            saveAfterCheck = false
            if (done?.canSave == true) vm.save(name, key, onSaved)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(
                onClick = { if (done?.canSave == true) vm.save(name, key, onSaved) else { saveAfterCheck = true; runCheck() } },
                enabled = address.isNotBlank() && !running,
                modifier = Modifier.testTag("saveMachine"),
            ) { Text(stringResource(if (check.failed) R.string.conn_try_again else R.string.machine_save)) }
            // After a failure Try again does both.
            if (!check.failed) OutlinedButton(onClick = { saveAfterCheck = false; runCheck() }, enabled = address.isNotBlank() && !running) {
                Text(stringResource(R.string.machine_check))
            }
            if (running) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
        }

        TextButton(onClick = { showMore = !showMore }, modifier = Modifier.testTag("moreOptions")) {
            Text(stringResource(R.string.conn_more_options))
            Icon(if (showMore) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
        }
        if (showMore) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(apiPort, { apiPort = it.filter(Char::isDigit); vm.reset() }, Modifier.weight(1f).testTag("apiPort"),
                    label = { Text(stringResource(R.string.field_api_port)) }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                OutlinedTextField(uiPort, { uiPort = it.filter(Char::isDigit); vm.reset() }, Modifier.weight(1f),
                    label = { Text(stringResource(R.string.field_ui_port)) }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            }
            OutlinedTextField(key, { key = it; vm.reset() }, Modifier.fillMaxWidth(),
                label = { Text(stringResource(R.string.field_api_key)) },
                supportingText = { Text(stringResource(R.string.field_api_key_help)) },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false))
            OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(),
                label = { Text(stringResource(R.string.field_name)) }, singleLine = true)
        }

        Text(stringResource(R.string.conn_scan_heading), style = MaterialTheme.typography.titleSmall)
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.pair_offer), style = MaterialTheme.typography.bodyMedium)
                OutlinedButton(onClick = onScan, modifier = Modifier.testTag("scanQr")) { Text(stringResource(R.string.pair_scan)) }
            }
        }
    }
}

/** What the last check found: the computer's answer, or what is wrong and what to do. */
@Composable
internal fun CheckOutcome(check: AddMachineViewModel.Check) {
    when (check) {
        AddMachineViewModel.Check.Idle, AddMachineViewModel.Check.Running -> Unit
        AddMachineViewModel.Check.KeyNotSaved -> Text(stringResource(R.string.conn_key_not_saved), color = MaterialTheme.colorScheme.error)
        is AddMachineViewModel.Check.Invalid -> Text(
            stringResource(
                when (check.problem) {
                    null -> R.string.error_home_network_only
                    InvalidAddress.Problem.NUMBERS -> R.string.conn_bad_numbers
                    InvalidAddress.Problem.PORT -> R.string.conn_bad_port
                    InvalidAddress.Problem.NOT_AN_ADDRESS -> R.string.conn_bad_address
                }
            ),
            color = MaterialTheme.colorScheme.error,
        )
        is AddMachineViewModel.Check.Done -> ProbeReport(check.result, check.keyGiven, onAddKey = null)
    }
}

/** What the machine answered and what this phone may do there. */
@Composable
fun ProbeReport(r: ProbeResult, keyGiven: Boolean, onAddKey: (() -> Unit)?, onOpenWeb: (() -> Unit)? = null, paired: Boolean = false, onRetry: (() -> Unit)? = null) {
    val err = r.error
    if (err != null) {
        when {
            err is GxError.Refused -> RefusalNotice(err, onAddKey, onRetry = onRetry)
            r.needsUpdate && onOpenWeb != null -> NeedsUpdateCard(NativeScreen.MACHINES, r.version, onOpenWeb)
            else -> Text(errorText(err), color = MaterialTheme.colorScheme.error)
        }
        return
    }
    val a = r.auth ?: return
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.probe_machine, a.machine ?: "?", r.version ?: "?"), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.probe_latency, r.latencyMs ?: 0))
            if (NativeScreen.MACHINES.machineIsOlder(r.version)) {
                Text(stringResource(R.string.version_older, NativeScreen.MACHINES.writtenAgainst), color = MaterialTheme.colorScheme.error)
            }
            HorizontalDivider()
            AccessSummary(a, keyGiven, paired)
        }
    }
}

@Composable
private fun AccessSummary(a: AuthStatusDto, keyGiven: Boolean, paired: Boolean) {
    when {
        paired -> Text(stringResource(R.string.pair_paired_line))
        keyGiven && a.keyOk -> Text(stringResource(R.string.access_key_ok))
        keyGiven && !a.keyRequired -> Text(stringResource(R.string.access_key_but_none_on_machine), color = MaterialTheme.colorScheme.error)
        keyGiven -> Text(stringResource(R.string.access_key_wrong), color = MaterialTheme.colorScheme.error)
        !a.keyRequired -> Text(stringResource(R.string.access_machine_has_no_key))
        else -> Text(stringResource(R.string.access_no_key_given))
    }
    Text(
        if (a.canRunProtected) stringResource(R.string.can_run_protected_yes) else stringResource(R.string.can_run_protected_no),
        style = MaterialTheme.typography.bodyMedium,
    )
    Text(
        if (a.networkAccess) stringResource(R.string.network_access_on) else stringResource(R.string.network_access_off),
        style = MaterialTheme.typography.bodySmall,
    )
    if (!a.canRunProtected && a.protected.isNotEmpty()) {
        Text(stringResource(R.string.protected_list_title), style = MaterialTheme.typography.labelLarge)
        a.protected.forEach { Text("• $it", style = MaterialTheme.typography.bodySmall) }
        Text(stringResource(R.string.where_key_is_created), style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
fun MachineDetailScreen(
    onOpenWeb: () -> Unit,
    onRemoved: () -> Unit,
    vm: MachineDetailViewModel = hiltViewModel(),
) {
    val machine by vm.machine.collectAsStateWithLifecycle()
    // The demo has no address, key or web UI: only what it is and the way out, and nothing to hide from a screenshot.
    machine?.takeIf { it.isDemo }?.let { demo ->
        Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(demo.name, style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                DemoChip()
            }
            Text(stringResource(R.string.demo_detail_body), style = MaterialTheme.typography.bodyMedium)
            OutlinedButton(onClick = { vm.remove(onRemoved) }, modifier = Modifier.testTag("leaveDemo")) { Text(stringResource(R.string.demo_leave)) }
        }
        return
    }
    SecureScreen()
    val probe by vm.probe.collectAsStateWithLifecycle()
    val keySaved by vm.keySaved.collectAsStateWithLifecycle()
    val keyState by vm.keyState.collectAsStateWithLifecycle()
    val removing by vm.removing.collectAsStateWithLifecycle()
    var newKey by remember { mutableStateOf("") }
    var confirmRemove by remember { mutableStateOf(false) }
    var showKeyField by remember { mutableStateOf(false) }
    var name by remember(machine?.name) { mutableStateOf(machine?.name ?: "") }
    LaunchedEffect(vm.id) { vm.refresh() }
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val m = machine ?: return
    com.guaardvark.mobile.ui.common.RefreshBox(pulling, { vm.pull() }, Modifier.fillMaxSize()) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp).testTag("machineDetail"),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusDot(probe?.reachable)
            Spacer(Modifier.width(8.dp))
            Text(m.name, style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            IconButton(onClick = { vm.refresh() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
        }
        m.addresses.forEach {
            // A paired machine is reached through its Remote Access service, which has no web UI port.
            Text(if (m.paired) it.apiBase.toString() else stringResource(R.string.address_line, it.apiBase.toString(), it.uiPort), style = MaterialTheme.typography.bodySmall)
        }
        val p = probe
        LocalNetworkPrompt(p?.reachable == false) { vm.refresh() }
        if (p == null) CircularProgressIndicator() else ProbeReport(p, keySaved, onAddKey = if (m.paired) null else ({ showKeyField = true }), onOpenWeb = onOpenWeb, paired = m.paired, onRetry = { vm.refresh() })
        if (m.paired) {
            HorizontalDivider()
            PairedSection(m, reachable = p?.reachable)
        } else {
            Button(onClick = onOpenWeb) { Text(stringResource(R.string.open_web_ui)) }

            HorizontalDivider()
            Text(tr("settingsAccess.apiKey.keyLabel"), style = MaterialTheme.typography.titleMedium)
            Text(if (keySaved) stringResource(R.string.key_saved_here) else stringResource(R.string.key_none_saved))
            if (showKeyField || !keySaved) {
                OutlinedTextField(newKey, { newKey = it }, Modifier.fillMaxWidth(),
                    label = { Text(stringResource(R.string.field_api_key)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false))
            }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (showKeyField || !keySaved) {
                    Button(onClick = { vm.setKey(newKey); newKey = "" }, enabled = newKey.isNotBlank() && keyState != MachineDetailViewModel.KeyState.Checking) {
                        Text(if (keySaved) tr("settingsAccess.apiKey.replace") else stringResource(R.string.key_add))
                    }
                } else {
                    OutlinedButton(onClick = { showKeyField = true }) { Text(tr("settingsAccess.apiKey.replace")) }
                }
                if (keySaved) OutlinedButton(onClick = vm::removeKey) { Text(tr("settingsAccess.apiKey.remove")) }
            }
            when (val k = keyState) {
                MachineDetailViewModel.KeyState.NotSaved -> Text(stringResource(R.string.conn_key_not_saved), color = MaterialTheme.colorScheme.error)
                MachineDetailViewModel.KeyState.Checking -> CircularProgressIndicator()
                MachineDetailViewModel.KeyState.Saved -> Text(stringResource(R.string.key_saved_ok))
                is MachineDetailViewModel.KeyState.Failed -> Text(
                    if (k.keyNotAccepted) stringResource(R.string.access_key_wrong) else k.error?.let { errorText(it) } ?: "",
                    color = MaterialTheme.colorScheme.error,
                )
                MachineDetailViewModel.KeyState.Idle -> Unit
            }
        }

        HorizontalDivider()
        OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.field_name)) }, singleLine = true)
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = { vm.rename(name) }, enabled = name.isNotBlank() && name != m.name) { Text(stringResource(R.string.rename)) }
            TextButton(onClick = { confirmRemove = true }, enabled = !removing) { Text(stringResource(R.string.machine_remove)) }
            if (removing) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
        }
    }
    }
    if (confirmRemove) {
        AlertDialog(
            onDismissRequest = { confirmRemove = false },
            title = { Text(stringResource(R.string.machine_remove)) },
            text = { Text(stringResource(if (m.paired) R.string.pair_remove_body else R.string.machine_remove_body, m.name)) },
            confirmButton = { TextButton(onClick = { confirmRemove = false; vm.remove(onRemoved) }) { Text(stringResource(R.string.machine_remove)) } },
            dismissButton = { TextButton(onClick = { confirmRemove = false }) { Text(tr("common.cancel")) } },
        )
    }
}

/**
 * A machine added by QR code: no API key to manage, and what the phone needs to reach
 * it away from home. The Tailscale app does the carrying; this only points to it.
 */
@Composable
private fun PairedSection(m: SavedMachine, reachable: Boolean?) {
    val context = LocalContext.current
    Text(stringResource(R.string.pair_title), style = MaterialTheme.typography.titleMedium)
    if (m.needsNewScan) {
        Card(
            Modifier.fillMaxWidth().testTag("pairScanAgain"),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer),
        ) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.pair_scan_again_title), style = MaterialTheme.typography.titleSmall)
                Text(stringResource(R.string.pair_scan_again_body), style = MaterialTheme.typography.bodyMedium)
            }
        }
        return
    }
    Text(stringResource(R.string.pair_paired_body))
    val installed = TailscaleApp.installed(context)
    val connected = HomeNetwork.vpnUp()
    val message = when {
        m.remote == null -> stringResource(R.string.pair_away_not_set_up, m.name)
        !installed -> stringResource(R.string.pair_away_install)
        !connected -> stringResource(R.string.pair_away_connect)
        else -> stringResource(R.string.pair_away_ready)
    }
    Card(
        Modifier.fillMaxWidth().testTag("pairAway"),
        colors = if (reachable == false && m.remote != null && (!installed || !connected)) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)
        else CardDefaults.cardColors(),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.pair_away_title), style = MaterialTheme.typography.titleSmall)
            Text(message, style = MaterialTheme.typography.bodyMedium)
            if (m.remote != null && (!installed || !connected)) {
                Button(onClick = { TailscaleApp.open(context) }) {
                    Text(stringResource(if (installed) R.string.pair_open_tailscale else R.string.pair_get_tailscale))
                }
            }
        }
    }
}
