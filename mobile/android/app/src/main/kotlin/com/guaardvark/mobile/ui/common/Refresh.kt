package com.guaardvark.mobile.ui.common

import androidx.compose.foundation.layout.BoxScope
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * A screen's pull-to-refresh: runs the screen's own reload and says while it runs, for the
 * indicator. A pull while one is still under way waits for it instead of asking the machine
 * again. The reload decides what a pull means for its screen (the folder or filter shown, the
 * pages already loaded) and whether it replaces a timed read in flight.
 */
class PullRefresh(private val scope: CoroutineScope) {
    private val _refreshing = MutableStateFlow(false)
    val refreshing: StateFlow<Boolean> = _refreshing.asStateFlow()
    private var job: Job? = null

    fun pull(reload: suspend () -> Unit): Job {
        job?.takeIf { it.isActive }?.let { return it }
        return scope.launch {
            _refreshing.value = true
            try { reload() } finally { _refreshing.value = false }
        }.also { job = it }
    }
}

/**
 * Material 3's pull-to-refresh around a screen's scrolling content. The content must scroll
 * (a lazy list, or a column with verticalScroll) and fill the box, so a pull works on an empty
 * list and on an error too.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RefreshBox(refreshing: Boolean, onRefresh: () -> Unit, modifier: Modifier = Modifier, content: @Composable BoxScope.() -> Unit) {
    PullToRefreshBox(refreshing, onRefresh, modifier.testTag("pullRefresh"), content = content)
}
