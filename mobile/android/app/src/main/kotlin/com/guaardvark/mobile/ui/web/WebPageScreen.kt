package com.guaardvark.mobile.ui.web

import com.guaardvark.mobile.data.isDemo
import com.guaardvark.mobile.i18n.tr
import android.annotation.SuppressLint
import android.app.DownloadManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Environment
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.foundation.layout.heightIn
import com.guaardvark.mobile.ui.common.RefreshBox
import androidx.compose.ui.platform.testTag
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.net.toUri
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.BuildConfig
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.RefusalCode
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.io.ByteArrayInputStream
import javax.inject.Inject

@HiltViewModel
class WebPageViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {

    sealed interface State {
        data object Preparing : State
        data object NoMachine : State
        /** The demo has no web UI; the page says so instead of loading an address. */
        data object Demo : State
        /**
         * A machine paired by QR code: the phone reaches it only through Remote Access, which
         * forwards to the backend and not to the web UI, so there is no page to load.
         */
        data class Paired(val machineName: String) : State
        data class Ready(val machine: SavedMachine, val url: String, val policy: WebOriginPolicy) : State
        /** Sign-in was refused (a wrong or outdated key); the page can still open without it. */
        data class SignInRefused(val machine: SavedMachine, val error: GxError.Refused, val url: String) : State
        data class Failed(val machine: SavedMachine, val error: GxError) : State
    }

    private val _state = MutableStateFlow<State>(State.Preparing)
    val state: StateFlow<State> = _state.asStateFlow()

    /**
     * With a key saved, signs in at the web UI's own origin natively and hands the
     * Set-Cookie to the WebView's CookieManager. The key never reaches the page.
     */
    fun prepare(path: String) = viewModelScope.launch {
        _state.value = State.Preparing
        val machine = combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }.first()
        if (machine == null) {
            _state.value = State.NoMachine
            return@launch
        }
        if (machine.isDemo) {
            _state.value = State.Demo
            return@launch
        }
        if (machine.paired) {
            _state.value = State.Paired(machine.name)
            return@launch
        }
        val client = connections.client(machine)
        val url = client.address.uiUrl(path).toString()
        val policy = WebOriginPolicy(machine.addresses)
        if (client.hasKey) {
            try {
                val cookies = client.signIn(client.address.uiBase)
                val cm = CookieManager.getInstance()
                val origin = client.address.uiBase.toString()
                cookies.forEach { cm.setCookie(origin, it) }
                cm.flush()
            } catch (e: GxError.Refused) {
                if (e.code != RefusalCode.NO_KEY) {
                    _state.value = State.SignInRefused(machine, e, url)
                    return@launch
                }
            } catch (e: GxError) {
                _state.value = State.Failed(machine, e)
                return@launch
            }
        }
        _state.value = State.Ready(machine, url, policy)
    }

    fun continueWithoutSignIn() {
        val s = _state.value as? State.SignInRefused ?: return
        _state.value = State.Ready(s.machine, s.url, WebOriginPolicy(s.machine.addresses))
    }
}

/** A page of the machine's own web UI. */
@Composable
fun WebPageScreen(path: String, onAddKey: (String) -> Unit, onNoMachine: () -> Unit, vm: WebPageViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(path) { vm.prepare(path) }
    when (val s = state) {
        WebPageViewModel.State.Preparing -> Box(Modifier.fillMaxSize()) { CircularProgressIndicator(Modifier.align(Alignment.Center)) }
        WebPageViewModel.State.NoMachine -> LaunchedEffect(Unit) { onNoMachine() }
        WebPageViewModel.State.Demo -> Column(Modifier.fillMaxSize().padding(32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.demo_web_title), style = MaterialTheme.typography.titleLarge)
            Text(stringResource(R.string.demo_web_body), style = MaterialTheme.typography.bodyMedium)
        }
        is WebPageViewModel.State.Paired -> Column(Modifier.fillMaxSize().padding(32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.web_paired_title), style = MaterialTheme.typography.titleLarge)
            Text(stringResource(R.string.web_paired_body, s.machineName), style = MaterialTheme.typography.bodyMedium)
        }
        is WebPageViewModel.State.SignInRefused -> Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            RefusalNotice(s.error, onAddKey = { onAddKey(s.machine.id) })
            OutlinedButton(onClick = vm::continueWithoutSignIn) { Text(stringResource(R.string.web_continue_without_key)) }
        }
        // The machine did not answer: pulling down retries, as the button does. The page itself has
        // no pull (see MachineWebView).
        is WebPageViewModel.State.Failed -> RefreshBox(false, { vm.prepare(path) }, Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp).testTag("webFailed"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(errorText(s.error), color = MaterialTheme.colorScheme.error)
                Button(onClick = { vm.prepare(path) }) { Text(tr("common.retry")) }
            }
        }
        is WebPageViewModel.State.Ready -> MachineWebView(s.url, s.policy)
    }
}

/**
 * A fresh WebView each time the renderer is killed (out of memory, crash), instead of the app crashing.
 *
 * No pull to refresh on the page: the web UI scrolls inside its own container (PageLayout's
 * overflow box), so the WebView reports itself at the top however far a page is scrolled, and a
 * pull would reload the page whenever the person scrolls back up. Only the load error below
 * takes a pull.
 */
@Composable
private fun MachineWebView(url: String, policy: WebOriginPolicy) {
    var generation by remember { mutableIntStateOf(0) }
    key(generation) { WebViewInstance(url, policy, onRendererGone = { generation++ }) }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun WebViewInstance(url: String, policy: WebOriginPolicy, onRendererGone: () -> Unit) {
    val context = LocalContext.current
    var progress by remember { mutableIntStateOf(0) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var canGoBack by remember { mutableStateOf(false) }
    var pendingFiles by remember { mutableStateOf<ValueCallback<Array<Uri>>?>(null) }
    val fileLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        pendingFiles?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data))
        pendingFiles = null
    }
    val blockedText = stringResource(R.string.web_blocked_address)
    // Below Android 10 the Downloads folder needs the storage permission first.
    val saveDownload by rememberUpdatedState(rememberSaveWithPermission { d: WebDownload -> download(context, d) })
    val webView = remember {
        WebView(context).apply {
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            setBackgroundColor(0xFF121212.toInt())
            // The web UI leaves out its own navigation for this name (frontend/src/utils/mobileApp.js).
            settings.userAgentString = "${settings.userAgentString} GuaardvarkMobile/${BuildConfig.VERSION_NAME}"
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            settings.setSupportMultipleWindows(false)
            settings.javaScriptCanOpenWindowsAutomatically = false
            WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
            CookieManager.getInstance().setAcceptCookie(true)
        }
    }
    DisposableEffect(webView) {
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val target = request.url.toString()
                return when (policy.decide(target)) {
                    WebOriginPolicy.Decision.MACHINE -> false
                    WebOriginPolicy.Decision.EXTERNAL -> {
                        if (request.hasGesture()) openExternal(context, request.url)
                        true
                    }
                    WebOriginPolicy.Decision.BLOCK -> true
                }
            }

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val u = request.url
                val scheme = u.scheme ?: return null
                if (scheme != "http" && scheme != "https") return null
                val decision = policy.decide(u.toString())
                val host = u.host ?: return refuse()
                return if (decision == WebOriginPolicy.Decision.MACHINE && policy.hostAllowed(host)) null else refuse()
            }

            private fun refuse() = WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(),
                ByteArrayInputStream(blockedText.toByteArray()))

            override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
                loadError = null
            }

            override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
                canGoBack = view.canGoBack()
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                onRendererGone()
                return true
            }

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) loadError = error.description?.toString() ?: ""
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView, newProgress: Int) {
                progress = newProgress
            }

            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                pendingFiles?.onReceiveValue(null)
                pendingFiles = callback
                return try {
                    fileLauncher.launch(params.createIntent())
                    true
                } catch (e: ActivityNotFoundException) {
                    pendingFiles = null
                    false
                }
            }
        }
        webView.setDownloadListener { dlUrl, userAgent, contentDisposition, mimeType, _ ->
            when {
                dlUrl.startsWith("blob:") || dlUrl.startsWith("data:") -> Toast.makeText(context, R.string.web_download_in_page, Toast.LENGTH_LONG).show()
                policy.decide(dlUrl) == WebOriginPolicy.Decision.MACHINE -> saveDownload(WebDownload(dlUrl, userAgent, contentDisposition, mimeType))
            }
        }
        onDispose {
            pendingFiles?.onReceiveValue(null)
            webView.stopLoading()
            webView.destroy()
        }
    }
    LaunchedEffect(url) { webView.loadUrl(url) }
    BackHandler(enabled = canGoBack) { webView.goBack() }

    Box(Modifier.fillMaxSize()) {
        AndroidView({ webView }, Modifier.fillMaxSize())
        if (progress in 1..99) LinearProgressIndicator({ progress / 100f }, Modifier.fillMaxWidth())
        loadError?.let { msg ->
            // The page did not load, so nothing under this needs a touch: pulling down retries, as the button does.
            RefreshBox(false, { loadError = null; webView.reload() }, Modifier.fillMaxSize()) {
                androidx.compose.foundation.layout.BoxWithConstraints(Modifier.fillMaxSize()) {
                    // At least the screen's height, so the message stays centered and the whole area takes the pull.
                    Column(
                        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).heightIn(min = maxHeight).padding(24.dp).testTag("webLoadFailed"),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
                    ) {
                        Text(stringResource(R.string.web_load_failed, msg), color = MaterialTheme.colorScheme.error)
                        Text(stringResource(R.string.web_load_failed_hint), style = MaterialTheme.typography.bodySmall)
                        Button(onClick = { loadError = null; webView.reload() }) { Text(tr("common.retry")) }
                    }
                }
            }
        }
    }
}

private fun openExternal(context: Context, uri: Uri) {
    try {
        context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: ActivityNotFoundException) {
        // No browser installed: nothing to open it with.
    }
}

/** A file the page asked to download, as the WebView describes it. */
internal class WebDownload(val url: String, val userAgent: String?, val disposition: String?, val mime: String?)

/** Files from the machine go through DownloadManager with the WebView's cookie for that origin. */
internal fun download(context: Context, d: WebDownload) {
    val name = URLUtil.guessFileName(d.url, d.disposition, d.mime)
    // Without the folder, its permission or the system's download app, this throws.
    val started = runCatching {
        val request = DownloadManager.Request(d.url.toUri())
            .setMimeType(d.mime)
            .addRequestHeader("User-Agent", d.userAgent ?: "")
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
            .setTitle(name)
        CookieManager.getInstance().getCookie(d.url)?.let { request.addRequestHeader("Cookie", it) }
        (context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager).enqueue(request)
    }.isSuccess
    if (started) Toast.makeText(context, context.getString(R.string.web_download_started, name), Toast.LENGTH_SHORT).show()
    else Toast.makeText(context, context.getString(R.string.web_download_failed, name), Toast.LENGTH_LONG).show()
}
