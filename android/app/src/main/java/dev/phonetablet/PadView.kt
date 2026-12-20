package dev.phonetablet

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.MotionEvent
import android.view.View
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * The drawing surface. Only the first finger draws; extra fingers are ignored (cheap palm rejection).
 * The active pad is letterboxed to the laptop screen's aspect ratio so strokes aren't stretched.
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

    private var pointerId = -1
    private var lastP = 0.5f
    private var lastNx = 0f
    private var lastNy = 0f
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

    fun setConnected(c: Boolean) {
        connected = c
        invalidate()
    }

    fun setAspect(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        aspect = w.toFloat() / h
        aspectLabel = "$w:$h"
        computePad()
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
        c.drawRoundRect(pad, r, r, borderPaint)
        if (pointerId < 0 && !tailActive) {
            val lines = if (connected) {
                listOf("draw here  ·  $aspectLabel")
            } else {
                listOf(
                    "Waiting for the laptop…", "",
                    "1. Plug in the USB cable",
                    "2. Turn on USB debugging (first time only)",
                    "3. Check the laptop side:  phonetablet status",
                )
            }
            val lh = 20f * d
            var y = pad.centerY() - lh * (lines.size - 1) / 2f
            for (line in lines) {
                c.drawText(line, pad.centerX(), y, textPaint)
                y += lh
            }
        }
        if (touchX >= 0f) {
            // ring grows with the pressure being sent, so you can see what the app is doing
            c.drawCircle(touchX, touchY, (10f + 34f * shownP) * d, ringPaint)
        }
    }

    // ------------------------------------------------------------------ touch

    override fun onTouchEvent(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                finishTailNow()
                pointerId = e.getPointerId(0)
                val nx = normX(e.getX(0))
                val ny = normY(e.getY(0))
                engine.begin(e.eventTime, nx, ny, e.getSize(0))
                val p = engine.update(e.eventTime, nx, ny, e.getSize(0), aspect)
                lastP = p
                lastNx = nx
                lastNy = ny
                shownP = p
                touchX = e.getX(0)
                touchY = e.getY(0)
                link.send("D ${cx(nx)} ${cx(ny)} ${pr(p)}\n")
                invalidate()
            }

            MotionEvent.ACTION_MOVE -> {
                val idx = e.findPointerIndex(pointerId)
                if (idx < 0) return true
                val sb = StringBuilder()
                for (h in 0 until e.historySize) {
                    appendMove(
                        sb, e.getHistoricalEventTime(h),
                        e.getHistoricalX(idx, h), e.getHistoricalY(idx, h), e.getHistoricalSize(idx, h),
                    )
                }
                appendMove(sb, e.eventTime, e.getX(idx), e.getY(idx), e.getSize(idx))
                link.send(sb.toString())
                touchX = e.getX(idx)
                touchY = e.getY(idx)
                invalidate()
            }

            MotionEvent.ACTION_POINTER_UP -> {
                if (e.getPointerId(e.actionIndex) == pointerId) endStroke(e.eventTime)
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (pointerId >= 0) endStroke(e.eventTime)
            }
        }
        return true
    }

    private fun appendMove(sb: StringBuilder, t: Long, x: Float, y: Float, size: Float) {
        val nx = normX(x)
        val ny = normY(y)
        val p = engine.update(t, nx, ny, size, aspect)
        lastP = p
        lastNx = nx
        lastNy = ny
        shownP = p
        sb.append("M ").append(cx(nx)).append(' ').append(cx(ny)).append(' ').append(pr(p)).append('\n')
    }

    private fun endStroke(time: Long) {
        pointerId = -1
        touchX = -1f
        if (engine.useTaper) {
            tailSteps = engine.taperOffsets(time, aspect)
            tailIndex = 0
            tailActive = true
            handler.post(tailRunnable)
        } else {
            link.send("U\n")
        }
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
