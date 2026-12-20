package dev.phonetablet

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.view.MotionEvent
import android.view.View
import kotlin.math.roundToInt

/** Vertical slider for the base pressure level (also driven by the volume keys). */
class LevelSlider(context: Context) : View(context) {
    companion object {
        const val MIN = 0.05f
    }

    var level = 0.6f
        set(v) {
            field = v.coerceIn(MIN, 1f)
            invalidate()
        }
    var onUserChange: ((Float) -> Unit)? = null

    private val d = resources.displayMetrics.density
    private val track = RectF()
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF202126.toInt() }
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF6AA9FF.toInt() }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFFDDDDDD.toInt()
        textSize = 13f * d
        textAlign = Paint.Align.CENTER
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        super.onLayout(changed, l, t, r, b)
        if (Build.VERSION.SDK_INT >= 29) {
            systemGestureExclusionRects = listOf(Rect(0, 0, r - l, b - t))
        }
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        val tw = 30f * d
        track.set(w / 2f - tw / 2, 34f * d, w / 2f + tw / 2, h - 14f * d)
    }

    override fun onDraw(c: Canvas) {
        val r = 10f * d
        c.drawRoundRect(track, r, r, trackPaint)
        val top = track.bottom - track.height() * level
        val fill = RectF(track.left, top, track.right, track.bottom)
        c.drawRoundRect(fill, r, r, fillPaint)
        c.drawText("${(level * 100).roundToInt()}%", width / 2f, 22f * d, textPaint)
    }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                val v = 1f - (e.y - track.top) / track.height()
                level = v
                onUserChange?.invoke(level)
            }
        }
        return true
    }
}
