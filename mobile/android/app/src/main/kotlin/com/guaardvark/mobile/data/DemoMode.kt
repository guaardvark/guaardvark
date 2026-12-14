package com.guaardvark.mobile.data

import android.content.Context
import com.guaardvark.mobile.R
import com.guaardvark.mobile.demo.Demo
import com.guaardvark.mobile.notify.WatchStore
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import javax.inject.Inject
import javax.inject.Singleton

/** True for the demo's entry among saved machines. */
val SavedMachine.isDemo: Boolean get() = id == Demo.MACHINE_ID

/**
 * The demo: a saved machine with a fixed id whose client answers from bundled
 * sample data ([Connections.demo]) instead of a network. It sits beside real
 * machines, so the person can look around before or after adding their own.
 * Leaving removes it like any forgotten machine, and what was done in it.
 */
@Singleton
class DemoMode @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val machineData: MachineData,
    private val connections: Connections,
) {
    val on: Flow<Boolean> = store.machines.map { l -> l.any { it.isDemo } }.distinctUntilChanged()

    suspend fun enter() {
        val machine = SavedMachine(Demo.MACHINE_ID, context.getString(R.string.demo_machine_name), listOf(Demo.address))
        store.upsert(machine)
        store.select(machine.id)
        connections.probe(machine)
    }

    /** Selection falls back to a real machine when one is saved ([MachineStore.remove]). */
    suspend fun leave() {
        store.remove(Demo.MACHINE_ID)
        machineData.forget(Demo.MACHINE_ID)
        WatchStore(context).forget(Demo.MACHINE_ID)
    }
}
