// The named maximum-height levels of a home module (design: docs/plans/2026-12-09-home-module-height-design.md).
//
// A level caps the module's body (below its title). The default level, `normal`, is never stored: a module
// with no `height` is at that level. The backend sanitizer (`src/twicc/homes.py`) keeps the stored names in
// step with this list.

/** Allowance for a module's title, on top of its cap, in a module's nominal height (rem). */
const TITLE_ALLOWANCE_REM = 1.5

export const DEFAULT_HEIGHT_LEVEL = 'normal'

/** The levels, from the smallest cap to the largest. `rem`: the cap. */
export const HEIGHT_LEVELS = [
    { name: 'compact', rem: 15 },
    { name: 'small', rem: 22 },
    { name: DEFAULT_HEIGHT_LEVEL, rem: 30 },
    { name: 'large', rem: 45 },
    { name: 'xlarge', rem: 60 },
]

const BY_NAME = new Map(HEIGHT_LEVELS.map((level) => [level.name, level]))

/** A stored level name: exactly one of the non-default names, else null. */
export function cleanHeight(value) {
    return typeof value === 'string' && value !== DEFAULT_HEIGHT_LEVEL && BY_NAME.has(value) ? value : null
}

/** The level a stored value stands for: its name, or the default level. */
export function effectiveHeightLevel(value) {
    return cleanHeight(value) ?? DEFAULT_HEIGHT_LEVEL
}

/** The cap (rem) of a stored level value. */
export function heightCapRem(value) {
    return BY_NAME.get(effectiveHeightLevel(value)).rem
}

/** The nominal height (rem) of a module of a type whose own value is `typeRem`, at a stored level value. */
export function nominalHeightRem(typeRem, value) {
    return Math.min(typeRem, heightCapRem(value) + TITLE_ALLOWANCE_REM)
}

/** i18n key of a level's label. */
export function heightLevelLabelKey(name) {
    return `home.edit.height.${name}`
}
