package com.guaardvark.mobile.ui.preview

import android.content.Context
import android.content.res.Configuration
import android.graphics.BitmapFactory
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.tooling.preview.Preview
import coil3.ColorImage
import coil3.ImageLoader
import coil3.asImage
import coil3.compose.AsyncImagePreviewHandler
import coil3.compose.LocalAsyncImagePreviewHandler
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.ThemeMode
import com.guaardvark.mobile.demo.Demo
import com.guaardvark.mobile.demo.DemoAssets
import com.guaardvark.mobile.demo.DemoMachine
import com.guaardvark.mobile.i18n.I18n
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.ui.chat.LocalMachineImageLoader
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.LocalRemake
import com.guaardvark.mobile.ui.gallery.MachineMedia
import com.guaardvark.mobile.ui.gallery.Remake
import com.guaardvark.mobile.ui.screenTitle
import com.guaardvark.mobile.ui.shell.BottomTab
import com.guaardvark.mobile.ui.shell.ShellBottomBar
import com.guaardvark.mobile.ui.shell.ShellTopBar
import com.guaardvark.mobile.ui.shell.ShellTopTabs
import com.guaardvark.mobile.ui.shell.Workspaces
import com.guaardvark.mobile.ui.machines.StatusDot
import com.guaardvark.mobile.ui.theme.GxTheme
import java.lang.reflect.Proxy
import okhttp3.Interceptor
import okhttp3.Request

/**
 * A phone screen in the ways that break layouts: the default dark theme, light, large text, and
 * German, whose words run longest. Each one is its own image from `android preview render`.
 */
@Preview(name = "Dark", device = PHONE, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Light", device = PHONE, uiMode = Configuration.UI_MODE_NIGHT_NO)
@Preview(name = "LargeText", device = PHONE, uiMode = Configuration.UI_MODE_NIGHT_YES, fontScale = 1.5f)
@Preview(name = "German", device = PHONE, uiMode = Configuration.UI_MODE_NIGHT_YES, locale = "de")
annotation class PhonePreviews

private const val PHONE = "spec:width=411dp,height=891dp,dpi=420"

/**
 * The machine every preview shows: the app's own demo, answering in-process from assets/demo.
 * It is asked directly, not through a GxClient: the preview renderer has no android.net.ssl classes
 * of API 37, which OkHttp's client looks up when it is built. With no client on screen, media shows
 * Adjust and Retry but not Save and Share.
 */
class PreviewMachine(context: Context) {
    val machine = SavedMachine(id = "preview", name = "Studio", addresses = listOf(Demo.address))
    private val demo = DemoMachine(DemoAssets { path -> runCatching { context.assets.open("demo/$path") }.getOrNull() })

    fun url(path: String) = "${Demo.address.apiBase}${path.trimStart('/')}"

    private fun bytes(url: String): ByteArray {
        val request = Request.Builder().url(url).build()
        // The demo answers from the request alone and never calls the rest of the chain.
        val chain = Proxy.newProxyInstance(Interceptor.Chain::class.java.classLoader, arrayOf(Interceptor.Chain::class.java)) { _, m, _ ->
            if (m.name == "request") request else error("the demo asked its chain for ${m.name}")
        } as Interceptor.Chain
        return demo.interceptor.intercept(chain).use { r ->
            check(r.isSuccessful) { "the demo answered ${r.code} for $url" }
            r.body.bytes()
        }
    }

    /** What the demo answers for [path], as the screens' own type. */
    internal inline fun <reified T> get(path: String): T = GxJson.decodeFromString(text(path))

    @PublishedApi internal fun text(path: String) = bytes(url(path)).decodeToString()

    fun picture(url: String) = runCatching { bytes(url) }.getOrNull()?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }?.asImage()
}

/** Theme, strings, and the demo's pictures around [content]; [content] gets the machine to read its state from. */
@Composable
fun PreviewApp(content: @Composable (PreviewMachine) -> Unit) {
    val context = LocalContext.current
    val preview = remember { PreviewMachine(context) }
    val loader = remember { ImageLoader(context) }
    val media = remember { MachineMedia(loader, preview::url, client = null, preview.machine.id) }
    val pictures = remember { AsyncImagePreviewHandler { request -> preview.picture(request.data.toString()) ?: ColorImage(0xFF555555.toInt()) } }
    CompositionLocalProvider(
        // The renderer opens assets but lists none, so the languages of PhonePreviews are named here.
        LocalI18n provides remember { I18n({ path -> context.assets.open(path) }, listOf("en", "de")) },
        LocalMachineMedia provides media,
        LocalMachineImageLoader provides loader,
        LocalAsyncImagePreviewHandler provides pictures,
        LocalRemake provides Remake { _, _, _, _ -> },
    ) {
        GxTheme(AppSettings(theme = ThemeMode.SYSTEM)) {
            Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) { content(preview) }
        }
    }
}

/** [content] between the bars it has in the app (AppRoot): title, the workspace's tabs, the bottom bar. */
@Composable
fun PreviewShell(workspace: String, tab: String, bottom: BottomTab?, content: @Composable (PreviewMachine) -> Unit) = PreviewApp { machine ->
    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
        ShellTopBar(screenTitle(tab, Workspaces.byId(workspace)), onBack = null, onMenu = {}, trailing = { StatusDot(true) })
        ShellTopTabs(Workspaces.byId(workspace).tabs, tab) {}
        Box(Modifier.weight(1f).fillMaxWidth()) { content(machine) }
        ShellBottomBar(bottom, {}, {}, activityCount = 1)
    }
}
