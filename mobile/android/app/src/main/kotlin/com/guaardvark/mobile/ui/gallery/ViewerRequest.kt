package com.guaardvark.mobile.ui.gallery

import com.guaardvark.mobile.net.FileDto
import javax.inject.Inject
import javax.inject.Singleton

/**
 * A media item another screen asked Media to open (a post on Home). Media takes it
 * once when it starts; nothing is kept after that.
 */
@Singleton
class ViewerRequest @Inject constructor() {
    private var file: FileDto? = null

    fun ask(f: FileDto) { file = f }

    fun take(): FileDto? = file.also { file = null }
}
