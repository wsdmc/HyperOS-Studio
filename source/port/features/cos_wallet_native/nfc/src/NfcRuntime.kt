package local.mio.coloroswalletcompat

import android.app.Activity
import android.app.Application
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.nfc.NfcAdapter
import android.os.Binder
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Parcel
import android.os.SystemClock
import android.provider.Settings
import android.widget.Toast
import java.io.File
import java.security.MessageDigest
import java.util.HashMap
import java.util.Locale
import java.util.zip.ZipFile

class NfcRuntime {
    companion object {
        const val TAG = "ColorOSWalletCompat"
        const val NFC_PACKAGE = "com.android.nfc"
        const val FIN_SHELL_PACKAGE = "com.finshell.wallet"
        const val OPLUS_EID_PACKAGE = "com.oplus.eid"
        const val OPLUS_EID_HAL_SERVICE =
            "vendor.oplus.hardware.eid.IEidDevice/default"
        const val FIN_SHELL_CARD_SERVICE =
            "com.nearme.wallet.nfc.CardService"
        const val FIN_SHELL_PAYMENT_COMPONENT =
            "$FIN_SHELL_PACKAGE/$FIN_SHELL_CARD_SERVICE"
        const val EMBEDDED_SE_ROUTE = "Embedded SE"
        const val OFF_HOST_ESE_NAME = "eSE1"
        const val NFC_PAYMENT_DEFAULT_COMPONENT =
            "nfc_payment_default_component"
        const val NFC_PAYMENT_FOREGROUND = "nfc_payment_foreground"
        const val NFC_MULTISE_ACTIVE = "nfc_multise_active"
        const val NFC_MULTISE_LIST = "nfc_multise_list"
        const val FIN_SHELL_EVENT_PERMISSION =
            "oplus.permission.OPLUS_COMPONENT_SAFE"

        const val ACTION_UPDATE_CITY_CONFIG =
            "com.nfc.action.UPDATE_CITY_CONFIG"
        const val ACTION_ENTER_SWIPE_PAGE =
            "com.nfc.action.ENTER_SWIPE_PAGE"
        const val ACTION_UPDATE_SMART_CARD_MANAGER =
            "com.nfc.action.UPDATE_SMART_CARD_MANAGER"
        const val ACTION_RECONCILE_NFC =
            "local.mio.coloroswalletcompat.action.RECONCILE_NFC"

        const val ACCESS_CARD_TYPE = "accesscard"
        const val EID_CARD_TYPE = "eidcard"
        const val ACCESS_CARD_AID_PREFIX =
            "A0000003964D344D1061707056434D"
        const val NFC_BRIDGE_PREFS = "coloros_wallet_compat_nfc"
        const val NFC_BRIDGE_TIMEOUT_MS = 10 * 60 * 1000L
        const val NXP_TRANSIT_SERVICE =
            "vendor.nxp.nxpnfc_aidl.INxpNfc/default"
        const val NXP_TRANSIT_DESCRIPTOR =
            "vendor.nxp.nxpnfc_aidl.INxpNfc"
        const val NXP_SET_TRANSIT_CONFIG_TRANSACTION = 3
        const val STALE_XIAOMI_ESE_ROUTE = 0x01

        /**
         * The OnePlus 13 SN220T reports its active eSE as NFCEE 0xC0
         * (NFA handle 0x04C0). The transplanted Xiaomi NFC package reads
         * OFFHOST_ROUTE_ESE={01} from its own configuration and consequently
         * addresses the non-existent handle 0x0401. Xiaomi's JNI silently
         * falls that route back to DH. Keep this correction process-local;
         * never rewrite the donor ROM's persistent NFC configuration.
         */
        const val ONEPLUS13_ESE_NFCEE_ID = 0xC0

        @Volatile
        var nfcBridgeInstalled = false

        @Volatile
        var routingManagerRef: Any? = null

        @Volatile
        var aidRoutingManagerRef: Any? = null

        @Volatile
        var cardEmulationManagerRef: Any? = null

        @Volatile
        var routingContextRef: Context? = null

        @Volatile
        var routingCompatEnabled: Boolean? = null

        @Volatile
        var routingOriginalIsoDep: Int? = null

        @Volatile
        var routingOriginalOffHost: Int? = null

        @Volatile
        var routingOriginalFelica: Int? = null

        @Volatile
        var routingEse: Int? = null

        val OFF_HOST_WALLET_PACKAGES = setOf(FIN_SHELL_PACKAGE, "com.heytap.tas")
        private val runtime = NfcRuntime()
        private var policyRef: FixedWalletPolicy? = null
        @JvmStatic fun route(value: Int): Int = if (value == STALE_XIAOMI_ESE_ROUTE) ONEPLUS13_ESE_NFCEE_ID else value
        @JvmStatic fun isoRoute(value: Int): Int { if (routingOriginalIsoDep == null) routingOriginalIsoDep=value; return route(value) }
        @JvmStatic fun offHostRoute(value: Int): Int { if (routingOriginalOffHost == null) routingOriginalOffHost=value; return route(value) }
        @JvmStatic fun felicaRoute(value: Int): Int { if (routingOriginalFelica == null) routingOriginalFelica=value; return route(value) }
        @JvmStatic fun routes(value: ByteArray?): ByteArray {
            if (value == null || value.isEmpty()) return byteArrayOf(ONEPLUS13_ESE_NFCEE_ID.toByte())
            for (i in value.indices) if ((value[i].toInt() and 255) == 1) value[i]=ONEPLUS13_ESE_NFCEE_ID.toByte()
            return value
        }
        @JvmStatic fun routingReady(value: Any) {
            routingManagerRef=value; routingEse=ONEPLUS13_ESE_NFCEE_ID; routingCompatEnabled=true
            if(routingOriginalIsoDep==null) routingOriginalIsoDep=Reflect.getIntField(value,"mDefaultIsoDepRoute")
            if(routingOriginalOffHost==null) routingOriginalOffHost=Reflect.getIntField(value,"mDefaultOffHostRoute")
            if(routingOriginalFelica==null) routingOriginalFelica=Reflect.getIntField(value,"mDefaultFelicaRoute")
            runtime.patchOfficialEseIdentity(value); runtime.patchOfficialRoutingObjects(true)
        }
        @JvmStatic fun cardReady(value: Any) { cardEmulationManagerRef=value; runtime.patchCachedEseRouteArray(value); runtime.patchOfficialRoutingObjects(true) }
        @JvmStatic fun aidReady(value: Any) { aidRoutingManagerRef=value; runtime.patchCachedEseRouteArray(value); runtime.patchOfficialRoutingObjects(true) }
        @JvmStatic fun routingChanged() { runtime.patchOfficialRoutingObjects(true) }
        @JvmStatic fun serviceReady(value: Any) {
            try { runtime.installNfcBridgeIfReady(value,value.javaClass.classLoader!!) }
            catch (failure: Throwable) { NativeLog.log("NFC native bridge unavailable: $failure") }
        }
        @JvmStatic fun applicationReady(value: Context) {
            routingContextRef=value
            val type=Reflect.findClass("com.android.nfc.NfcService",value.classLoader)
            val service=Reflect.getStaticObjectField(type,"sService") ?: return
            serviceReady(service)
        }
        @JvmStatic fun policyEvent() { policyRef?.schedule("native_service_callback") }
        @JvmStatic fun tagPreferenceEvent(user:Int, pkg:String?, result:Int):Int {
            if(result==0 && user==0 && pkg in FixedWalletPolicy.TAG_PREFERENCES) policyRef?.schedule("tag_preference_changed")
            return result
        }
        @JvmStatic fun parsedApdu(value: Any) { runtime.applyFinShellOffHostSecureElement(value) }
        @JvmStatic fun offHost(value: Any): String? {
            val current=Reflect.callMethod(value,"getOffHostSecureElement") as? String
            if(!current.isNullOrBlank() || !runtime.isFinShellOffHostService(value)) return current
            val context=runtime.currentApplicationContext() ?: return current
            return if(runtime.isEmbeddedSecureElementConfigured(context)) OFF_HOST_ESE_NAME else current
        }
        @JvmStatic fun chooser(value: Any, intent:Intent, result:Boolean):Boolean {
            if(result) return true
            val component=intent.component ?: return false
            if(component.packageName!=NFC_PACKAGE || !component.className.endsWith(".TechListChooserActivity")) return false
            return try {
                val root=Reflect.getObjectField(value,"rootIntent") as Intent
                val context=Reflect.getObjectField(value,"context") as Context
                root.putExtra("launchIntent",intent)
                val current=Reflect.getStaticObjectField(Reflect.findClass("android.os.UserHandle",null),"CURRENT")
                Reflect.callMethod(context,"startActivityAsUser",root,current)
                true
            } catch(failure:Throwable) { NativeLog.log("NFC chooser fallback failed: $failure"); false }
        }
    }
    private fun callExactMethod(
        receiver: Any,
        methodName: String,
        parameterTypes: Array<Class<*>>,
        arguments: Array<Any?>,
    ): Any? {
        var current: Class<*>? = receiver.javaClass
        while (current != null) {
            val method = current.declaredMethods.firstOrNull { candidate ->
                candidate.name == methodName &&
                    candidate.parameterTypes.contentEquals(parameterTypes)
            }
            if (method != null) {
                method.isAccessible = true
                return method.invoke(receiver, *arguments)
            }
            current = current.superclass
        }
        throw NoSuchMethodException(
            "${receiver.javaClass.name}#$methodName" +
                parameterTypes.joinToString(prefix = "(", postfix = ")") {
                    it.name
                },
        )
    }

    /** Android 16 has a direct setter; Android 17 queues message 22. */
    private fun queueIsoDepRoute(nfcService: Any, route: Int) {
        val direct = runCatching {
            callExactMethod(
                nfcService,
                "setIsoDepProtocolRoute",
                arrayOf(Int::class.javaPrimitiveType!!),
                arrayOf(route),
            )
        }
        if (direct.isSuccess) return

        callExactMethod(
            nfcService,
            "sendMessage",
            arrayOf(Int::class.javaPrimitiveType!!, Any::class.java),
            arrayOf(22, Integer.valueOf(route)),
        )
    }

    private fun queueTechnologyRoutes(
        nfcService: Any,
        offHostRoute: Int,
        felicaRoute: Int,
    ) {
        callExactMethod(
            nfcService,
            "setTechnologyABFRoute",
            arrayOf(
                Int::class.javaPrimitiveType!!,
                Int::class.javaPrimitiveType!!,
            ),
            arrayOf(offHostRoute, felicaRoute),
        )
    }

    /**
     * Android 16 exposes a convenience rebuild method on RegisteredAidCache.
     * Android 17 folds it into updateRoutingLocked(force, routingChange).
     * Use the platform cache lock for the latter, matching its own caller.
     */
    private fun rebuildAidRouting(cardEmulationManager: Any): Int? {
        val aidCache = Reflect.getObjectField(
            cardEmulationManager,
            "mAidCache",
        )
        val legacy = runCatching {
            (callExactMethod(
                aidCache,
                "onRoutingOverridedOrRecovered",
                emptyArray(),
                emptyArray(),
            ) as? Number)?.toInt()
        }
        if (legacy.isSuccess) return legacy.getOrNull()

        val cacheLock = runCatching {
            Reflect.getObjectField(aidCache, "mLock")
        }.getOrElse { aidCache }
        return synchronized(cacheLock) {
            (callExactMethod(
                aidCache,
                "updateRoutingLocked",
                arrayOf(
                    Boolean::class.javaPrimitiveType!!,
                    Boolean::class.javaPrimitiveType!!,
                ),
                arrayOf(true, true),
            ) as? Number)?.toInt()
        }
    }

    private fun refreshOfficialRoutingMode() {
        routingCompatEnabled = true
    }

    /**
     * Repair every Java representation of the eSE identity. The route arrays
     * are final fields but intentionally mutable and are shared by
     * RoutingOptionManager, CardEmulationManager and AidRoutingManager.
     * Updating the elements is safe and also covers already-constructed
     * consumers; the explicit consumer patches below defend against vendor
     * branches that clone the array.
     */
    private fun patchOfficialEseIdentity(routingManager: Any) {
        patchCachedEseRouteArray(routingManager)

        runCatching {
            @Suppress("UNCHECKED_CAST")
            val routeForSecureElement =
                Reflect.getObjectField(
                    routingManager,
                    "mRouteForSecureElement",
                ) as? MutableMap<Any?, Any?>
                    ?: return@runCatching
            @Suppress("UNCHECKED_CAST")
            val secureElementForRoute =
                Reflect.getObjectField(
                    routingManager,
                    "mSecureElementForRoute",
                ) as? MutableMap<Any?, Any?>
                    ?: return@runCatching

            val previousRoute =
                (routeForSecureElement["eSE1"] as? Number)?.toInt()
            routeForSecureElement["eSE1"] = ONEPLUS13_ESE_NFCEE_ID
            if (
                previousRoute != null &&
                previousRoute != ONEPLUS13_ESE_NFCEE_ID &&
                secureElementForRoute[previousRoute] == "eSE1"
            ) {
                secureElementForRoute.remove(previousRoute)
            }
            secureElementForRoute[ONEPLUS13_ESE_NFCEE_ID] = "eSE1"
        }.onFailure {
            NativeLog.log("$TAG: failed to repair eSE route lookup tables")
            NativeLog.log(it)
        }

        listOf(
            "mDefaultRoute",
            "mDefaultIsoDepRoute",
            "mDefaultOffHostRoute",
            "mDefaultFelicaRoute",
            "mDefaultScRoute",
            "mOverrideDefaultRoute",
            "mOverrideDefaultIsoDepRoute",
            "mOverrideDefaultOffHostRoute",
            "mOverrideDefaultFelicaRoute",
            "mOverrideDefaultScRoute",
        ).forEach { fieldName ->
            translateStaleEseField(routingManager, fieldName)
        }
    }

    private fun patchCachedEseRouteArray(owner: Any) {
        val hasRouteArray = generateSequence(owner.javaClass) { type ->
            type.superclass
        }.any { type ->
            type.declaredFields.any { field ->
                field.name == "mOffHostRouteEse"
            }
        }
        if (!hasRouteArray) return

        runCatching {
            val routes =
                Reflect.getObjectField(
                    owner,
                    "mOffHostRouteEse",
                ) as? ByteArray
                    ?: return@runCatching
            routes.indices.forEach { index ->
                if (
                    routes[index].toInt() and 0xFF ==
                    STALE_XIAOMI_ESE_ROUTE
                ) {
                    routes[index] = ONEPLUS13_ESE_NFCEE_ID.toByte()
                }
            }
        }.onFailure {
            NativeLog.log("$TAG: failed to repair cached eSE route array")
            NativeLog.log(it)
        }
    }

    private fun translateStaleEseField(owner: Any, fieldName: String) {
        runCatching {
            if (
                Reflect.getIntField(owner, fieldName) ==
                STALE_XIAOMI_ESE_ROUTE
            ) {
                Reflect.setIntField(
                    owner,
                    fieldName,
                    ONEPLUS13_ESE_NFCEE_ID,
                )
            }
        }
    }

    private fun patchOfficialRoutingObjects(compat: Boolean) {
        val routingManager = routingManagerRef ?: return
        patchOfficialEseIdentity(routingManager)
        cardEmulationManagerRef?.let(::patchCachedEseRouteArray)
        aidRoutingManagerRef?.let(::patchCachedEseRouteArray)

        val isoRoute = if (compat) {
            routingEse
        } else {
            routingOriginalIsoDep
        } ?: return
        val offHostRoute = if (compat) {
            routingEse
        } else {
            routingOriginalOffHost
        } ?: return
        val felicaRoute = routingOriginalFelica ?: return

        Reflect.setIntField(
            routingManager,
            "mDefaultIsoDepRoute",
            isoRoute,
        )
        Reflect.setIntField(
            routingManager,
            "mDefaultOffHostRoute",
            offHostRoute,
        )
        Reflect.setIntField(
            routingManager,
            "mDefaultFelicaRoute",
            felicaRoute,
        )

        aidRoutingManagerRef?.let { aidManager ->
            translateStaleEseField(aidManager, "mDefaultRoute")
            Reflect.setIntField(
                aidManager,
                "mDefaultIsoDepRoute",
                isoRoute,
            )
            Reflect.setIntField(
                aidManager,
                "mDefaultOffHostRoute",
                offHostRoute,
            )
            Reflect.setIntField(
                aidManager,
                "mDefaultFelicaRoute",
                felicaRoute,
            )
        }
    }

    private fun applyFinShellOffHostSecureElement(serviceInfo: Any?) {
        if (!isFinShellOffHostService(serviceInfo)) return
        val context = currentApplicationContext() ?: return
        if (!isColorOsWalletMode(context) ||
            !isEmbeddedSecureElementConfigured(context)
        ) {
            return
        }
        runCatching {
            Reflect.callMethod(
                serviceInfo,
                "setOffHostSecureElement",
                OFF_HOST_ESE_NAME,
            )
        }.onFailure {
            NativeLog.log("$TAG: unable to set parsed FinShell off-host route")
        }
    }

    private fun isFinShellOffHostService(serviceInfo: Any?): Boolean {
        if (serviceInfo == null) return false
        val component = runCatching {
            Reflect.callMethod(serviceInfo, "getComponent") as? ComponentName
        }.getOrNull() ?: return false
        return component.packageName in OFF_HOST_WALLET_PACKAGES &&
            component.className == FIN_SHELL_CARD_SERVICE
    }

    private fun currentApplicationContext(): Context? {
        routingContextRef?.let { return it }
        return runCatching {
            val activityThread = Reflect.findClass(
                "android.app.ActivityThread",
                null,
            )
            Reflect.callStaticMethod(
                activityThread,
                "currentApplication",
            ) as? Context
        }.getOrNull()
    }

    private fun isEmbeddedSecureElementConfigured(context: Context): Boolean {
        val active = runCatching {
            Settings.Global.getString(
                context.contentResolver,
                NFC_MULTISE_ACTIVE,
            ) ?: Settings.System.getString(
                context.contentResolver,
                NFC_MULTISE_ACTIVE,
            )
        }.getOrNull()
        // An empty value is the pre-reconciliation state. The NFC service will
        // fill it with Embedded SE before it commits routing.
        return active.isNullOrBlank() || active == "null" ||
            active == EMBEDDED_SE_ROUTE
    }

    private fun installNfcBridgeIfReady(
        service: Any,
        classLoader: ClassLoader,
    ) {
        synchronized(NfcRuntime::class.java) {
            if (nfcBridgeInstalled) return
            val context = runCatching {
                Reflect.getObjectField(service, "mContext") as? Context
            }.getOrNull() ?: return
            val handler = runCatching {
                Reflect.getObjectField(service, "mHandler") as? Handler
            }.getOrNull() ?: return

            preflight(service, classLoader)
            ColorOsAccessCardBridge(
                context,
                handler,
                service,
                classLoader,
            ).install()
            nfcBridgeInstalled = true
        }
    }

    private inner class ColorOsAccessCardBridge(
        private val context: Context,
        private val handler: Handler,
        private val nfcService: Any,
        private val classLoader: ClassLoader,
    ) {
        private val preferences = context.getSharedPreferences(
            NFC_BRIDGE_PREFS,
            Context.MODE_PRIVATE,
        )

        private var cardType = preferences.getString("card_type", null)
        private var aid = preferences.getString("aid", null)
        private var parameterIndex = preferences.getString(
            "parameter_index",
            null,
        )
        private var usingDh = preferences.getBoolean("using_dh", false)
        private var swipePage = preferences.getBoolean("swipe_page", false)
        private var swipeStartedAt = preferences.getLong("swipe_started_at", 0L)
        private var runtimeApplied = preferences.getBoolean(
            "runtime_applied",
            false,
        )
        private var savedSak = hexToBytes(
            preferences.getString("saved_sak", null),
        )
        private var savedDh85Mode = preferences.getInt(
            "saved_dh85_mode",
            -1,
        ).takeIf { it == 0 || it == 1 }
        private var savedTransitConfig = preferences.getString(
            "saved_transit_config",
            null,
        )
        private var routingLiveCompat: Boolean? = null
        @Volatile
        private var fullRoutingRebuildInFlight = false
        @Volatile
        private var fullRoutingRebuiltCompat: Boolean? = null
        private val fixedWalletPolicy = FixedWalletPolicy(context, handler, nfcService) { reason ->
            reconcileAfterNfcReady(reason)
        }

        private val timeoutRollback = Runnable {
            if (!swipePage) return@Runnable
            NativeLog.log(
                "$TAG: access-card swipe-page context expired; " +
                    "selected-card RF profile remains active",
            )
            swipePage = false
            persistPageState()
        }

        private val walletReceiver = object : BroadcastReceiver() {
            override fun onReceive(receiverContext: Context, intent: Intent) {
                when (intent.action) {
                    ACTION_UPDATE_CITY_CONFIG -> onCardConfig(intent)
                    ACTION_ENTER_SWIPE_PAGE -> onSwipePage(intent)
                    ACTION_UPDATE_SMART_CARD_MANAGER -> onSmartCardEvent(intent)
                    ACTION_RECONCILE_NFC -> reconcileAfterNfcReady(
                        "module_mode_change",
                    )
                }
            }
        }

        private val systemReceiver = object : BroadcastReceiver() {
            override fun onReceive(receiverContext: Context, intent: Intent) {
                when (intent.action) {
                    Intent.ACTION_SCREEN_OFF -> {
                        if (swipePage) {
                            swipePage = false
                            persistPageState()
                            handler.removeCallbacks(timeoutRollback)
                        }
                    }

                    NfcAdapter.ACTION_ADAPTER_STATE_CHANGED -> {
                        when (
                            intent.getIntExtra(
                                NfcAdapter.EXTRA_ADAPTER_STATE,
                                NfcAdapter.STATE_OFF,
                            )
                        ) {
                            NfcAdapter.STATE_OFF -> onNfcOff()
                            NfcAdapter.STATE_ON -> {
                                reconcileAfterNfcReady("adapter_on")
                                // ACTION_ADAPTER_STATE_ON can arrive before
                                // discovery is enabled. HyperOS deliberately
                                // skips MSG_COMMIT_ROUTING in that window.
                                // Retry once after the controller settles;
                                // this is event-driven and creates no poller.
                                handler.postDelayed(
                                    {
                                        reconcileAfterNfcReady(
                                            "adapter_stable",
                                        )
                                    },
                                    1_200L,
                                )
                            }
                        }
                    }
                }
            }
        }

        fun install() {
            runCatching { policyRef = fixedWalletPolicy; fixedWalletPolicy.install() }.onFailure {
                NativeLog.log("$TAG: fixed wallet policy install failed: $it")
            }
            val walletFilter = IntentFilter().apply {
                addAction(ACTION_UPDATE_CITY_CONFIG)
                addAction(ACTION_ENTER_SWIPE_PAGE)
                addAction(ACTION_UPDATE_SMART_CARD_MANAGER)
                addAction(ACTION_RECONCILE_NFC)
            }
            context.registerReceiver(
                walletReceiver,
                walletFilter,
                FIN_SHELL_EVENT_PERMISSION,
                handler,
                Context.RECEIVER_EXPORTED,
            )

            val systemFilter = IntentFilter().apply {
                addAction(Intent.ACTION_SCREEN_OFF)
                addAction(NfcAdapter.ACTION_ADAPTER_STATE_CHANGED)
            }
            context.registerReceiver(
                systemReceiver,
                systemFilter,
                null,
                handler,
                Context.RECEIVER_EXPORTED,
            )

            handler.postDelayed(
                {
                    hydrateSelectedCardFromGlobalSettings()
                    syncSelectedWalletAidGroup("service_start")
                    reconcileAfterNfcReady("service_start")
                },
                1_500L,
            )
            NativeLog.log(
                "$TAG: protected, event-driven ColorOS access-card bridge installed",
            )
        }

        private fun onCardConfig(intent: Intent) {
            val newCardType = intent.getStringExtra("cardType") ?: return
            val newAid = intent.getStringExtra("aid")
            val newParameterIndex = intent.getStringExtra("parameter_index")
            val newUsingDh = intent.getStringExtra("isUsingDH")
                .equals("yes", ignoreCase = true)

            val identityChanged =
                newCardType != cardType ||
                    newAid != aid ||
                    newParameterIndex != parameterIndex ||
                    newUsingDh != usingDh

            if (
                identityChanged &&
                (runtimeApplied || savedSak != null || savedDh85Mode != null)
            ) {
                deactivateRuntime("card_change")
            }

            cardType = newCardType
            aid = newAid
            parameterIndex = newParameterIndex
            usingDh = newUsingDh

            preferences.edit()
                .putString("card_type", cardType)
                .putString("aid", aid)
                .putString("parameter_index", parameterIndex)
                .putBoolean("using_dh", usingDh)
                .apply()
            mirrorColorOsCardSettings(intent)
            val dynamicAidChanged =
                syncSelectedWalletAidGroup("card_config")
            if (
                identityChanged &&
                dynamicAidChanged &&
                cardType.equals(EID_CARD_TYPE, ignoreCase = true)
            ) {
                showEidSwitchToast()
            }

            NativeLog.log(
                "$TAG: cached NFC card config type=$cardType, " +
                    "access=${isAccessCard()}, dh=$usingDh",
            )

            val routingQueued = reconcileOfficialRouting(
                "card_config",
                force = dynamicAidChanged,
            )
            if (routingQueued) {
                handler.post {
                    applySelectedCardRuntime("card_config")
                    applyRoutingAfterOfficialSequence("card_config")
                }
            } else {
                applySelectedCardRuntime("card_config")
            }
        }

        /**
         * FinShell publishes the selected wallet-card identity through its
         * protected UPDATE_CITY_CONFIG broadcast and mirrors the same values
         * into Settings.Global. Some transplanted NFC builds retain the
         * previous dynamic "other" AID group even after the eSE applet has
         * switched, producing a mixed old-route/new-card state. This affects
         * every off-host card type, including access, transit, bank and eID.
         *
         * Update the platform's existing FinShell service cache through its
         * normal RegisteredServicesCache path. The dynamic "other" group is
         * FinShell's current-card slot, so replace stale entries with exactly
         * the currently selected AID. Static service AIDs remain untouched.
         * Registration invokes the stock onServicesUpdated routing callback.
         * It is event-driven: there is no observer loop or timer.
         */
        private fun syncSelectedWalletAidGroup(reason: String): Boolean {
            if (!isCompatEnabled() || !isOffHostWalletCard()) return false

            val selectedAid = normalizeAid(aid) ?: run {
                NativeLog.log(
                    "$TAG: ignored invalid selected wallet-card AID ($reason)",
                )
                return false
            }

            return runCatching {
                val cardEmulationManager = Reflect.getObjectField(
                    nfcService,
                    "mCardEmulationManager",
                )
                val serviceCache = Reflect.getObjectField(
                    cardEmulationManager,
                    "mServiceCache",
                )
                val cardEmulationInterface = runCatching {
                    Reflect.getObjectField(
                        cardEmulationManager,
                        "mCardEmulationInterface",
                    )
                }.getOrNull()
                val component = ComponentName(
                    FIN_SHELL_PACKAGE,
                    FIN_SHELL_CARD_SERVICE,
                )
                val walletUid = context.packageManager.getPackageUid(
                    FIN_SHELL_PACKAGE,
                    0,
                )
                val userId = walletUid / 100_000
                val existingGroup = runCatching {
                    // Android 16 and earlier keep the privileged UID-aware
                    // helper directly on RegisteredServicesCache.
                    Reflect.callMethod(
                        serviceCache,
                        "getAidGroupForService",
                        userId,
                        walletUid,
                        component,
                        "other",
                    )
                }.getOrElse {
                    // Android 17 moved the implementation into the card-
                    // emulation Binder stub and derives the caller UID there.
                    val cardInterface = cardEmulationInterface ?: throw it
                    Reflect.callMethod(
                        cardInterface,
                        "getAidGroupForService",
                        userId,
                        component,
                        "other",
                    )
                }
                val existingAids = if (existingGroup == null) {
                    emptyList()
                } else {
                    @Suppress("UNCHECKED_CAST")
                    (
                        Reflect.callMethod(
                            existingGroup,
                            "getAids",
                        ) as? List<Any?>
                        )
                        ?.mapNotNull { it as? String }
                        .orEmpty()
                }
                val desiredAids = listOf(selectedAid)

                if (
                    existingAids.map { it.uppercase(Locale.US) } ==
                    desiredAids
                ) {
                    return@runCatching false
                }

                val aidGroupClass = Reflect.findClass(
                    "android.nfc.cardemulation.AidGroup",
                    classLoader,
                )
                val aidGroup = Reflect.newInstance(
                    aidGroupClass,
                    desiredAids,
                    "other",
                )
                val updated = runCatching {
                    Reflect.callMethod(
                        serviceCache,
                        "registerAidGroupForService",
                        userId,
                        walletUid,
                        component,
                        aidGroup,
                    )
                }.getOrElse {
                    val cardInterface = cardEmulationInterface ?: throw it
                    Reflect.callMethod(
                        cardInterface,
                        "registerAidGroupForService",
                        userId,
                        component,
                        aidGroup,
                    )
                } as? Boolean == true
                if (updated) {
                    NativeLog.log(
                        "$TAG: synchronized selected wallet-card dynamic AID " +
                            "type=$cardType aid=$selectedAid ($reason)",
                    )
                } else {
                    NativeLog.log(
                        "$TAG: selected wallet-card dynamic AID update " +
                            "was rejected ($reason)",
                    )
                }
                updated
            }.getOrElse {
                NativeLog.log(
                    "$TAG: selected wallet-card dynamic AID sync failed " +
                        "($reason)",
                )
                NativeLog.log(it)
                false
            }
        }

        private fun normalizeAid(value: String?): String? {
            val normalized = value
                ?.trim()
                ?.uppercase(Locale.US)
                ?: return null
            if (
                normalized.length !in 10..32 ||
                normalized.length % 2 != 0 ||
                !normalized.matches(Regex("^[0-9A-F]+$"))
            ) {
                return null
            }
            return normalized
        }

        private fun showEidSwitchToast() {
            // Text toasts otherwise remain visible for roughly two seconds.
            // Cancel this confirmation after 500 ms as requested. This runs
            // only after a real eID identity change and successful dynamic
            // AID registration, never for duplicate wallet broadcasts.
            handler.postDelayed(
                {
                    runCatching {
                        val toast = Toast.makeText(
                            context,
                            "模拟卡已切换",
                            Toast.LENGTH_SHORT,
                        )
                        toast.show()
                        handler.postDelayed(
                            { runCatching { toast.cancel() } },
                            500L,
                        )
                    }.onFailure {
                        NativeLog.log("$TAG: eID switch toast failed")
                        NativeLog.log(it)
                    }
                },
                180L,
            )
        }

        private fun hydrateSelectedCardFromGlobalSettings() {
            runCatching {
                val resolver = context.contentResolver
                val globalCardType = Settings.Global.getString(
                    resolver,
                    "cardType",
                )
                val globalAid = normalizeAid(
                    Settings.Global.getString(resolver, "aid"),
                )
                if (
                    !globalCardType.isNullOrBlank() &&
                    !globalCardType.equals("defaultcard", ignoreCase = true) &&
                    globalAid != null
                ) {
                    cardType = globalCardType
                    aid = globalAid
                    parameterIndex = Settings.Global.getString(
                        resolver,
                        "parameter_index",
                    )
                    preferences.edit()
                        .putString("card_type", cardType)
                        .putString("aid", aid)
                        .putString("parameter_index", parameterIndex)
                        .apply()
                }
            }.onFailure {
                NativeLog.log(
                    "$TAG: selected card settings hydration failed",
                )
                NativeLog.log(it)
            }
        }

        private fun applySelectedCardRuntime(reason: String) {
            if (isCompatEnabled() && isAccessCard() && !usingDh) {
                // ColorOS applies the selected card's RF profile here, not
                // merely while its foreground page is open. This is what
                // makes screen-off/lock-screen access-card emulation work.
                activateRuntime(reason)
            } else {
                if (swipePage) {
                    swipePage = false
                    persistPageState()
                    handler.removeCallbacks(timeoutRollback)
                }
                if (
                    runtimeApplied ||
                    savedSak != null ||
                    savedDh85Mode != null
                ) {
                    deactivateRuntime("non_access_card")
                }
            }
        }

        private fun onSwipePage(intent: Intent) {
            when (intent.getIntExtra("swipePage", -1)) {
                1 -> {
                    if (!isAccessCard()) {
                        NativeLog.log(
                            "$TAG: ignored swipe-page enter for non-access card",
                        )
                        return
                    }
                    if (usingDh) {
                        NativeLog.log(
                            "$TAG: DH/HCE access-card parameters are not changed; " +
                                "off-host eSE path remains isolated",
                        )
                        return
                    }

                    swipePage = true
                    swipeStartedAt = System.currentTimeMillis()
                    persistPageState()
                    scheduleTimeout(NFC_BRIDGE_TIMEOUT_MS)
                    activateRuntime("swipe_page_enter")
                }

                0 -> {
                    swipePage = false
                    persistPageState()
                    handler.removeCallbacks(timeoutRollback)
                    NativeLog.log(
                        "$TAG: wallet swipe page exited; " +
                            "selected access-card RF profile retained",
                    )
                }
            }
        }

        private fun onSmartCardEvent(intent: Intent) {
            if (
                intent.getBooleanExtra("user_switch", false) &&
                swipePage &&
                isAccessCard() &&
                !usingDh
            ) {
                activateRuntime("user_switch")
            }
        }

        private fun reconcileAfterNfcReady(reason: String) {
            fixedWalletPolicy.reconcile(reason)
            if (!isNfcEnabled()) return

            val routingQueued = reconcileOfficialRouting(
                reason,
                force =
                    reason == "adapter_on" ||
                        reason == "adapter_stable" ||
                        reason == "service_start" ||
                        reason == "wallet_policy" ||
                        reason == "module_mode_change",
            )
            if (routingQueued) {
                // NfcService serializes protocol/technology route changes on
                // this same Handler. Posting the rest of the ColorOS sequence
                // guarantees route -> RF profile -> DH85 -> SAK -> apply.
                handler.post {
                    reconcileCardStateAfterRouting(reason)
                    applyRoutingAfterOfficialSequence(reason)
                }
                return
            }
            reconcileCardStateAfterRouting(reason)
        }

        private fun reconcileCardStateAfterRouting(reason: String) {
            if (!isCompatEnabled()) {
                if (
                    runtimeApplied ||
                    savedSak != null ||
                    savedDh85Mode != null
                ) {
                    deactivateRuntime("${reason}_system_mode")
                }
                return
            }

            val elapsed = System.currentTimeMillis() - swipeStartedAt
            if (swipePage) {
                if (elapsed in 0 until NFC_BRIDGE_TIMEOUT_MS) {
                    scheduleTimeout(NFC_BRIDGE_TIMEOUT_MS - elapsed)
                } else {
                    swipePage = false
                    persistPageState()
                }
            }

            if (isAccessCard() && !usingDh) {
                // A service/controller restart can lose live register state.
                // Keep the original snapshot but force one idempotent replay.
                if (runtimeApplied) {
                    runtimeApplied = false
                    persistRuntimeState()
                }
                activateRuntime(reason)
            } else if (
                runtimeApplied ||
                savedSak != null ||
                savedDh85Mode != null
            ) {
                deactivateRuntime("${reason}_non_access")
            }
        }

        private fun onNfcOff() {
            handler.removeCallbacks(timeoutRollback)
            routingLiveCompat = null
            fullRoutingRebuildInFlight = false
            fullRoutingRebuiltCompat = null
            runtimeApplied = false
            persistRuntimeState()
            NativeLog.log(
                "$TAG: NFC off; retained selected-card RF snapshot for " +
                    "event-driven replay or exact mode-change restore",
            )
        }

        /**
         * Mirrors ColorOS' default-route decision through the platform's own
         * NfcService queue. The route ID is resolved from eSE1 instead of
         * hard-coded, while the original Xiaomi routes are retained for an
         * exact system-mode restore.
         *
         * Returns true when route messages were queued. Callers then post the
         * RF/SAK work to the same Handler so the native order stays official.
         */
        private fun reconcileOfficialRouting(
            reason: String,
            force: Boolean = false,
        ): Boolean {
            val manager = routingManagerRef ?: return false
            val eseRoute = routingEse ?: return false
            val compat = isCompatEnabled()
            routingCompatEnabled = compat
            val isoRoute = if (compat) {
                eseRoute
            } else {
                routingOriginalIsoDep ?: return false
            }
            val offHostRoute = if (compat) {
                eseRoute
            } else {
                routingOriginalOffHost ?: return false
            }
            val felicaRoute = routingOriginalFelica ?: return false

            return runCatching {
                patchOfficialRoutingObjects(compat)

                if (!isNfcEnabled()) {
                    routingLiveCompat = null
                    return@runCatching false
                }
                if (!force && routingLiveCompat == compat) {
                    return@runCatching false
                }

                queueIsoDepRoute(nfcService, isoRoute)
                queueTechnologyRoutes(
                    nfcService,
                    offHostRoute,
                    felicaRoute,
                )
                routingLiveCompat = compat
                NativeLog.log(
                    "$TAG: official routing queued ($reason) " +
                        "iso=$isoRoute, ab=$offHostRoute, " +
                        "felica=$felicaRoute, compat=$compat",
                )
                true
            }.getOrElse {
                NativeLog.log(
                    "$TAG: official routing reconciliation failed ($reason)",
                )
                NativeLog.log(it)
                false
            }
        }

        private fun applyRoutingAfterOfficialSequence(reason: String) {
            runCatching {
                if (isNfcEnabled()) {
                    // Protocol/technology setters update the NFCC's pending
                    // routing table. ColorOS commits that transaction before
                    // refreshing discovery; applyRouting alone does not make
                    // the pending NFCEE destinations live.
                    Reflect.callMethod(
                        nfcService,
                        "commitRouting",
                        false,
                    )
                    handler.post {
                        runCatching {
                            if (isNfcEnabled()) {
                                val needsFullRebuild =
                                    reason == "adapter_stable" ||
                                    reason == "service_start" ||
                                    reason == "wallet_policy" ||
                                    reason == "module_mode_change"
                                if (
                                    needsFullRebuild &&
                                    beginFullRoutingRebuild(reason)
                                ) {
                                    return@runCatching
                                }
                                handler.post {
                                    finishNativeRoutingCommit(reason)
                                }
                            }
                        }.onFailure {
                            NativeLog.log(
                                "$TAG: official full routing rebuild failed " +
                                    "($reason)",
                            )
                            NativeLog.log(it)
                        }
                    }
                }
            }.onFailure {
                NativeLog.log("$TAG: final official routing commit failed")
                NativeLog.log(it)
            }
        }

        /**
         * AidRoutingManager's forced transaction calls commitRouting(true),
         * which waits for NfcService's Handler to process MSG_COMMIT_ROUTING.
         * Calling it from that Handler deadlocks until the 10-second timeout.
         * Start one short-lived worker so the Handler remains free to perform
         * the official clear -> AIDs -> protocol/tech -> commit sequence.
         */
        private fun beginFullRoutingRebuild(reason: String): Boolean {
            val compat = isCompatEnabled()
            synchronized(this) {
                if (fullRoutingRebuildInFlight) return true
                if (fullRoutingRebuiltCompat == compat) return false
                fullRoutingRebuildInFlight = true
            }

            Thread(
                {
                    val rebuildStatus = runCatching {
                        val cardEmulationManager =
                            Reflect.getObjectField(
                                nfcService,
                                "mCardEmulationManager",
                            )
                        rebuildAidRouting(cardEmulationManager)
                    }.getOrElse {
                        NativeLog.log(
                            "$TAG: official full routing worker failed " +
                                "($reason)",
                        )
                        NativeLog.log(it)
                        null
                    }

                    handler.post {
                        synchronized(this) {
                            fullRoutingRebuildInFlight = false
                            if (rebuildStatus == 0) {
                                fullRoutingRebuiltCompat = compat
                            }
                        }
                        NativeLog.log(
                            "$TAG: official full routing rebuild " +
                                "status=$rebuildStatus ($reason)",
                        )
                        finishNativeRoutingCommit(reason)
                    }
                },
                "ColorOsNfcRouting",
            ).start()
            return true
        }

        private fun finishNativeRoutingCommit(reason: String) {
            runCatching {
                if (isNfcEnabled()) {
                                // HyperOS drops MSG_COMMIT_ROUTING when its
                                // discovery state is briefly false during
                                // adapter bring-up. Finish the same native
                                // DeviceHost transaction synchronously on
                                // NfcService's own Handler. This is a one-shot
                                // fallback, not a polling loop.
                                val compat = isCompatEnabled()
                                val isoRoute = if (compat) {
                                    routingEse
                                } else {
                                    routingOriginalIsoDep
                                } ?: return@runCatching
                                val offHostRoute = if (compat) {
                                    routingEse
                                } else {
                                    routingOriginalOffHost
                                } ?: return@runCatching
                                val felicaRoute =
                                    routingOriginalFelica
                                        ?: return@runCatching
                                val deviceHost =
                                    Reflect.getObjectField(
                                        nfcService,
                                        "mDeviceHost",
                                    )
                                callExactMethod(
                                    deviceHost,
                                    "setIsoDepProtocolRoute",
                                    arrayOf(Int::class.javaPrimitiveType!!),
                                    arrayOf(isoRoute),
                                )
                                callExactMethod(
                                    deviceHost,
                                    "setTechnologyABFRoute",
                                    arrayOf(
                                        Int::class.javaPrimitiveType!!,
                                        Int::class.javaPrimitiveType!!,
                                    ),
                                    arrayOf(offHostRoute, felicaRoute),
                                )
                                val status = (
                                    Reflect.callMethod(
                                        deviceHost,
                                        "commitRouting",
                                    ) as? Number
                                    )?.toInt()
                                NativeLog.log(
                                    "$TAG: direct official routing commit " +
                                        "status=$status iso=$isoRoute, " +
                                        "ab=$offHostRoute, " +
                                        "felica=$felicaRoute ($reason)",
                                )
                                Reflect.callMethod(
                                    nfcService,
                                    "applyRouting",
                                    true,
                                )
                }
            }.onFailure {
                NativeLog.log(
                    "$TAG: post-rebuild native routing commit failed ($reason)",
                )
                NativeLog.log(it)
                }
        }

        private fun activateRuntime(reason: String) {
            if (!isNfcEnabled()) {
                NativeLog.log(
                    "$TAG: deferred access-card RF activation until NFC is on",
                )
                return
            }
            if (!isCompatEnabled()) return
            if (!isAccessCard() || usingDh) return
            if (runtimeApplied) return

            val existingSnapshot = savedSak
            val sakSnapshot = existingSnapshot ?: readSakRegister() ?: run {
                    NativeLog.log(
                        "$TAG: A11B snapshot failed; access-card RF change aborted",
                    )
                    return
                }
            val existingDh85Snapshot = savedDh85Mode
            val dh85Snapshot = existingDh85Snapshot ?: readDh85Mode() ?: run {
                    NativeLog.log(
                        "$TAG: DH85 snapshot failed; access-card RF change aborted",
                    )
                    return
                }
            val baseConfig = if (existingSnapshot == null) {
                readTransitConfig(
                    File("/data/vendor/nfc/libnfc-nxpTransit.conf"),
                ) ?: readTransitConfig(
                    File("/data/nfc/libnfc-nxpTransit.conf"),
                )
            } else {
                savedTransitConfig
            }
            val accessConfig = readTransitConfig(resolveAccessProfile())
            if (baseConfig == null || accessConfig == null) {
                NativeLog.log("$TAG: access-card RF unavailable: original/selected transit profile missing; no RF mutation")
                return
            }

            if (existingSnapshot == null) {
                savedSak = sakSnapshot
                savedTransitConfig = baseConfig
            }
            if (existingDh85Snapshot == null) {
                savedDh85Mode = dh85Snapshot
            }
            persistRuntimeState()

            if (!applyTransitConfig(accessConfig)) {
                NativeLog.log("$TAG: access-card profile rejected; RF mutation stopped")
                return
            }

            // ColorOS' official non-DH/eSE branch first writes CORE_SET_CONFIG
            // 85=01 (disable host-side Type-A parameter override), then calls
            // setForceSAK(false, 8), which maps to A11B=00 on SN220T. The eSE
            // applet is then responsible for advertising its own ATQA/SAK.
            if (!writeDh85Mode(1)) {
                if (baseConfig != null) {
                    applyTransitConfig(baseConfig)
                }
                NativeLog.log(
                    "$TAG: official eSE DH85 switch failed; restored transit profile",
                )
                return
            }
            if (!writeSakRegister(sakSnapshot, 0)) {
                writeDh85Mode(dh85Snapshot)
                if (baseConfig != null) {
                    applyTransitConfig(baseConfig)
                }
                NativeLog.log(
                    "$TAG: A11B update failed; restored DH85/transit state",
                )
                return
            }

            runtimeApplied = true
            persistRuntimeState()
            NativeLog.log(
                "$TAG: selected access-card RF state active ($reason)",
            )
        }

        private fun deactivateRuntime(reason: String) {
            if (
                !runtimeApplied &&
                savedSak == null &&
                savedDh85Mode == null
            ) {
                return
            }
            if (!isNfcEnabled()) {
                onNfcOff()
                return
            }

            val baseConfig = savedTransitConfig ?: readTransitConfig(
                File("/data/vendor/nfc/libnfc-nxpTransit.conf"),
            )
            val profileRestored =
                baseConfig == null || applyTransitConfig(baseConfig)
            val sakRestored = savedSak?.let {
                writeSakRegister(it, null)
            } ?: true
            val dh85Restored = savedDh85Mode?.let {
                writeDh85Mode(it)
            } ?: true

            if (profileRestored && sakRestored && dh85Restored) {
                runtimeApplied = false
                savedSak = null
                savedDh85Mode = null
                savedTransitConfig = null
                persistRuntimeState()
                NativeLog.log(
                    "$TAG: restored exact pre-access-card RF state ($reason)",
                )
            } else {
                NativeLog.log(
                    "$TAG: RF restore incomplete ($reason) profile=$profileRestored " +
                        "sak=$sakRestored dh85=$dh85Restored; snapshot retained",
                )
            }
        }

        private fun isAccessCard(): Boolean {
            return cardType == ACCESS_CARD_TYPE &&
                aid?.startsWith(ACCESS_CARD_AID_PREFIX, ignoreCase = true) == true
        }

        private fun isOffHostWalletCard(): Boolean {
            val selectedType = cardType
            if (
                selectedType.isNullOrBlank() ||
                selectedType.equals("defaultcard", ignoreCase = true)
            ) {
                return false
            }
            // DH access cards are intentionally served by Android HCE. Every
            // other selected wallet card uses the eSE/off-host route.
            if (isAccessCard() && usingDh) return false
            return normalizeAid(aid) != null
        }

        private fun resolveAccessProfile(): File {
            val index = parameterIndex
            if (
                index != null &&
                Regex("^index[0-9]{1,2}$").matches(index)
            ) {
                val indexed = File(
                    "/data/vendor/nfc/libnfc_accesscard_${index}_config.conf",
                )
                if (indexed.isFile) return indexed
            }
            return File("/data/vendor/nfc/libnfc_accesscard_config.conf")
        }

        private fun profileLabel(): String {
            val index = parameterIndex
            return if (
                index != null &&
                Regex("^index[0-9]{1,2}$").matches(index) &&
                File(
                    "/data/vendor/nfc/libnfc_accesscard_${index}_config.conf",
                ).isFile
            ) {
                index
            } else {
                "default"
            }
        }

        private fun readTransitConfig(file: File): String? {
            return runCatching {
                if (!file.isFile || file.length() !in 1..262_144) {
                    return@runCatching null
                }
                file.readText(Charsets.UTF_8)
            }.getOrElse {
                NativeLog.log("$TAG: failed reading ${file.absolutePath}")
                NativeLog.log(it)
                null
            }
        }

        private fun applyTransitConfig(config: String): Boolean {
            var data: Parcel? = null
            var reply: Parcel? = null
            return runCatching {
                val serviceManager = Reflect.findClass(
                    "android.os.ServiceManager",
                    classLoader,
                )
                val binder = Reflect.callStaticMethod(
                    serviceManager,
                    "getService",
                    NXP_TRANSIT_SERVICE,
                ) as? IBinder ?: return@runCatching false
                if (binder.interfaceDescriptor != NXP_TRANSIT_DESCRIPTOR) {
                    NativeLog.log(
                        "$TAG: unexpected NXP transit descriptor " +
                            binder.interfaceDescriptor,
                    )
                    return@runCatching false
                }

                data = Parcel.obtain()
                reply = Parcel.obtain()
                data!!.writeInterfaceToken(NXP_TRANSIT_DESCRIPTOR)
                data!!.writeString(config)
                if (
                    !binder.transact(
                        NXP_SET_TRANSIT_CONFIG_TRANSACTION,
                        data!!,
                        reply!!,
                        0,
                    )
                ) {
                    return@runCatching false
                }
                reply!!.readException()
                reply!!.readInt() != 0
            }.getOrElse {
                NativeLog.log("$TAG: NXP transit config transaction failed")
                NativeLog.log(it)
                false
            }.also {
                reply?.recycle()
                data?.recycle()
            }
        }

        private fun readSakRegister(): ByteArray? {
            return runCatching {
                val rfConfigUtils = Reflect.findClass(
                    "com.android.nfc.rftools.RFConfigUtils",
                    classLoader,
                )
                val utils = Reflect.callStaticMethod(
                    rfConfigUtils,
                    "getInstance",
                )
                val response = Reflect.callMethod(
                    utils,
                    "getRegisterInfo",
                    byteArrayOf(0xA1.toByte(), 0x1B),
                )
                val status = (
                    Reflect.getObjectField(response, "status") as? Number
                    )?.toInt()
                val payload = Reflect.getObjectField(
                    response,
                    "payload",
                ) as? ByteArray
                if (status != 0 || payload == null || payload.size <= 5) {
                    return@runCatching null
                }
                payload.copyOfRange(5, payload.size)
            }.getOrElse {
                NativeLog.log("$TAG: failed to snapshot A11B")
                NativeLog.log(it)
                null
            }
        }

        private fun writeSakRegister(
            source: ByteArray,
            forcedMode: Int?,
        ): Boolean {
            if (source.isEmpty() || source.size > 250) return false
            val target = source.copyOf()
            if (forcedMode != null) {
                target[0] = forcedMode.toByte()
            }
            return runCatching {
                if (readSakRegister()?.contentEquals(target) == true) {
                    return@runCatching true
                }
                val result = Reflect.callMethod(
                    nfcService,
                    "sendRFConfig",
                    byteArrayOf(0xA1.toByte(), 0x1B),
                    target,
                ) as? Number
                if (result?.toInt() == 0) return@runCatching true

                // A17 gates Xiaomi's public RF tuning facade behind a vendor
                // property absent on OnePlus. Do not enable Xiaomi's entire
                // automatic RF policy. Send exactly its original CORE_SET
                // packet, limited to this bridge's A11B snapshot/SAK update.
                val feature = Reflect.findClassIfExists(
                    "com.android.nfc.Feature", classLoader,
                ) ?: return@runCatching false
                if (result?.toInt() != 3 ||
                    Reflect.callStaticMethod(feature, "isRFCustomEnabled") != false
                ) return@runCatching false
                val deviceHost = Reflect.getObjectField(nfcService, "mDeviceHost")
                val lock = runCatching {
                    Reflect.getObjectField(nfcService, "mRfConfigLock")
                }.getOrDefault(nfcService)
                synchronized(lock) {
                    Reflect.callMethod(deviceHost, "disableDiscovery")
                    try {
                        val payload = byteArrayOf(1, 0xA1.toByte(), 0x1B, target.size.toByte()) + target
                        val response = sendRawCoreCommand(0x02, payload)
                            ?: return@runCatching false
                        val status = (Reflect.getObjectField(response, "status") as? Number)?.toInt()
                        val data = Reflect.getObjectField(response, "payload") as? ByteArray
                        val accepted = status == 0 && data != null && data.isNotEmpty() && data[0].toInt() == 0
                        val verified = accepted && readSakRegister()?.contentEquals(target) == true
                        NativeLog.log(
                            "$TAG: A17 wallet SAK fallback accepted=$accepted verified=$verified mode=${target[0].toInt() and 255}",
                        )
                        verified
                    } finally {
                        Reflect.callMethod(nfcService, "applyRouting", true)
                    }
                }
            }.getOrElse {
                NativeLog.log("$TAG: failed writing A11B")
                NativeLog.log(it)
                false
            }
        }

        /**
         * Reads NCI CORE_CONFIG parameter 0x85. ColorOS uses value 0x01 for
         * the eSE path and 0x00 for its DH/HCE Type-A override path.
         */
        private fun readDh85Mode(): Int? {
            return runCatching {
                val response = sendRawCoreCommand(
                    0x03,
                    byteArrayOf(0x01, 0x85.toByte()),
                ) ?: return@runCatching null
                val status = (
                    Reflect.getObjectField(response, "status") as? Number
                    )?.toInt()
                val payload = Reflect.getObjectField(
                    response,
                    "payload",
                ) as? ByteArray
                if (status != 0 || payload == null || payload.size < 5) {
                    return@runCatching null
                }
                for (index in 0 until payload.size - 2) {
                    if (
                        (payload[index].toInt() and 0xff) == 0x85 &&
                        (payload[index + 1].toInt() and 0xff) == 1
                    ) {
                        val value = payload[index + 2].toInt() and 0xff
                        return@runCatching value.takeIf { it == 0 || it == 1 }
                    }
                }
                null
            }.getOrElse {
                NativeLog.log("$TAG: failed to snapshot DH85")
                NativeLog.log(it)
                null
            }
        }

        private fun writeDh85Mode(value: Int): Boolean {
            if (value != 0 && value != 1) return false
            return runCatching {
                val current = readDh85Mode()
                val success = if (current == value) {
                    true
                } else {
                    val deviceHost = Reflect.getObjectField(
                        nfcService,
                        "mDeviceHost",
                    )
                    Reflect.callMethod(deviceHost, "disableDiscovery")
                    try {
                        val response = sendRawCoreCommand(
                            0x02,
                            byteArrayOf(
                                0x01,
                                0x85.toByte(),
                                0x01,
                                value.toByte(),
                            ),
                        ) ?: return@runCatching false
                        val status = (
                            Reflect.getObjectField(
                                response,
                                "status",
                            ) as? Number
                            )?.toInt()
                        val responsePayload = Reflect.getObjectField(
                            response,
                            "payload",
                        ) as? ByteArray
                        val accepted =
                            status == 0 &&
                                (responsePayload == null ||
                                    responsePayload.isEmpty() ||
                                    responsePayload[0].toInt() == 0)
                        if (!accepted) {
                            NativeLog.log(
                                "$TAG: DH85 CORE_SET rejected " +
                                    "status=$status payload=" +
                                    bytesToHex(responsePayload),
                            )
                        }
                        accepted
                    } finally {
                        Reflect.callMethod(
                            nfcService,
                            "applyRouting",
                            true,
                        )
                    }
                }
                if (success) {
                    // ColorOS stores whether DH mode is enabled, which is the
                    // inverse of the raw controller value.
                    Settings.Global.putInt(
                        context.contentResolver,
                        "set_85_config_mode",
                        if (value == 0) 1 else 0,
                    )
                }
                success
            }.getOrElse {
                NativeLog.log("$TAG: failed writing DH85")
                NativeLog.log(it)
                false
            }
        }

        private fun sendRawCoreCommand(
            oid: Int,
            payload: ByteArray,
        ): Any? {
            val deviceHost = Reflect.getObjectField(
                nfcService,
                "mDeviceHost",
            )
            return Reflect.callMethod(
                deviceHost,
                "sendRawVendorCmd",
                1,
                0,
                oid,
                payload,
            )
        }

        private fun isNfcEnabled(): Boolean {
            return runCatching {
                Reflect.callMethod(
                    nfcService,
                    "isNfcEnabled",
                ) as Boolean
            }.getOrDefault(false)
        }

        private fun isCompatEnabled(): Boolean {
            return true
        }

        private fun mirrorColorOsCardSettings(intent: Intent) {
            runCatching {
                val resolver = context.contentResolver
                Settings.Global.putString(resolver, "cardType", cardType)
                Settings.Global.putString(resolver, "aid", aid)
                Settings.Global.putString(
                    resolver,
                    "parameter_index",
                    parameterIndex,
                )
                val sak = intent.getStringExtra("sak")
                Settings.Global.putInt(
                    resolver,
                    "sak",
                    sak?.toIntOrNull(16) ?: 0,
                )
            }.onFailure {
                NativeLog.log("$TAG: failed mirroring ColorOS card settings")
                NativeLog.log(it)
            }
        }

        private fun scheduleTimeout(delayMs: Long) {
            handler.removeCallbacks(timeoutRollback)
            handler.postDelayed(timeoutRollback, delayMs.coerceAtLeast(1L))
        }

        private fun persistPageState() {
            preferences.edit()
                .putBoolean("swipe_page", swipePage)
                .putLong("swipe_started_at", swipeStartedAt)
                .apply()
        }

        private fun persistRuntimeState() {
            val editor = preferences.edit()
                .putBoolean("runtime_applied", runtimeApplied)
                .putString("saved_sak", bytesToHex(savedSak))
                .putString("saved_transit_config", savedTransitConfig)
            val dh85 = savedDh85Mode
            if (dh85 == null) {
                editor.remove("saved_dh85_mode")
            } else {
                editor.putInt("saved_dh85_mode", dh85)
            }
            editor.apply()
        }

        private fun bytesToHex(bytes: ByteArray?): String? {
            return bytes?.joinToString("") {
                String.format(Locale.ROOT, "%02X", it.toInt() and 0xff)
            }
        }

        private fun hexToBytes(value: String?): ByteArray? {
            if (
                value == null ||
                value.length < 2 ||
                value.length % 2 != 0 ||
                !value.matches(Regex("^[0-9A-Fa-f]+$"))
            ) {
                return null
            }
            return runCatching {
                ByteArray(value.length / 2) { index ->
                    value.substring(index * 2, index * 2 + 2)
                        .toInt(16)
                        .toByte()
                }
            }.getOrNull()
        }
    }

    /** Check the complete Java routing/RF contract before any controller write. */
    private fun preflight(service: Any, loader: ClassLoader) {
        val intType=Int::class.javaPrimitiveType!!
        val boolType=Boolean::class.javaPrimitiveType!!
        val host=Reflect.getObjectField(service,"mDeviceHost")
        Reflect.requireMethod(service,"sendMessage",intType,Any::class.java)
        Reflect.requireMethod(service,"setTechnologyABFRoute",intType,intType)
        Reflect.requireMethod(service,"commitRouting",boolType)
        Reflect.requireMethod(service,"applyRouting",boolType)
        Reflect.requireMethod(service,"sendRFConfig",ByteArray::class.java,ByteArray::class.java)
        Reflect.requireMethod(host,"setIsoDepProtocolRoute",intType)
        Reflect.requireMethod(host,"setTechnologyABFRoute",intType,intType)
        Reflect.requireMethod(host,"commitRouting")
        Reflect.requireMethod(host,"disableDiscovery")
        Reflect.requireMethod(host,"sendRawVendorCmd",intType,intType,intType,ByteArray::class.java)
        val manager=Reflect.getObjectField(service,"mCardEmulationManager")
        val aidCache=Reflect.getObjectField(manager,"mAidCache")
        Reflect.requireMethod(aidCache,"updateRoutingLocked",boolType,boolType)
        val rf=Reflect.callStaticMethod(Reflect.findClass("com.android.nfc.rftools.RFConfigUtils",loader),"getInstance")!!
        Reflect.requireMethod(rf,"getRegisterInfo",ByteArray::class.java)
    }
    private fun isColorOsWalletMode(context: Context): Boolean = true
}
