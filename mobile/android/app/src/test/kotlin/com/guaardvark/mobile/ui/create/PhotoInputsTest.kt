package com.guaardvark.mobile.ui.create

import android.Manifest
import android.app.Application
import android.content.pm.PackageManager
import android.provider.MediaStore
import androidx.activity.ComponentActivity
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.WithWebStrings
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** The camera button of the create screens, with and without the camera permission. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PhotoInputsTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private fun tapCamera() {
        rule.setContent {
            WithWebStrings {
                val (camera, _) = rememberPhotoInputs {}
                Button(onClick = camera) { Text("tap") }
            }
        }
        rule.onNodeWithText("tap").performClick()
    }

    private fun answer(result: Int) {
        val asked = shadowOf(rule.activity).lastRequestedPermission
        assertEquals(listOf(Manifest.permission.CAMERA), asked.requestedPermissions.toList())
        if (result == PackageManager.PERMISSION_GRANTED) {
            shadowOf(ApplicationProvider.getApplicationContext<Application>()).grantPermissions(Manifest.permission.CAMERA)
        }
        rule.runOnUiThread { rule.activity.onRequestPermissionsResult(asked.requestCode, asked.requestedPermissions, intArrayOf(result)) }
        rule.waitForIdle()
    }

    /** Whether the camera app was opened; the permission prompt is a started activity of its own. */
    private fun cameraOpened() = generateSequence { shadowOf(rule.activity).nextStartedActivityForResult }
        .any { it.intent.action == MediaStore.ACTION_IMAGE_CAPTURE }

    @Test fun asksOnceThenOpensTheCamera() {
        tapCamera()
        assertFalse(cameraOpened())
        answer(PackageManager.PERMISSION_GRANTED)
        assertTrue(cameraOpened())
        rule.onNodeWithText("tap").performClick()
        assertTrue(cameraOpened())
    }

    @Test fun saysWhatToDoWhenRefused() {
        tapCamera()
        answer(PackageManager.PERMISSION_DENIED)
        assertFalse(cameraOpened())
        rule.onNodeWithText("Camera access is off", substring = true).assertExists()
        rule.onNodeWithText("Open system settings").assertExists()
    }
}
