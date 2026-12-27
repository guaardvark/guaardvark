package com.guaardvark.mobile.pair

import android.content.Context
import androidx.compose.material3.Text
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.R
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.PairedMachines
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.ui.Routes
import com.guaardvark.mobile.ui.screenTitle
import com.guaardvark.mobile.ui.shell.Workspaces
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Pair and away confirmation screen: title, host-only addresses, technical details, and failure actions. */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PairConfirmScreenTest {
    @get:Rule val rule = createComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val secrets = SecretStore(context)
    private val caches = MediaCaches(context)
    private val connections = Connections(context, secrets, db.machineStatus(), caches)
    private val paired = PairedMachines(store, secrets, connections)

    private val pin = "q".repeat(43)
    private val remoteHost = "box.tail1234.${PairingInvite.TAILNET_DOMAIN}"
    private val awayLink = "guaardvark://away?v=1&n=box&r=https://$remoteHost&f=$pin"
    private val pairLink = "guaardvark://pair?v=2&c=abc123&n=box&f=$pin&l=https://192.168.1.20:5443"

    @Before
    fun setUp() {
        Dispatchers.setMain(UnconfinedTestDispatcher())
        PairInbox.clear()
    }

    @After
    fun tearDown() = runBlocking {
        PairInbox.clear()
        store.machines.first().forEach { store.remove(it.id) }
        db.close()
        Dispatchers.resetMain()
    }

    @Test
    fun topBarTitleMatchesAwayOrPairConfirm() {
        val home = Workspaces.byId(Workspaces.HOME)
        var awayTitle = ""
        var pairTitle = ""
        rule.setContent {
            WithWebStrings {
                awayTitle = screenTitle(Routes.PAIR_CONFIRM, home, pairConfirmIsAway = true)
                pairTitle = screenTitle(Routes.PAIR_CONFIRM, home, pairConfirmIsAway = false)
                Text(awayTitle)
            }
        }
        rule.waitForIdle()
        assertEquals(context.getString(R.string.pair_away_title), awayTitle)
        assertEquals(context.getString(R.string.machine_add), pairTitle)
    }

    @Test
    fun aKeyThePhoneCannotStoreIsSaidNotThrown() {
        assertTrue(java.security.KeyStoreException("AndroidKeyStore").isKeyStorageFailure())
        assertTrue(java.security.ProviderException("Keystore operation failed").isKeyStorageFailure())
        assertFalse(IllegalStateException("a bug").isKeyStorageFailure())
        assertFalse(com.guaardvark.mobile.net.GxError.NotFound("/x").isKeyStorageFailure())
        var said = ""
        rule.setContent { said = failureText(PairViewModel.State.KeyNotSaved) }
        rule.waitForIdle()
        assertEquals(context.getString(R.string.conn_pair_not_saved), said)
    }

    @Test
    fun awayConfirmShowsHostOnlyUntilTechnicalDetailsExpanded() {
        PairInbox.offer(awayLink)
        val vm = PairViewModel(paired, connections)
        var reportedAway: Boolean? = null

        rule.setContent {
            WithWebStrings {
                PairConfirmScreen(
                    onPaired = {},
                    onCancel = {},
                    onAwayMode = { reportedAway = it },
                    vm = vm,
                )
            }
        }
        rule.waitForIdle()
        assertEquals(true, reportedAway)
        rule.onNodeWithTag("pairConfirmHost").assertTextEquals(remoteHost)
        rule.onAllNodesWithTag("pairConfirmRawAddress").assertCountEquals(0)

        rule.onNodeWithTag("pairTechnicalDetails").performClick()
        rule.onNodeWithTag("pairConfirmRawAddress").assertTextEquals("https://$remoteHost/")
    }

    @Test
    fun pairConfirmShowsHostOnlyUntilTechnicalDetailsExpanded() {
        PairInbox.offer(pairLink)
        val vm = PairViewModel(paired, connections)
        var reportedAway: Boolean? = null

        rule.setContent {
            WithWebStrings {
                PairConfirmScreen(
                    onPaired = {},
                    onCancel = {},
                    onAwayMode = { reportedAway = it },
                    vm = vm,
                )
            }
        }
        rule.waitForIdle()
        assertEquals(false, reportedAway)
        rule.onNodeWithTag("pairConfirmHost").assertTextEquals("192.168.1.20")
        rule.onAllNodesWithTag("pairConfirmRawAddress").assertCountEquals(0)

        rule.onNodeWithTag("pairTechnicalDetails").performClick()
        rule.onNodeWithTag("pairConfirmRawAddress").assertTextEquals("https://192.168.1.20:5443/")
    }

    @Test
    fun failedAwayLinkOffersScanAgainAndClose() {
        PairInbox.offer(awayLink)
        val vm = PairViewModel(paired, connections)
        var scannedAgain = false
        var closed = false

        rule.setContent {
            WithWebStrings {
                PairConfirmScreen(
                    onPaired = {},
                    onCancel = { closed = true },
                    onScanAgain = { scannedAgain = true },
                    vm = vm,
                )
            }
        }
        rule.onNodeWithTag("pairConfirm").performClick()
        rule.waitForIdle()

        rule.onNodeWithTag("pairError").assertExists()
        rule.onNodeWithTag("pairScanAgain").assertTextEquals(context.getString(R.string.pair_scan_again))
        rule.onNodeWithTag("pairClose").assertTextEquals("Close")

        rule.onNodeWithTag("pairScanAgain").performClick()
        assertTrue(scannedAgain)
        assertFalse(closed)

        rule.onNodeWithTag("pairClose").performClick()
        assertTrue(closed)
    }

    @Test
    fun awayAddedMessageAndDoneStateFlagMatch() {
        assertEquals("Away-from-home address added.", context.getString(R.string.pair_away_added))
        assertFalse(PairViewModel.State.Done("m1").awayAdded)
        assertTrue(PairViewModel.State.Done("m1", awayAdded = true).awayAdded)
    }
}
