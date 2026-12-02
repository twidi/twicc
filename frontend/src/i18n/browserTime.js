// A backend label with a clock time (the next retry of a Codex model request)
// sends the server's `HH:MM` as `time` and the instant as `retry_at_ms`. Show
// the instant in the browser's time zone and locale instead.
export function withBrowserTime(message, locale, timeZone) {
    const at = message?.params?.retry_at_ms
    if (typeof at !== 'number') return message
    const time = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit', timeZone }).format(at)
    return { ...message, params: { ...message.params, time } }
}
