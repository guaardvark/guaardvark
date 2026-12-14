package com.guaardvark.mobile.launch

import android.annotation.SuppressLint
import androidx.core.net.toUri
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.ColorFilter
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.notify.Notifier
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * The app's shortcuts from outside it: three quick-settings tiles and a home-screen widget,
 * each opening New chat, Voice or Create on the current machine. They open MainActivity with
 * the screen's route name only (as a notification does); nothing else is in the Intent.
 */
enum class Shortcut(val route: String, val label: Int, val icon: Int) {
    NEW_CHAT("chat/new", R.string.shortcut_new_chat, R.drawable.ic_tile_chat),
    VOICE("voice", R.string.shortcut_voice, R.drawable.ic_tile_mic),
    CREATE("create", R.string.shortcut_create, R.drawable.ic_tile_add),
    ;

    /** A distinct data URI per shortcut, so their PendingIntents are not merged by the system. */
    fun intent(context: Context): Intent = Intent(context, MainActivity::class.java)
        .setData("guaardvark-shortcut:$route".toUri())
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        .putExtra(Notifier.EXTRA_ROUTE, route)
}

@EntryPoint
@InstallIn(SingletonComponent::class)
interface ShortcutEntryPoint {
    fun machineStore(): MachineStore
}

/** The current machine's name, or null with none saved. */
suspend fun currentMachineName(context: Context): String? {
    val store = EntryPointAccessors.fromApplication(context.applicationContext, ShortcutEntryPoint::class.java).machineStore()
    return combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }.first()?.name
}

/** One quick-settings tile; the subtitle names the machine it opens on (Android 10+). */
abstract class ShortcutTile(private val shortcut: Shortcut) : TileService() {
    private var scope: CoroutineScope? = null

    override fun onStartListening() {
        val s = CoroutineScope(SupervisorJob() + Dispatchers.Main).also { scope = it }
        s.launch {
            val tile = qsTile ?: return@launch
            val name = currentMachineName(this@ShortcutTile)
            tile.label = getString(shortcut.label)
            tile.icon = Icon.createWithResource(this@ShortcutTile, shortcut.icon)
            tile.state = if (name != null) Tile.STATE_INACTIVE else Tile.STATE_UNAVAILABLE
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) tile.subtitle = name
            tile.updateTile()
        }
    }

    override fun onStopListening() {
        scope?.cancel()
        scope = null
    }

    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        val intent = shortcut.intent(this)
        val open = {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startActivityAndCollapse(PendingIntent.getActivity(this, shortcut.ordinal, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            } else {
                @Suppress("DEPRECATION")
                startActivityAndCollapse(intent)
            }
        }
        // On a locked phone the app opens only after the person unlocks it.
        if (isLocked) unlockAndRun { open() } else open()
    }
}

class NewChatTile : ShortcutTile(Shortcut.NEW_CHAT)
class VoiceTile : ShortcutTile(Shortcut.VOICE)
class CreateTile : ShortcutTile(Shortcut.CREATE)

/** The home-screen widget: the current machine's name over New chat, Voice and Create. */
class ShortcutsWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val name = currentMachineName(context)
        provideContent { GlanceTheme { Content(context, name) } }
    }

    @Composable
    private fun Content(context: Context, machine: String?) {
        Column(
            GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(16.dp).padding(8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(
                machine ?: context.getString(R.string.shortcut_no_machine),
                style = TextStyle(color = GlanceTheme.colors.onSurface),
                maxLines = 1,
            )
            Spacer(GlanceModifier.height(6.dp))
            Row(GlanceModifier, verticalAlignment = Alignment.CenterVertically) {
                Shortcut.entries.forEach { s ->
                    Column(
                        GlanceModifier.defaultWeight().clickable(actionStartActivity(s.intent(context))).padding(4.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Image(
                            ImageProvider(s.icon), context.getString(s.label),
                            modifier = GlanceModifier.size(28.dp),
                            colorFilter = ColorFilter.tint(GlanceTheme.colors.primary),
                        )
                        Text(context.getString(s.label), style = TextStyle(color = GlanceTheme.colors.onSurface), maxLines = 1)
                    }
                }
            }
        }
    }

    companion object {
        /** Redraws placed widgets after the current machine changed. */
        suspend fun refresh(context: Context) = runCatching { ShortcutsWidget().updateAll(context) }
    }
}

class ShortcutsWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ShortcutsWidget()
}
