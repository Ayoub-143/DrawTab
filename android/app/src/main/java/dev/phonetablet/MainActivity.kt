package dev.phonetablet

import android.app.Activity
import android.content.SharedPreferences
import android.graphics.Bitmap
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.roundToInt

class MainActivity : Activity() {

    companion object {
        const val PORT = 40404            // must match --port of the laptop daemon
        const val VOLUME_STEP = 0.05f
    }

    private val engine = PressureEngine()
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var prefs: SharedPreferences
    private lateinit var link: Link
    private lateinit var pad: PadView
    private lateinit var slider: LevelSlider
    private lateinit var inkButton: Button
    private lateinit var status: TextView
    private lateinit var leftStrip: View
    private lateinit var sidePanel: View
    private lateinit var miniBar: View
    private lateinit var miniInk: Button
    private var bigMode = false
    private val pressureToggles = mutableListOf<CheckBox>()
    private var eraser = false
    private var stylusButton = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        prefs = getSharedPreferences("phonetablet", MODE_PRIVATE)
        engine.level = prefs.getFloat("level", 0.6f)
        engine.useSpeed = prefs.getBoolean("speed", true)
        engine.useContact = prefs.getBoolean("contact", false)
        engine.useRamp = prefs.getBoolean("ramp", true)
        engine.useTaper = prefs.getBoolean("taper", true)

        link = Link(
            PORT,
            onStatus = { connected ->
                ui.post {
                    updateStatus(connected)
                    pad.setConnected(connected)
                    if (connected) resendState()
                }
            },
            onAspect = { w, h -> ui.post { pad.setAspect(w, h) } },
            onFrame = { w, h, px ->
                val bmp = Bitmap.createBitmap(px, w, h, Bitmap.Config.ARGB_8888)
                ui.post { pad.setFrame(bmp) }
            },
        )

        pad = PadView(this, link, engine)
        slider = LevelSlider(this).also {
            it.level = engine.level
            it.onUserChange = { v -> setLevel(v) }
        }
        inkButton = holdButton("INK\n(hold)") { held -> pad.setInkHeld(held) }.apply {
            textSize = 16f
            addOnLayoutChangeListener { v, l, t, r, b, _, _, _, _ ->
                if (Build.VERSION.SDK_INT >= 29) {
                    v.systemGestureExclusionRects = listOf(Rect(0, 0, r - l, b - t))
                }
            }
        }

        // Left strip: pressure slider normally, big INK button in precision mode.
        val left = FrameLayout(this)
        leftStrip = left
        left.addView(slider, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        left.addView(inkButton, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(0xFF000000.toInt())
            isMotionEventSplittingEnabled = true   // slider / buttons / pad can be touched at once
        }
        root.addView(left, LinearLayout.LayoutParams(dp(72), LinearLayout.LayoutParams.MATCH_PARENT))
        root.addView(pad, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f))
        sidePanel = buildSidePanel()
        root.addView(sidePanel, LinearLayout.LayoutParams(dp(132), LinearLayout.LayoutParams.MATCH_PARENT))

        // Big pad mode: the pad takes the whole screen, a small floating bar keeps the key buttons.
        val screen = FrameLayout(this)
        screen.addView(root, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        miniBar = buildMiniBar()
        screen.addView(
            miniBar,
            FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.END)
                .apply { setMargins(0, dp(6), dp(6), 0) },
        )
        setContentView(screen)

        applyPrecision(prefs.getBoolean("precision", false))
        applyBigPad(prefs.getBoolean("bigpad", false))
        goImmersive()
    }

    override fun onResume() {
        super.onResume()
        goImmersive()
        link.start()
    }

    override fun onPause() {
        link.stop()
        super.onPause()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) goImmersive()
    }

    // ------------------------------------------------------------------ volume keys = pressure

    override fun dispatchKeyEvent(ev: KeyEvent): Boolean {
        val code = ev.keyCode
        if (code == KeyEvent.KEYCODE_VOLUME_UP || code == KeyEvent.KEYCODE_VOLUME_DOWN) {
            if (ev.action == KeyEvent.ACTION_DOWN) {
                val step = if (code == KeyEvent.KEYCODE_VOLUME_UP) VOLUME_STEP else -VOLUME_STEP
                setLevel(engine.level + step)
            }
            return true   // swallow it so the system volume UI doesn't pop up
        }
        return super.dispatchKeyEvent(ev)
    }

    private fun setLevel(v: Float) {
        val lv = v.coerceIn(LevelSlider.MIN, 1f)
        engine.level = lv
        slider.level = lv
        prefs.edit().putFloat("level", lv).apply()
    }

    // ------------------------------------------------------------------ precision mode

    /** Precision = pressure locked at 100% + finger only aims + hold INK to draw. */
    private fun applyPrecision(on: Boolean) {
        engine.fixedMax = on
        pad.aimMode = on
        slider.visibility = if (on) View.GONE else View.VISIBLE
        inkButton.visibility = if (on) View.VISIBLE else View.GONE
        pressureToggles.forEach { it.visibility = if (on) View.GONE else View.VISIBLE }
        miniInk.visibility = if (on && bigMode) View.VISIBLE else View.GONE
        savePref("precision", on)
    }

    // ------------------------------------------------------------------ big pad mode

    private fun applyBigPad(on: Boolean) {
        bigMode = on
        leftStrip.visibility = if (on) View.GONE else View.VISIBLE
        sidePanel.visibility = if (on) View.GONE else View.VISIBLE
        miniBar.visibility = if (on) View.VISIBLE else View.GONE
        miniInk.visibility = if (on && pad.aimMode) View.VISIBLE else View.GONE
        savePref("bigpad", on)
    }

    /** Small floating buttons shown in big pad mode (top right corner). */
    private fun buildMiniBar(): View {
        fun mini(b: Button): Button = b.apply {
            textSize = 10f
            setAllCaps(false)
            minWidth = 0
            minimumWidth = 0
            minHeight = 0
            minimumHeight = 0
            setPadding(dp(2), 0, dp(2), 0)
        }
        fun lp() = LinearLayout.LayoutParams(dp(54), dp(38)).apply { bottomMargin = dp(4) }
        fun click(label: String, action: () -> Unit) =
            mini(Button(this).apply { text = label; setOnClickListener { action() } })

        miniInk = mini(holdButton("INK") { held -> pad.setInkHeld(held) })
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            alpha = 0.8f
            addOnLayoutChangeListener { v, l, t, r, b, _, _, _, _ ->
                if (Build.VERSION.SDK_INT >= 29) {
                    v.systemGestureExclusionRects = listOf(Rect(0, 0, r - l, b - t))
                }
            }
        }
        bar.addView(click("Exit") { applyBigPad(false) }, lp())
        bar.addView(miniInk, lp())
        bar.addView(
            mini(holdButton("Stylus") { held ->
                stylusButton = held
                link.send("S ${if (held) 1 else 0}\n")
            }),
            lp(),
        )
        bar.addView(click("Area") { link.send("R\n") }, lp())
        bar.addView(click("Full") { link.send("R0\n") }, lp())
        return bar
    }

    // ------------------------------------------------------------------ side panel

    private fun buildSidePanel(): View {
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }

        status = TextView(this).apply {
            textSize = 12f
            setPadding(0, 0, 0, dp(6))
        }
        updateStatus(false)
        col.addView(status)

        val toggles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        toggles.addView(toggle("Precision", prefs.getBoolean("precision", false)) { applyPrecision(it) })
        pad.rememberLast = prefs.getBoolean("lastpoint", true)
        toggles.addView(toggle("Last point", pad.rememberLast) { pad.rememberLast = it; savePref("lastpoint", it) })
        pad.screenView = prefs.getBoolean("screenview", true)
        toggles.addView(toggle("Screen view", pad.screenView) { pad.screenView = it; savePref("screenview", it) })
        toggles.addView(toggle("Eraser", false) { on ->
            eraser = on
            link.send("E ${if (on) 1 else 0}\n")
        })
        pressureToggles += toggle("Speed", engine.useSpeed) { engine.useSpeed = it; savePref("speed", it) }
        pressureToggles += toggle("Contact", engine.useContact) { engine.useContact = it; savePref("contact", it) }
        pressureToggles += toggle("Ramp in", engine.useRamp) { engine.useRamp = it; savePref("ramp", it) }
        pressureToggles += toggle("Taper out", engine.useTaper) { engine.useTaper = it; savePref("taper", it) }
        pressureToggles.forEach { toggles.addView(it) }

        val scroll = ScrollView(this).apply { addView(toggles) }
        col.addView(scroll, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))

        // Active area: "Area" opens a drag-a-box selector on the laptop screen, "Full" undoes it.
        val areaRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun areaButton(label: String, cmd: String) = Button(this).apply {
            text = label
            textSize = 12f
            setAllCaps(false)
            minWidth = 0
            minimumWidth = 0
            setPadding(0, 0, 0, 0)
            setOnClickListener { link.send(cmd) }
        }
        areaRow.addView(areaButton("Area", "R\n"), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        areaRow.addView(areaButton("Full", "R0\n"), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        col.addView(areaRow)

        col.addView(Button(this).apply {
            text = "Big pad"
            textSize = 12f
            setAllCaps(false)
            setOnClickListener { applyBigPad(true) }
        })

        col.addView(holdButton("Stylus btn") { held ->
            stylusButton = held
            link.send("S ${if (held) 1 else 0}\n")
        })

        col.addView(TextView(this).apply {
            text = "Vol +/- = pressure"
            textSize = 11f
            setTextColor(0xFF8A8D99.toInt())
            setPadding(0, dp(6), 0, 0)
        })
        return col
    }

    /** A button that is "held" while touched (also works while another finger is on the pad). */
    private fun holdButton(label: String, onHold: (Boolean) -> Unit): Button =
        Button(this).apply {
            text = label
            textSize = 12f
            setAllCaps(false)
            setOnTouchListener { v, ev ->
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        v.isPressed = true
                        onHold(true)
                    }
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                        v.isPressed = false
                        onHold(false)
                    }
                }
                true
            }
        }

    private fun toggle(label: String, initial: Boolean, onChange: (Boolean) -> Unit): CheckBox =
        CheckBox(this).apply {
            text = label
            textSize = 13f
            setTextColor(0xFFDDDDDD.toInt())
            minHeight = dp(34)
            isChecked = initial
            setOnCheckedChangeListener { _, checked -> onChange(checked) }
        }

    private fun savePref(key: String, value: Boolean) {
        prefs.edit().putBoolean(key, value).apply()
    }

    private fun updateStatus(connected: Boolean) {
        status.text = if (connected) "● connected" else "○ waiting for laptop…"
        status.setTextColor(if (connected) 0xFF5CE08A.toInt() else 0xFFFFB454.toInt())
    }

    /** After a (re)connect the laptop has forgotten the tool/button state. */
    private fun resendState() {
        link.send("E ${if (eraser) 1 else 0}\nS ${if (stylusButton) 1 else 0}\n")
    }

    // ------------------------------------------------------------------ misc

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).roundToInt()

    @Suppress("DEPRECATION")
    private fun goImmersive() {
        if (Build.VERSION.SDK_INT >= 30) {
            window.insetsController?.let {
                it.hide(WindowInsets.Type.systemBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or
                    View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or
                    View.SYSTEM_UI_FLAG_FULLSCREEN or
                    View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                )
        }
    }
}
