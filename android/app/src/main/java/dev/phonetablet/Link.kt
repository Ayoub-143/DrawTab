package dev.phonetablet

import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.IOException
import java.util.zip.InflaterInputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Connects to 127.0.0.1:port on the phone. `adb reverse` forwards that to the laptop daemon over USB.
 * We only count as "connected" once the daemon has said hello, because adb accepts the TCP
 * connection even when nothing is listening on the laptop.
 */
class Link(
    private val port: Int,
    private val onStatus: (Boolean) -> Unit,
    private val onAspect: (Int, Int) -> Unit,
    private val onFrame: (Int, Int, IntArray) -> Unit = { _, _, _ -> },
) {
    private val queue = LinkedBlockingQueue<String>(4096)

    @Volatile private var running = false
    @Volatile private var sock: Socket? = null
    @Volatile var connected = false
        private set
    private var worker: Thread? = null

    @Synchronized
    fun start() {
        if (running) return
        running = true
        worker = Thread({ loop() }, "link").also {
            it.isDaemon = true
            it.start()
        }
    }

    @Synchronized
    fun stop() {
        running = false
        try { sock?.close() } catch (ignored: IOException) {}
        worker?.interrupt()
        worker = null
        setConnected(false)
    }

    /** Queue one or more newline-terminated protocol lines. Dropped while disconnected. */
    fun send(lines: String) {
        if (connected) queue.offer(lines)
    }

    private fun setConnected(v: Boolean) {
        if (connected != v) {
            connected = v
            onStatus(v)
        }
    }

    private fun loop() {
        while (running) {
            val s = Socket()
            sock = s
            try {
                s.tcpNoDelay = true
                s.connect(InetSocketAddress("127.0.0.1", port), 1000)
                s.soTimeout = 1500
                val input = DataInputStream(BufferedInputStream(s.getInputStream(), 64 * 1024))
                val hello = readAsciiLine(input) ?: throw IOException("closed")
                handleLine(hello, input)
                s.soTimeout = 0
                queue.clear()
                setConnected(true)

                val readerThread = Thread {
                    try {
                        while (true) {
                            val line = readAsciiLine(input) ?: break
                            handleLine(line, input)
                        }
                    } catch (ignored: IOException) {
                    }
                    try { s.close() } catch (ignored: IOException) {}
                }
                readerThread.isDaemon = true
                readerThread.start()

                val out = s.getOutputStream()
                while (running && !s.isClosed) {
                    val first = queue.poll(300, TimeUnit.MILLISECONDS) ?: continue
                    val sb = StringBuilder(first)
                    while (true) {
                        sb.append(queue.poll() ?: break)
                    }
                    out.write(sb.toString().toByteArray(Charsets.US_ASCII))
                    out.flush()
                }
            } catch (ignored: IOException) {
            } catch (ignored: InterruptedException) {
            } finally {
                setConnected(false)
                try { s.close() } catch (ignored: IOException) {}
            }
            if (running) {
                try { Thread.sleep(700) } catch (ignored: InterruptedException) {}
            }
        }
    }

    /** Reads bytes up to '\n' (the stream also carries binary frames, so no char reader). */
    private fun readAsciiLine(input: DataInputStream): String? {
        val buf = ByteArrayOutputStream(32)
        while (true) {
            val b = input.read()
            if (b < 0) return if (buf.size() == 0) null else buf.toString("US-ASCII")
            if (b == '\n'.code) return buf.toString("US-ASCII")
            if (buf.size() > 200) throw IOException("line too long")
            buf.write(b)
        }
    }

    private fun handleLine(line: String, input: DataInputStream) {
        val p = line.trim().split(' ')
        if (p.size >= 3 && p[0] == "A") {
            val w = p[1].toIntOrNull()
            val h = p[2].toIntOrNull()
            if (w != null && h != null) onAspect(w, h)
        } else if (p.size >= 4 && p[0] == "F") {
            // screen frame: F w h n, then n bytes of zlib-compressed RGB
            val w = p[1].toIntOrNull() ?: throw IOException("bad frame")
            val h = p[2].toIntOrNull() ?: throw IOException("bad frame")
            val n = p[3].toIntOrNull() ?: throw IOException("bad frame")
            if (w !in 1..4096 || h !in 1..4096 || n !in 1..(16 * 1024 * 1024)) throw IOException("bad frame size")
            val packed = ByteArray(n)
            input.readFully(packed)
            val rgb = ByteArray(w * h * 3)
            DataInputStream(InflaterInputStream(packed.inputStream())).readFully(rgb)
            val px = IntArray(w * h)
            var j = 0
            for (i in px.indices) {
                val r = rgb[j].toInt() and 0xFF
                val g = rgb[j + 1].toInt() and 0xFF
                val b = rgb[j + 2].toInt() and 0xFF
                px[i] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
                j += 3
            }
            onFrame(w, h, px)
        }
    }
}
