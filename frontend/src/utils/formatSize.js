const UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte']

/** A byte count as a short localized size ("12 kB", "3,2 Mo"). */
export function formatSize(bytes, locale) {
    let value = bytes
    let step = 0
    while (value >= 1024 && step < UNITS.length - 1) {
        value /= 1024
        step++
    }
    return new Intl.NumberFormat(locale, {
        style: 'unit', unit: UNITS[step], unitDisplay: 'short', maximumFractionDigits: step ? 1 : 0,
    }).format(value)
}
