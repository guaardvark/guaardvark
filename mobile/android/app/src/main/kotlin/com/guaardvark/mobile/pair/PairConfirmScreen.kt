package com.guaardvark.mobile.pair

import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.errorText
import java.util.concurrent.atomic.AtomicReference

/**
 * A pairing link handed to the app from outside, kept until the confirmation screen has shown it.
 * Held in memory only: a link is good for five minutes and is never worth restoring.
 */
object PairInbox {
    private val pending = AtomicReference<String?>(null)
    fun offer(link: String) = pending.set(link)
    fun peek(): String? = pending.get()
    fun clear() = pending.set(null)
}

/**
 * "Pair this phone with <machine>?" for a pairing link opened from outside the app: the phone's
 * own camera app reading the machine's QR, or any link another app or page chose to send. It
 * names the machine and the addresses the app would connect to. Pair redeems the code; Cancel,
 * Back or leaving the screen uses nothing.
 */
@Composable
fun PairConfirmScreen(onPaired: (String) -> Unit, onCancel: () -> Unit, vm: PairViewModel = hiltViewModel()) {
    val context = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    val name = remember { deviceName(context) }
    val invite = vm.offered
    val awayInvite = vm.offeredAway
    fun localNetworkAllowed() = Build.VERSION.SDK_INT < API_37 || granted(context, LOCAL_NETWORK_PERMISSION)
    val localNetworkLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        vm.continueAfterLocalNetwork(name)
    }
    LaunchedEffect(state) {
        when (val s = state) {
            is PairViewModel.State.Done -> onPaired(s.machineId)
            is PairViewModel.State.NeedsLocalNetwork -> localNetworkLauncher.launch(LOCAL_NETWORK_PERMISSION)
            else -> Unit
        }
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        when (val s = state) {
            is PairViewModel.State.Scanning -> when {
                s.notice != null -> {
                    Text(problemText(s.notice), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("pairError"))
                    OutlinedButton(onClick = onCancel) { Text(tr("common.cancel")) }
                }
                invite != null -> {
                    Text(
                        if (invite.machineName.isBlank()) stringResource(R.string.pair_confirm_title_unnamed)
                        else stringResource(R.string.pair_confirm_title, invite.machineName),
                        style = MaterialTheme.typography.titleLarge,
                        modifier = Modifier.testTag("pairConfirmTitle"),
                    )
                    Text(stringResource(R.string.pair_confirm_body), style = MaterialTheme.typography.bodyMedium)
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(stringResource(R.string.pair_confirm_addresses), style = MaterialTheme.typography.labelLarge)
                            invite.addresses.forEach { Text(it.apiBase.toString(), style = MaterialTheme.typography.bodyMedium) }
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Button(onClick = { vm.confirm(name, localNetworkAllowed()) }, modifier = Modifier.testTag("pairConfirm")) {
                            Text(stringResource(R.string.pair_confirm_pair))
                        }
                        OutlinedButton(onClick = { vm.decline(); onCancel() }, modifier = Modifier.testTag("pairCancel")) {
                            Text(tr("common.cancel"))
                        }
                    }
                }
                awayInvite != null -> {
                    Text(
                        if (awayInvite.machineName.isBlank()) stringResource(R.string.pair_confirm_away_title_unnamed)
                        else stringResource(R.string.pair_confirm_away_title, awayInvite.machineName),
                        style = MaterialTheme.typography.titleLarge,
                        modifier = Modifier.testTag("pairConfirmTitle"),
                    )
                    Text(stringResource(R.string.pair_confirm_away_body), style = MaterialTheme.typography.bodyMedium)
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(stringResource(R.string.pair_confirm_addresses), style = MaterialTheme.typography.labelLarge)
                            Text(awayInvite.remote.apiBase.toString(), style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Button(onClick = { vm.confirm(name, localNetworkAllowed()) }, modifier = Modifier.testTag("pairConfirm")) {
                            Text(stringResource(R.string.pair_confirm_away_add))
                        }
                        OutlinedButton(onClick = { vm.decline(); onCancel() }, modifier = Modifier.testTag("pairCancel")) {
                            Text(tr("common.cancel"))
                        }
                    }
                }
                else -> {
                    Text(vm.offeredProblem?.let { problemText(it) } ?: stringResource(R.string.pair_confirm_nothing))
                    OutlinedButton(onClick = { vm.decline(); onCancel() }) { Text(tr("common.cancel")) }
                }
            }
            is PairViewModel.State.AddingAway -> {
                CircularProgressIndicator()
                Text(stringResource(R.string.pair_away_adding))
            }
            is PairViewModel.State.NeedsLocalNetwork, is PairViewModel.State.Pairing, is PairViewModel.State.Done -> {
                CircularProgressIndicator()
                val machine = (s as? PairViewModel.State.Pairing)?.machineName.orEmpty()
                Text(if (machine.isBlank()) stringResource(R.string.pair_working) else stringResource(R.string.pair_working_with, machine))
            }
            is PairViewModel.State.Failed -> {
                Text(errorText(s.error), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("pairError"))
                OutlinedButton(onClick = onCancel) { Text(tr("common.cancel")) }
            }
        }
    }
}
