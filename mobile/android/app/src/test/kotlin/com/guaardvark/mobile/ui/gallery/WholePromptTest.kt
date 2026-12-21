package com.guaardvark.mobile.ui.gallery

import com.guaardvark.mobile.net.downloadPath
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Test

class WholePromptTest {
    @Test fun withNoMachineTheListedPromptLosesItsCutMark() = runBlocking {
        assertEquals("a duck in snow", wholePrompt(null, downloadPath(7), "a duck in snow\u2026"))
        assertEquals("a duck in snow", wholePrompt(null, null, "a duck in snow"))
    }

    @Test fun aLibraryFileIsRecognizedInEitherPathForm() {
        assertEquals(7, documentIdOf(downloadPath(7)))
        assertEquals(7, documentIdOf("/api/files/document/7/download?v=2"))
        assertEquals(null, documentIdOf("/api/varkvid/files/run/clip.mp4"))
        assertEquals(null, documentIdOf(null))
    }
}
