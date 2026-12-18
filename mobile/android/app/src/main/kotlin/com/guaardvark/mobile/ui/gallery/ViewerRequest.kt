package com.guaardvark.mobile.ui.gallery

import com.guaardvark.mobile.net.FileDto
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import javax.inject.Inject
import javax.inject.Singleton

/**
 * A media item another screen asked Media to open (a post on Home, a finished render on a
 * create screen). Media watches [pending], so a request reaches it whether or not the page
 * is already open, and takes it once; nothing is kept after that.
 */
@Singleton
class ViewerRequest @Inject constructor() {
    private val file = MutableStateFlow<FileDto?>(null)
    val pending: StateFlow<FileDto?> = file.asStateFlow()

    fun ask(f: FileDto) { file.value = f }

    fun take(): FileDto? = file.value.also { file.value = null }
}

@dagger.hilt.EntryPoint
@dagger.hilt.InstallIn(dagger.hilt.components.SingletonComponent::class)
interface ViewerRequestEntryPoint {
    fun viewerRequest(): ViewerRequest
}

fun viewerRequest(context: android.content.Context): ViewerRequest =
    dagger.hilt.android.EntryPointAccessors.fromApplication(context.applicationContext, ViewerRequestEntryPoint::class.java).viewerRequest()
