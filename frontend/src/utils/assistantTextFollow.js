/** Reveal the trailing text, stopping as soon as the first line reaches the top. */
export function textFollowTop({ scrollTop, scrollHeight, clientHeight }, firstTop, lastBottom, reopen = false) {
    const target = Math.min(firstTop, lastBottom - clientHeight, scrollHeight - clientHeight)
    if (reopen && firstTop < scrollTop) return Math.max(0, Math.min(firstTop, scrollHeight - clientHeight))
    return Math.max(scrollTop, target)
}
