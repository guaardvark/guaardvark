package com.guaardvark.mobile.pair

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.PairedMachines
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.net.AwayInvite
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.ui.Routes
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File

/** External away links enter through PairLinkActivity and reach the same handling as scanned ones. */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PairLinkTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val secrets = SecretStore(context)
    private val caches = MediaCaches(context)
    private val connections = Connections(context, secrets, db.machineStatus(), caches)
    private val paired = PairedMachines(store, secrets, connections)

    private val pin = "q".repeat(43)
    private val awayLink = "guaardvark://away?v=1&n=box&r=https://box.tail1234.${PairingInvite.TAILNET_DOMAIN}&f=$pin"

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
    fun manifestAcceptsPairAndAwayUnderPairScheme() {
        val mainDir = generateSequence(File("").absoluteFile) { it.parentFile }
            .map { File(it, "src/main") }
            .firstOrNull { File(it, "AndroidManifest.xml").isFile }
            ?: File("app/src/main")
        val manifest = File(mainDir, "AndroidManifest.xml").readText()
        val activityBlock = manifest.substringAfter("android:name=\".pair.PairLinkActivity\"").substringBefore("</activity>")
        assertTrue(activityBlock.contains("""<data android:scheme="${'$'}{pairScheme}" android:host="pair" />"""))
        assertTrue(activityBlock.contains("""<data android:scheme="${'$'}{pairScheme}" android:host="away" />"""))
    }

    @Test
    fun awayLinkOpensConfirmationThroughPairInbox() {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(awayLink))
        val activity = Robolectric.buildActivity(PairLinkActivity::class.java, intent).create().get()
        assertEquals(awayLink, PairInbox.peek())
        val next = shadowOf(activity).nextStartedActivity
        assertEquals(MainActivity::class.java.name, next.component?.className)
        assertEquals(Routes.PAIR_CONFIRM, next.getStringExtra(Notifier.EXTRA_ROUTE))
    }

    @Test
    fun unrelatedLinkIsIgnored() {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse("https://example.org/away"))
        val activity = Robolectric.buildActivity(PairLinkActivity::class.java, intent).create().get()
        assertNull(PairInbox.peek())
        assertNull(shadowOf(activity).nextStartedActivity)
    }

    @Test
    fun awayLinkReachesTheSameHandlingAsAScannedAwayCode() = runBlocking {
        // 1. From the phone's camera via PairLinkActivity -> PairInbox -> PairViewModel.confirm.
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(awayLink))
        Robolectric.buildActivity(PairLinkActivity::class.java, intent).create()

        val vmFromLink = PairViewModel(paired, connections)
        assertNull(vmFromLink.offered)
        assertEquals(AwayInvite.parse(awayLink).getOrThrow(), vmFromLink.offeredAway)
        assertNull(vmFromLink.offeredProblem)

        vmFromLink.confirm("Test phone", localNetworkAllowed = true)
        assertNull(PairInbox.peek())
        val fromLink = withTimeout(5_000) {
            vmFromLink.state.first { it is PairViewModel.State.Scanning && it.notice != null }
        }

        // 2. From the in-app scanner via PairViewModel.onScanned.
        val vmFromScan = PairViewModel(paired, connections)
        vmFromScan.onScanned(awayLink, "Test phone", localNetworkAllowed = true)
        val fromScan = withTimeout(5_000) {
            vmFromScan.state.first { it is PairViewModel.State.Scanning && it.notice != null }
        }

        assertEquals(PairViewModel.State.Scanning(PairingInvite.Problem.AWAY_NO_MACHINE), fromScan)
        assertEquals(fromScan, fromLink)
    }
}
