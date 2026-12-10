import test from 'node:test'
import assert from 'node:assert/strict'
import { cleanHeight, DEFAULT_HEIGHT_LEVEL, effectiveHeightLevel, heightCapRem, HEIGHT_LEVELS, nominalHeightRem, WIDGET_HEIGHT_SCALE } from './heightLevels.js'
import { cloneModules } from './homeConfig.js'
import { getHomeModuleType, HOME_MODULE_TYPES } from './moduleRegistry.js'
import { moduleHeightKey } from './moduleHeightCache.js'

test('only the exact non-default level names are stored', () => {
    for (const name of ['compact', 'small', 'large', 'xlarge']) assert.equal(cleanHeight(name), name)
    for (const value of ['normal', 'Large', ' small', '', 3, null, undefined, {}]) assert.equal(cleanHeight(value), null)
})

test('a missing or invalid value stands for the default 30rem level', () => {
    assert.equal(effectiveHeightLevel(undefined), DEFAULT_HEIGHT_LEVEL)
    assert.equal(heightCapRem(undefined), 30)
    assert.deepEqual(HEIGHT_LEVELS.map((level) => level.rem), [15, 22, 30, 45, 60])
})

test('the nominal height is capped by the level, never raised', () => {
    assert.equal(nominalHeightRem(30, 'compact'), 16.5)
    assert.equal(nominalHeightRem(10, 'compact'), 10)
    assert.equal(nominalHeightRem(31.5, undefined), 31.5)
    assert.equal(nominalHeightRem(31.5, 'xlarge'), 31.5)
})

test('a widget has its own, smaller fixed heights, for the same level names', () => {
    const scale = getHomeModuleType('widget').heightScale
    assert.equal(scale, WIDGET_HEIGHT_SCALE)
    assert.deepEqual(HEIGHT_LEVELS.map((level) => heightCapRem(level.name, scale)), [6, 10, 15, 22, 30])
    assert.equal(heightCapRem(undefined, scale), 15)
    // The type's nominal height never lowers a level: the grid weight follows the fixed height.
    const placeholder = getHomeModuleType('widget').placeholderHeight
    assert.equal(nominalHeightRem(placeholder, 'xlarge', scale), 31.5)
    assert.equal(nominalHeightRem(placeholder, 'compact', scale), 7.5)
    // The other modules keep the shared scale.
    assert.equal(getHomeModuleType('timeline').heightScale, undefined)
})

test('modules keep a valid height and drop the others', () => {
    const modules = cloneModules([
        { key: 'a', type: 'timeline', height: 'small' },
        { key: 'b', type: 'timeline', height: 'normal' },
        { key: 'c', type: 'composer', height: 'large' },
        { key: 'd', type: 'timeline', height: 'huge' },
    ])
    assert.deepEqual(modules.map((module) => module.height), ['small', undefined, 'large', undefined])
})

test('the types that take a height are all the types but the four excluded ones', () => {
    const without = HOME_MODULE_TYPES.filter((entry) => !entry.height).map((entry) => entry.type).sort()
    assert.deepEqual(without, ['composer', 'quotaDetails', 'quotas', 'statistics'])
})

test('the remembered height key has no level suffix for the default level', () => {
    assert.equal(moduleHeightKey('h', 'recent', 1, 3), 'h|recent|1|3')
    assert.equal(moduleHeightKey('h', 'recent', 1, 3, 'small'), 'h|recent|1|3|small')
})
