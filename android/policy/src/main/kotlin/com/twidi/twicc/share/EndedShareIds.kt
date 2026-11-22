package com.twidi.twicc.share

/** Bounded set of ended share ids, oldest first. Re-adding an id makes it the newest. */
class EndedShareIds(private val capacity: Int = ENDED_SHARE_CAPACITY, initial: List<String> = emptyList()) {
    private val ids = LinkedHashSet<String>()

    init {
        require(capacity > 0) { "capacity must be positive" }
        initial.forEach(::add)
    }

    operator fun contains(id: String): Boolean = id in ids

    fun add(id: String) {
        ids.remove(id)
        ids.add(id)
        while (ids.size > capacity) ids.remove(ids.first())
    }

    fun toList(): List<String> = ids.toList()
}
