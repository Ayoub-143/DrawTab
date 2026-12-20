package dev.phonetablet

import java.io.IOException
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
                val reader = s.getInputStream().bufferedReader(Charsets.US_ASCII)
                val hello = reader.readLine() ?: throw IOException("closed")
                handleLine(hello)
                s.soTimeout = 0
                queue.clear()
                setConnected(true)

                val readerThread = Thread {
                    try {
                        while (true) {
                            val line = reader.readLine() ?: break
                            handleLine(line)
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

    private fun handleLine(line: String) {
        val p = line.trim().split(' ')
        if (p.size >= 3 && p[0] == "A") {
            val w = p[1].toIntOrNull()
            val h = p[2].toIntOrNull()
            if (w != null && h != null) onAspect(w, h)
        }
    }
}
