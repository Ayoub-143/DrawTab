package dev.phonetablet

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * The drawing surface. Only the first finger is tracked; extra fingers are ignored.
 * The active pad is letterboxed to the laptop screen's aspect ratio so strokes aren't stretched.
 *
 * Normal mode: finger down = pen touching.
 * Aim (precision) mode: the finger only AIMS (pen hovers, you see the brush outline on the laptop
 * and a crosshair here). Strokes are drawn only while the INK button is held with the other hand.
 */
class PadView(
    context: Context,
    private val link: Link,
    private val engine: PressureEngine,
) : View(context) {

    companion object {
        const val COORD_MAX = 32767
        const val PRESSURE_MAX = 4095
    }

    private val d = resources.displayMetrics.density
    private var aspect = 16f / 9f
    private var aspectLabel = "16:9"
    private val pad = RectF()
    private val handler = Handler(Looper.getMainLooper())

    private var pointerId = -1          // the finger we follow
    private var inking = false          // a stroke (pen touching) is in progress
    private var inkHeld = false         // INK button state (aim mode)

    var aimMode = false
        set(v) {
            if (field == v) return
            if (inking) stopInk(false)
            field = v
            inkHeld = false
            invalidate()
        }

    /** Remember where the finger lifted: show a ring there, and snap a nearby new touch onto it. */
    var rememberLast = true
        set(v) {
            field = v
            if (!v) hasMark = false
            invalidate()
        }
    /** While the finger is lifted the laptop streams the active screen area, shown behind the pad. */
    var screenView = true
        set(v) {
            field = v
            if (!v) {
                showFrame = false
                if (connected) link.send("V 0\n")
            } else if (connected && pointerId < 0) {
                link.send("V 1\n")
            }
            invalidate()
        }
    private var frame: Bitmap? = null
    private var showFrame = false
    private val framePaint = Paint(Paint.FILTER_BITMAP_FLAG)

    fun setFrame(bmp: Bitmap) {
        frame = bmp
        if (screenView && pointerId < 0) {
            showFrame = true
            invalidate()
        }
    }

    private var hasMark = false
    private var markNx = 0f
    private var markNy = 0f
    private var snapDx = 0f             // offset applied to the current touch after a snap
    private var snapDy = 0f
    private val snapRadius = 22f * d    // ~3.5 mm: close enough to mean "here", not a free jump

    private var lastP = 0.5f
    private var lastNx = 0f
    private var lastNy = 0f
    private var curSize = 0f
    private var touchX = -1f
    private var touchY = -1f
    private var shownP = 0f
    private var connected = false

    private var tailActive = false
    private var tailSteps: List<Triple<Float, Float, Float>> = emptyList()
    private var tailIndex = 0

    private val bgPaint = Paint().apply { color = 0xFF050505.toInt() }
    private val padPaint = Paint().apply { color = 0xFF202126.toInt() }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF3A3C45.toInt()
        style = Paint.Style.STROKE
        strokeWidth = 2f * d
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF70737F.toInt()
        textSize = 14f * d
        textAlign = Paint.Align.CENTER
    }
    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF6AA9FF.toInt()
        style = Paint.Style.STROKE
        strokeWidth = 2f * d
    }
    private val crossPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0x886AA9FF.toInt()
        style = Paint.Style.STROKE
        strokeWidth = 1f * d
    }
    private val markPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xAAFFC857.toInt()
        style = Paint.Style.STROKE
        strokeWidth = 2f * d
    }
    private val markDotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xAAFFC857.toInt()
        style = Paint.Style.FILL
    }
    private val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFFFF6A5C.toInt()
        style = Paint.Style.FILL
    }

    fun setConnected(c: Boolean) {
        connected = c
        if (!c) showFrame = false
        else if (screenView && pointerId < 0) link.send("V 1\n")
        invalidate()
    }

    fun setAspect(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        aspect = w.toFloat() / h
        aspectLabel = "$w:$h"
        hasMark = false                 // the pad now means a different part of the screen
        showFrame = false               // the old picture shows another region; a fresh one follows
        frame = null
        computePad()
        invalidate()
    }

    /** INK button (aim mode): hold to draw at the aimed position. */
    fun setInkHeld(held: Boolean) {
        inkHeld = held
        if (!aimMode || pointerId < 0) return
        if (held && !inking) startInk(SystemClock.uptimeMillis())
        else if (!held && inking) stopInk(false)
        invalidate()
    }

    // ------------------------------------------------------------------ layout / draw

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        computePad()
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        super.onLayout(changed, l, t, r, b)
        if (Build.VERSION.SDK_INT >= 29) {
            systemGestureExclusionRects = listOf(Rect(0, 0, r - l, b - t))
        }
    }

    private fun computePad() {
        val m = 8f * d
        val aw = width - 2 * m
        val ah = height - 2 * m
        if (aw <= 0 || ah <= 0) return
        val pw: Float
        val ph: Float
        if (aw / ah > aspect) {
            ph = ah
            pw = ah * aspect
        } else {
            pw = aw
            ph = aw / aspect
        }
        val l = (width - pw) / 2f
        val t = (height - ph) / 2f
        pad.set(l, t, l + pw, t + ph)
    }

    override fun onDraw(c: Canvas) {
        c.drawRect(0f, 0f, width.toFloat(), height.toFloat(), bgPaint)
        val r = 14f * d
        c.drawRoundRect(pad, r, r, padPaint)
        val fr = frame
        if (showFrame && fr != null) c.drawBitmap(fr, null, pad, framePaint)
        c.drawRoundRect(pad, r, r, borderPaint)

        if (pointerId < 0 && !tailActive && !showFrame) {
            val lines = when {
                !connected -> listOf(
                    "Waiting for the laptop…", "",
                    "1. Plug in the USB cable",
                    "2. Turn on USB debugging (first time only)",
                    "3. Check the laptop side:  phonetablet status",
                )
                aimMode -> listOf(
                    "PRECISION MODE  ·  $aspectLabel", "",
                    "Move a finger to AIM: the cursor follows, no ink.",
                    "Hold INK with your other thumb to draw.",
                )
                else -> listOf("draw here  ·  $aspectLabel")
            }
            val lh = 20f * d
            var y = pad.centerY() - lh * (lines.size - 1) / 2f
            for (line in lines) {
                c.drawText(line, pad.centerX(), y, textPaint)
                y += lh
            }
        }

        if (hasMark && rememberLast && pointerId < 0) {
            val mx = pad.left + markNx * pad.width()
            val my = pad.top + markNy * pad.height()
            c.drawCircle(mx, my, snapRadius, markPaint)
            c.drawCircle(mx, my, 3f * d, markDotPaint)
        }

        if (touchX >= 0f) {
            if (aimMode) {
                c.drawLine(pad.left, touchY, pad.right, touchY, crossPaint)
                c.drawLine(touchX, pad.top, touchX, pad.bottom, crossPaint)
                c.drawCircle(touchX, touchY, 14f * d, ringPaint)
                if (inking) c.drawCircle(touchX, touchY, 6f * d, dotPaint)
            } else {
                // ring grows with the pressure being sent, so you can see what the app is doing
                c.drawCircle(touchX, touchY, (10f + 34f * shownP) * d, ringPaint)
            }
        }
    }

    // ------------------------------------------------------------------ touch

    override fun onTouchEvent(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                finishTailNow()
                pointerId = e.getPointerId(0)
                curSize = e.getSize(0)
                snapDx = 0f
                snapDy = 0f
                if (screenView) {
                    showFrame = false           // finger covers the pad: stop streaming, hide the picture
                    link.send("V 0\n")
                }
                lastNx = normX(e.getX(0))
                lastNy = normY(e.getY(0))
                touchX = e.getX(0)
                touchY = e.getY(0)
                if (hasMark && rememberLast) {
                    val mx = pad.left + markNx * pad.width()
                    val my = pad.top + markNy * pad.height()
                    if (Math.hypot((touchX - mx).toDouble(), (touchY - my).toDouble()) <= snapRadius) {
                        snapDx = markNx - lastNx    // keep this offset for the whole touch so nothing jumps later
                        snapDy = markNy - lastNy
                        lastNx = markNx
                        lastNy = markNy
                        touchX = mx
                        touchY = my
                    }
                }
                if (!aimMode || inkHeld) {
                    startInk(e.eventTime)
                } else {
                    link.send("H ${cx(lastNx)} ${cx(lastNy)}\n")
                }
                invalidate()
            }

            MotionEvent.ACTION_MOVE -> {
                val idx = e.findPointerIndex(pointerId)
                if (idx < 0) return true
                val sb = StringBuilder()
                for (h in 0 until e.historySize) {
                    sample(
                        sb, e.getHistoricalEventTime(h),
                        e.getHistoricalX(idx, h), e.getHistoricalY(idx, h), e.getHistoricalSize(idx, h),
                    )
                }
                sample(sb, e.eventTime, e.getX(idx), e.getY(idx), e.getSize(idx))
                link.send(sb.toString())
                touchX = e.getX(idx) + snapDx * pad.width()
                touchY = e.getY(idx) + snapDy * pad.height()
                invalidate()
            }

            MotionEvent.ACTION_POINTER_UP -> {
                if (e.getPointerId(e.actionIndex) == pointerId) endFinger(e.eventTime)
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (pointerId >= 0) endFinger(e.eventTime)
            }
        }
        return true
    }

    /** One position sample: a stroke point while inking, otherwise a hover (aim) point. */
    private fun sample(sb: StringBuilder, t: Long, x: Float, y: Float, size: Float) {
        val nx = (normX(x) + snapDx).coerceIn(0f, 1f)
        val ny = (normY(y) + snapDy).coerceIn(0f, 1f)
        lastNx = nx
        lastNy = ny
        curSize = size
        if (inking) {
            val p = engine.update(t, nx, ny, size, aspect)
            lastP = p
            shownP = p
            sb.append("M ").append(cx(nx)).append(' ').append(cx(ny)).append(' ').append(pr(p)).append('\n')
        } else {
            sb.append("H ").append(cx(nx)).append(' ').append(cx(ny)).append('\n')
        }
    }

    private fun startInk(time: Long) {
        finishTailNow()
        engine.begin(time, lastNx, lastNy, curSize)
        val p = engine.update(time, lastNx, lastNy, curSize, aspect)
        lastP = p
        shownP = p
        inking = true
        link.send("D ${cx(lastNx)} ${cx(lastNy)} ${pr(p)}\n")
    }

    /** End the stroke. allowTail = play the fading tail (only when the finger itself lifted). */
    private fun stopInk(allowTail: Boolean, time: Long = SystemClock.uptimeMillis()) {
        inking = false
        if (allowTail && !aimMode && engine.useTaper) {
            tailSteps = engine.taperOffsets(time, aspect)
            tailIndex = 0
            tailActive = true
            handler.post(tailRunnable)
        } else {
            link.send("U\n")
        }
    }

    private fun endFinger(time: Long) {
        pointerId = -1
        touchX = -1f
        if (screenView) link.send("V 1\n")     // finger lifted: show the screen again
        if (rememberLast) {
            hasMark = true
            markNx = lastNx
            markNy = lastNy
        }
        if (inking) stopInk(true, time)
        invalidate()
    }

    private val tailRunnable = object : Runnable {
        override fun run() {
            if (!tailActive) return
            if (tailIndex < tailSteps.size) {
                val (dx, dy, f) = tailSteps[tailIndex++]
                val nx = (lastNx + dx).coerceIn(0f, 1f)
                val ny = (lastNy + dy).coerceIn(0f, 1f)
                link.send("M ${cx(nx)} ${cx(ny)} ${pr(max(0.01f, lastP * f))}\n")
                handler.postDelayed(this, 16)
            } else {
                link.send("U\n")
                tailActive = false
                invalidate()
            }
        }
    }

    /** A new stroke started while the previous taper was still playing: lift the old pen first. */
    private fun finishTailNow() {
        if (tailActive) {
            handler.removeCallbacks(tailRunnable)
            link.send("U\n")
            tailActive = false
        }
    }

    // ------------------------------------------------------------------ helpers

    private fun normX(x: Float): Float =
        if (pad.width() <= 0f) 0f else ((x - pad.left) / pad.width()).coerceIn(0f, 1f)

    private fun normY(y: Float): Float =
        if (pad.height() <= 0f) 0f else ((y - pad.top) / pad.height()).coerceIn(0f, 1f)

    private fun cx(n: Float): Int = (n * COORD_MAX).roundToInt()

    private fun pr(p: Float): Int = (p * PRESSURE_MAX).roundToInt().coerceIn(1, PRESSURE_MAX)
}
