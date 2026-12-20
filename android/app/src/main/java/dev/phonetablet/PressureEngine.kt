package dev.phonetablet

import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * The phone has no pressure sensor, so we build a believable pressure value (0..1) from
 * several independent signals that multiply together:
 *
 *  - level   : base pressure set with the volume keys or the slider (always on)
 *  - speed   : fast strokes get lighter, slow strokes heavier (like a real pen)
 *  - contact : finger contact area, auto-calibrated (only helps if the screen reports it)
 *  - ramp    : pressure eases in over the first ~140 ms of a stroke (soft starts)
 *  - taper   : on lift-off, a short fading tail is played (soft ends)
 */
class PressureEngine {
    @Volatile var level = 0.6f
    var useSpeed = true
    var useContact = false
    var useRamp = true
    var useTaper = true

    /** Precision mode: pressure is locked at 100%, all other modes ignored. */
    var fixedMax = false

    private var startTime = 0L
    private var lastTime = 0L
    private var lastX = 0f
    private var lastY = 0f
    private var speedEma = 0f
    private var sizeEma = 0f
    private var sizeMin = 1f
    private var sizeMax = 0f

    // smoothed velocity in pad units per millisecond (for the taper)
    private var velX = 0f
    private var velY = 0f

    fun begin(time: Long, nx: Float, ny: Float, size: Float) {
        startTime = time
        lastTime = time
        lastX = nx
        lastY = ny
        speedEma = 0f
        velX = 0f
        velY = 0f
        sizeEma = size
    }

    /** nx, ny in 0..1 inside the pad; padAspect = width / height. Returns pressure 0.02..1. */
    fun update(time: Long, nx: Float, ny: Float, size: Float, padAspect: Float): Float {
        val dt = time - lastTime
        if (dt > 0) {
            val dx = nx - lastX
            val dyNorm = ny - lastY
            val dyW = dyNorm / padAspect                     // y distance in pad-widths
            val v = hypot(dx, dyW) / dt * 1000f              // pad-widths per second
            speedEma += (v - speedEma) * 0.25f
            velX += (dx / dt - velX) * 0.4f
            velY += (dyNorm / dt - velY) * 0.4f
            lastTime = time
            lastX = nx
            lastY = ny
        }

        sizeEma += (size - sizeEma) * 0.3f
        sizeMax = max(sizeEma, sizeMax * 0.9995f)
        sizeMin = min(sizeEma, sizeMin + (sizeMax - sizeMin) * 0.0005f)

        var p = level
        if (useSpeed) {
            val t = ((speedEma - 0.15f) / (2.5f - 0.15f)).coerceIn(0f, 1f)
            p *= 1f - 0.7f * t
        }
        if (useContact) {
            val range = sizeMax - sizeMin
            if (range > 0.01f) {
                val n = ((sizeEma - sizeMin) / range).coerceIn(0f, 1f)
                p *= 0.35f + 0.65f * n
            }
        }
        if (useRamp) {
            val t = ((time - startTime) / 140f).coerceIn(0f, 1f)
            val s = t * t * (3f - 2f * t)                     // smoothstep
            p *= 0.3f + 0.7f * s
        }
        if (fixedMax) return 1f
        return p.coerceIn(0.02f, 1f)
    }

    /**
     * Fading tail played after the finger lifts: (dx, dy, pressureFactor) relative to the last
     * point. Moves a little further along the last motion (capped at 3% of the pad width) so the
     * stroke visibly tapers instead of just stamping on one spot.
     */
    fun taperOffsets(now: Long, padAspect: Float): List<Triple<Float, Float, Float>> {
        var tx = 0f
        var ty = 0f
        if (now - lastTime <= 40) {                           // finger was still moving when it lifted
            tx = velX * 40f
            ty = velY * 40f
            val distW = hypot(tx, ty / padAspect)
            if (distW > 0.03f) {
                val k = 0.03f / distW
                tx *= k
                ty *= k
            }
        }
        val cum = floatArrayOf(0.35f, 0.65f, 0.85f, 1f)
        val fac = floatArrayOf(0.7f, 0.45f, 0.22f, 0.08f)
        return List(4) { Triple(tx * cum[it], ty * cum[it], fac[it]) }
    }
}
