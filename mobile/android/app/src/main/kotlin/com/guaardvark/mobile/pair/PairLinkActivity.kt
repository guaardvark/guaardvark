package com.guaardvark.mobile.pair

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.ui.Routes

/**
 * Receives a pairing link (guaardvark://pair?…) from outside the app and passes it on. Any app
 * or web page can send one, so this does nothing with it but leave the text in [PairInbox] and
 * open the app at the confirmation screen, behind the app lock like everything else.
 */
class PairLinkActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val link = intent?.takeIf { it.action == Intent.ACTION_VIEW }?.dataString
        if (link != null && link.startsWith(PairingInvite.PREFIX, ignoreCase = true)) {
            PairInbox.offer(link)
            startActivity(
                Intent(this, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    .putExtra(Notifier.EXTRA_ROUTE, Routes.PAIR_CONFIRM)
            )
        }
        finish()
    }
}
