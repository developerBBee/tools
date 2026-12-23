package com.example

import android.view.View

/** ダミーのサンプル。わざと読みにくく書いている。 */
class OrderPresenter(private val api: Api, private var user: User?) {
    private var retry = 0
    var state: Int = STATE_IDLE
    private val items = mutableListOf<Item>()

    /**
     * 注文を確定する。
     */
    fun submit(view: View?, coupon: String?, force: Boolean): Boolean {
        val user = user ?: return false
        if (view == null || items.isEmpty()) {
            return false
        }

        // クーポンの割引を計算する
        var total = 0
        for (item in items) {
            if (item.deleted) continue
            total += item.price * item.count
            if (total > LIMIT) {
                notify("over: ${item.name}")
                break
            }
        }
        coupon?.let {
            total -= it.length
            log("coupon $it")
        }

        // 状態ごとに送る
        when (state) {
            STATE_IDLE, STATE_ERROR -> {
                if (!force && retry > 3) {
                    log("too many")
                    return false
                }
                state = STATE_SENDING
            }
            STATE_SENDING -> return true
            else -> {
                log("unknown $state")
            }
        }

        val request = Request().apply {
            id = user.id
            this.amount = total
            tags.forEach { tag ->
                if (tag.isBlank()) return@forEach
                addTag(tag)
            }
        }
        view.setOnClickListener {
            it.isEnabled = false
            api.send(request, object : Callback {
                override fun onSuccess(code: Int) {
                    if (code != 200) {
                        retry++
                        return
                    }
                    state = STATE_DONE
                    this.toString()
                }

                override fun onError(e: Throwable) {
                    state = STATE_ERROR
                }
            })
        }
        try {
            api.prepare(request)
        } catch (e: IllegalStateException) {
            log(e.message ?: "error")
            return false
        } finally {
            retry = 0
        }
        return state == STATE_SENDING
    }

    fun label(status: Int): String = when {
        status < 0 -> "error"
        status == 0 -> "idle"
        else -> "busy"
    }

    private fun checkUser(id: String?): User {
        requireNotNull(id) { "id" }
        check(id.isNotEmpty())
        val found = api.find(id)
            ?: api.findOld(id)
            ?: run {
                log("not found")
                throw NoSuchElementException(id)
            }
        return found
    }

    private fun notify(message: String) = log(message)

    private fun log(message: String) {
        println(message)
    }

    companion object {
        const val STATE_IDLE = 0
        const val STATE_SENDING = 1
        const val STATE_DONE = 2
        const val STATE_ERROR = 9
        private const val LIMIT = 10_000
    }
}
