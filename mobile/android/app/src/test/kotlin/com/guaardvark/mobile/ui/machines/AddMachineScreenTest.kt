package com.guaardvark.mobile.ui.machines

import android.content.Context
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.R
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.net.AuthStatusDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.InvalidAddress
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.ProbeResult
import com.guaardvark.mobile.net.RefusalParser
import com.guaardvark.mobile.net.UnreachableReason
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.unreachableText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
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
import java.net.ServerSocket

/** Adding a computer by its address: what is asked for, and what a failed check says. */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class AddMachineScreenTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val secrets = SecretStore(context)
    private val connections = Connections(context, secrets, db.machineStatus(), MediaCaches(context))

    @Before fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())

    @After fun tearDown() {
        db.close()
        Dispatchers.resetMain()
    }

    private fun text(id: Int) = context.getString(id)

    private fun show(): AddMachineViewModel {
        val vm = AddMachineViewModel(store, secrets, connections, db.machineStatus())
        rule.setContent { WithWebStrings { AddMachineScreen(onSaved = {}, vm = vm) } }
        return vm
    }

    private fun refusedByNetworkAccess(needed: String) = RefusalParser.parse(403,
        """{"error":"Network Access on box is set to This machine only.","code":"network_access_device_refused","needed":"$needed"}""", "/api/version") as GxError.Refused

    @Test fun aPortTypedInTheAddressFillsThePortField() {
        show()
        rule.onAllNodesWithTag("apiPort").assertCountEquals(0)
        rule.onNodeWithTag("moreOptions").performScrollTo().performClick()
        rule.onNodeWithTag("machineAddress").performScrollTo().performTextInput("192.168.1.20:5055")
        rule.onNodeWithTag("apiPort").assertTextContains("5055")
        rule.onNodeWithTag("machineAddress").performTextReplacement("http://192.168.1.20:5173/chat")
        rule.onNodeWithTag("apiPort").assertTextContains("5000")
    }

    @Test fun aMistypedAddressIsSaidAboveTheButtonsWithTryAgain() {
        show()
        rule.onNodeWithTag("machineAddress").performTextInput("192.168.1.300")
        rule.onNodeWithTag("saveMachine").performScrollTo().performClick()
        val error = rule.onNodeWithText(text(R.string.conn_bad_numbers)).performScrollTo().assertIsDisplayed()
        val button = rule.onNodeWithTag("saveMachine").assertIsEnabled().assertTextContains(text(R.string.conn_try_again))
        assertTrue(error.fetchSemanticsNode().positionInRoot.y < button.fetchSemanticsNode().positionInRoot.y)
    }

    @Test fun aClosedPortSaysGuaardvarkIsNotRunningThere() {
        val vm = show()
        val port = ServerSocket(0).use { it.localPort }
        rule.onNodeWithTag("machineAddress").performTextInput("127.0.0.1:$port")
        rule.onNodeWithTag("saveMachine").performScrollTo().performClick()
        rule.waitUntil(10_000) { vm.check.value is AddMachineViewModel.Check.Done }
        rule.onNodeWithText(text(R.string.conn_refused)).performScrollTo().assertIsDisplayed()
        rule.onNodeWithTag("saveMachine").assertTextContains(text(R.string.conn_try_again))
    }

    @Test fun networkAccessRefusalShowsTheStepsAndTriesAgain() {
        var retried = 0
        rule.setContent { WithWebStrings { RefusalNotice(refusedByNetworkAccess("local"), onAddKey = {}, onRetry = { retried++ }) } }
        rule.onNodeWithText(text(R.string.conn_access_title)).assertIsDisplayed()
        rule.onNodeWithText(text(R.string.conn_access_body_local)).assertIsDisplayed()
        rule.onAllNodesWithText(text(R.string.refusal_add_key)).assertCountEquals(0)
        rule.onNodeWithText(text(R.string.conn_try_again)).performClick()
        assertEquals(1, retried)
    }

    @Test fun aPhoneOutsideTheNetworkIsToldToChooseInternet() {
        rule.setContent { WithWebStrings { RefusalNotice(refusedByNetworkAccess("internet"), onAddKey = null) } }
        rule.onNodeWithText(text(R.string.conn_access_body_internet)).assertIsDisplayed()
        rule.onAllNodesWithText(text(R.string.conn_try_again)).assertCountEquals(0)
    }

    @Test fun eachReasonHasItsOwnWords() {
        val said = mutableMapOf<String, String>()
        rule.setContent {
            UnreachableReason.entries.forEach { said[it.name] = unreachableText(it, onMobileData = false) }
            said["MOBILE"] = unreachableText(UnreachableReason.NO_ANSWER, onMobileData = true)
        }
        rule.waitForIdle()
        assertEquals(5, said.values.toSet().size)
        assertEquals(text(R.string.conn_mobile_data), said["MOBILE"])
        assertEquals(text(R.string.conn_name_not_found), said["NAME_NOT_FOUND"])
    }

    @Test fun aKeyThePhoneCannotStoreIsSaid() {
        rule.setContent { WithWebStrings { CheckOutcome(AddMachineViewModel.Check.KeyNotSaved) } }
        rule.onNodeWithText(text(R.string.conn_key_not_saved)).assertIsDisplayed()
        assertTrue(AddMachineViewModel.Check.KeyNotSaved.failed)
        assertTrue(AddMachineViewModel.Check.Invalid(InvalidAddress.Problem.NUMBERS).failed)
        assertFalse(AddMachineViewModel.Check.Idle.failed)
    }

    /** An unreadable keyset fails the same way a broken Keystore does: the key cannot be encrypted. */
    @Test fun savingWithoutAWorkingKeyStorageSaysSoAndSavesNothing() {
        val keyset = context.getSharedPreferences("gx_keyset", Context.MODE_PRIVATE)
        keyset.edit().putString("gx_api_keys", "not a keyset").commit()
        MockWebServer().use { server ->
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest) = when (request.path) {
                    "/api/version" -> MockResponse().setHeader("Content-Type", "application/json").setBody("""{"version":"3.11.0"}""")
                    "/api/auth/status" -> MockResponse().setHeader("Content-Type", "application/json").setBody("""{"key_required":true,"key_ok":true}""")
                    else -> MockResponse().setResponseCode(404)
                }
            }
            server.start()
            val vm = show()
            var saved = false
            vm.check("127.0.0.1:${server.port}", "5000", "5173", "k-123")
            rule.waitUntil(10_000) { (vm.check.value as? AddMachineViewModel.Check.Done)?.canSave == true }
            vm.save("box", "k-123") { saved = true }
            rule.waitUntil(10_000) { vm.check.value is AddMachineViewModel.Check.KeyNotSaved }
            rule.onNodeWithText(text(R.string.conn_key_not_saved)).performScrollTo().assertIsDisplayed()
            assertFalse(saved)
            assertTrue(runBlocking { store.machines.first() }.none { it.name == "box" })
        }
        keyset.edit().clear().commit()
    }

    @Test fun theLocalNetworkIsAskedForOnlyWhereAndroidNeedsIt() {
        assertTrue(localNetworkMissing(sdk = 37, granted = false))
        assertFalse(localNetworkMissing(sdk = 37, granted = true))
        assertFalse(localNetworkMissing(sdk = 36, granted = false))
        var asked = 0
        rule.setContent { WithWebStrings { LocalNetworkCard(refused = false, onAllow = { asked++ }) } }
        rule.onNodeWithText(text(R.string.conn_allow_network)).performClick()
        assertEquals(1, asked)
    }

    @Test fun aRefusedLocalNetworkPointsToTheSystemSettings() {
        rule.setContent { WithWebStrings { LocalNetworkCard(refused = true, onAllow = {}) } }
        rule.onNodeWithText(text(R.string.local_network_refused)).assertIsDisplayed()
        rule.onNodeWithText(text(R.string.open_system_settings)).assertIsDisplayed()
        rule.onAllNodesWithText(text(R.string.conn_allow_network)).assertCountEquals(0)
    }

    private val address = MachineAddress("192.168.1.20")
    private val answers = ProbeResult(true, 3, "3.11.0", auth = AuthStatusDto())
    private val refused = ProbeResult(false, error = GxError.Unreachable(java.net.ConnectException("Connection refused")))

    private fun tried(portTyped: Boolean, from: MachineAddress = address, answer: (Int) -> ProbeResult): Pair<List<Int>, Pair<MachineAddress, ProbeResult>> = runBlocking {
        val ports = mutableListOf<Int>()
        ports to probeWithMacPort(from, portTyped) { ports += it.apiPort; answer(it.apiPort) }
    }

    @Test fun theMacPortIsTriedWhenTheNormalOneFails() {
        val (ports, found) = tried(portTyped = false) { if (it == 5055) answers else refused }
        assertEquals(listOf(5000, 5055), ports)
        assertEquals(5055, found.first.apiPort)
        // macOS itself answers 403 on port 5000, without a word of ours.
        val airplay = ProbeResult(true, error = RefusalParser.parse(403, "", "/api/version"))
        assertEquals(5055, tried(portTyped = false) { if (it == 5055) answers else airplay }.second.first.apiPort)
    }

    @Test fun theMacPortIsLeftAloneOtherwise() {
        assertEquals(listOf(5000), tried(portTyped = false) { answers }.first)
        assertEquals("the person named the port", listOf(5000), tried(portTyped = true) { refused }.first)
        assertEquals(listOf(5001), tried(portTyped = false, from = address.copy(apiPort = 5001)) { refused }.first)
        val keptOut = ProbeResult(true, error = refusedByNetworkAccess("local"))
        assertEquals("that is Guaardvark", listOf(5000), tried(portTyped = false) { keptOut }.first)
        val (ports, found) = tried(portTyped = false) { refused }
        assertEquals(listOf(5000, 5055), ports)
        assertEquals("the first failure is the one shown", 5000, found.first.apiPort)
    }
}
