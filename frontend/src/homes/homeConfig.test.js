import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
    cleanMaxColumns,
    cloneModules,
    copyName,
    dropDanglingWidgets,
    emptyHomesConfig,
    generateCustomHomeId,
    listHomes,
    MAX_MODULES_PER_HOME,
    newModuleKey,
    normalizeHomesConfig,
    resolveDefaultHomeId,
    visibleHomes,
    artifactDataDirLabel,
    widgetFallbackName,
} from './homeConfig.js'
import { cleanColumn, FULL_SPAN } from './masonry.js'
import { ARTIFACTS_BOARD_HOME_ID, COMPLETE_HOME_ID, CUSTOM_HOME_ID_PREFIX, DEFAULT_HOME_ID, OFFICIAL_HOMES } from './officialHomes.js'
import { HOME_MODULE_TYPES, getHomeModuleType, homeModuleLabelKey } from './moduleRegistry.js'

const translate = (key) => `t:${key}`
const custom = (id, extra = {}) => ({ id, name: id.toUpperCase(), maxColumns: 6, modules: [], ...extra })

test('normalize keeps a valid configuration and drops bad entries', () => {
    assert.deepEqual(normalizeHomesConfig(null), emptyHomesConfig())
    const config = normalizeHomesConfig({
        homes: [
            { id: 'custom-a', name: ' A ', maxColumns: 3, modules: [{ key: 'p', type: 'projects', span: 'full' }, { key: 'p', type: 'timeline' }] },
            { id: 'custom-a', name: 'Duplicate' },
            { id: '', name: 'No id' },
            { id: 'custom-b', name: 'B', maxColumns: 9, modules: [{ key: 'x', type: 'x', span: 9 }, 'bad'] },
        ],
        defaultHomeId: 4,
        hiddenHomeIds: ['complete', 'complete', ''],
        order: 'bad',
    })
    assert.deepEqual(config, {
        homes: [
            { id: 'custom-a', name: 'A', maxColumns: 3, modules: [{ key: 'p', type: 'projects', span: 'full' }] },
            { id: 'custom-b', name: 'B', maxColumns: 6, modules: [{ key: 'x', type: 'x', span: 1 }] },
        ],
        defaultHomeId: null,
        hiddenHomeIds: ['complete'],
        order: [],
    })
})

test('the list puts the ordered ids first, then official homes, then custom homes', () => {
    const config = normalizeHomesConfig({ homes: [custom('custom-a'), custom('custom-b')], order: ['custom-b', 'gone', COMPLETE_HOME_ID] })
    const homes = listHomes(config, translate)
    const officialRest = OFFICIAL_HOMES.map((home) => home.id).filter((id) => id !== COMPLETE_HOME_ID)
    assert.deepEqual(homes.map((home) => home.id), ['custom-b', COMPLETE_HOME_ID, ...officialRest, 'custom-a'])
    const classic = homes.find((home) => home.id === DEFAULT_HOME_ID)
    assert.equal(classic.official, true)
    assert.equal(classic.name, `t:${OFFICIAL_HOMES[0].nameKey}`)
    assert.equal(homes.find((home) => home.id === 'custom-a').official, false)
})

test('the default home is the chosen visible one, else the first visible home', () => {
    let config = normalizeHomesConfig({ homes: [custom('custom-a')], defaultHomeId: 'custom-a' })
    assert.equal(resolveDefaultHomeId(config, listHomes(config, translate)), 'custom-a')

    config = normalizeHomesConfig({ homes: [custom('custom-a')], defaultHomeId: 'custom-gone' })
    assert.equal(resolveDefaultHomeId(config, listHomes(config, translate)), DEFAULT_HOME_ID)

    config = normalizeHomesConfig({ homes: [custom('custom-a')], hiddenHomeIds: [DEFAULT_HOME_ID], order: ['custom-a'] })
    assert.equal(resolveDefaultHomeId(config, listHomes(config, translate)), 'custom-a')
})

test('the switcher is never empty', () => {
    const ids = OFFICIAL_HOMES.map((home) => home.id)
    const config = normalizeHomesConfig({ hiddenHomeIds: ids })
    const homes = listHomes(config, translate)
    const defaultId = resolveDefaultHomeId(config, homes)
    assert.deepEqual(visibleHomes(homes, defaultId).map((home) => home.id), [DEFAULT_HOME_ID])
})

test('custom home ids are prefixed, slugged and unique', () => {
    assert.equal(generateCustomHomeId('My Home', []), `${CUSTOM_HOME_ID_PREFIX}my-home`)
    assert.equal(generateCustomHomeId('Écran  principal!', []), `${CUSTOM_HOME_ID_PREFIX}ecran-principal`)
    assert.equal(generateCustomHomeId('!!!', []), `${CUSTOM_HOME_ID_PREFIX}home`)
    assert.equal(generateCustomHomeId('x', ['custom-x', 'custom-x-2']), 'custom-x-3')
    for (const home of OFFICIAL_HOMES) assert.ok(!home.id.startsWith(CUSTOM_HOME_ID_PREFIX), home.id)
})

test('module keys and copy names are unique', () => {
    assert.equal(newModuleKey('projects', []), 'projects')
    assert.equal(newModuleKey('projects', ['projects', 'projects-2']), 'projects-3')
    const format = (name, number) => (number === 1 ? `${name} (copy)` : `${name} (copy ${number})`)
    assert.equal(copyName('Home', ['Home'], format), 'Home (copy)')
    assert.equal(copyName('Home', ['Home', 'home (COPY)'], format), 'Home (copy 2)')
})

test('a module column is kept when valid and dropped otherwise', () => {
    const modules = cloneModules([
        { key: 'a', type: 't', column: { index: 2, of: 4 } },
        { key: 'b', type: 't', column: { index: 4, of: 4 } },
        { key: 'c', type: 't', column: '1/3' },
        { key: 'd', type: 't' },
    ])
    assert.deepEqual(modules, [
        { key: 'a', type: 't', span: 1, column: { index: 2, of: 4 } },
        { key: 'b', type: 't', span: 1 },
        { key: 'c', type: 't', span: 1 },
        { key: 'd', type: 't', span: 1 },
    ])
})

test('a column limit is kept when valid, else there is no limit', () => {
    assert.deepEqual([3, 1, 6, 0, 7, 2.5, '3', null, undefined].map(cleanMaxColumns), [3, 1, 6, 6, 6, 6, 6, 6, 6])
})

test('cloneModules returns independent entries', () => {
    const source = [{ key: 'a', type: 'projects', span: 2 }]
    const copy = cloneModules(source)
    copy[0].span = 3
    assert.equal(source[0].span, 2)
})

test('official homes only use known module types, with unique keys', () => {
    for (const home of OFFICIAL_HOMES) {
        const keys = home.modules.map((module) => module.key)
        assert.equal(new Set(keys).size, keys.length, home.id)
        for (const module of home.modules) assert.ok(getHomeModuleType(module.type), `${home.id}: ${module.type}`)
    }
})

test('official homes have a valid column limit', () => {
    for (const home of OFFICIAL_HOMES) assert.equal(cleanMaxColumns(home.maxColumns), home.maxColumns, home.id)
})

test('the default home gives every module its column, on a grid of its column limit', () => {
    const home = OFFICIAL_HOMES.find((entry) => entry.id === DEFAULT_HOME_ID)
    for (const module of home.modules) {
        assert.deepEqual(cleanColumn(module.column), module.column, module.key)
        assert.equal(module.column.of, home.maxColumns, module.key)
    }
    // Column by column: the list order is the order on one column (a phone).
    const starts = home.modules.filter((module) => module.span !== FULL_SPAN).map((module) => module.column.index)
    assert.deepEqual(starts, [...starts].sort((a, b) => a - b))
})

test('the complete home shows every module type but widget once, each with its column', () => {
    const home = OFFICIAL_HOMES.find((entry) => entry.id === COMPLETE_HOME_ID)
    // A widget needs a target the code cannot know: the complete home never holds one.
    const types = HOME_MODULE_TYPES.map((entry) => entry.type).filter((type) => type !== 'widget')
    assert.deepEqual(home.modules.map((module) => module.type).sort(), types.sort())
    for (const module of home.modules) {
        assert.deepEqual(cleanColumn(module.column), module.column, module.key)
        assert.ok(module.column.of <= home.maxColumns, module.key)
    }
})

test('every module type and official home has its message in the English catalog', () => {
    const catalog = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
    for (const entry of HOME_MODULE_TYPES) {
        assert.ok(catalog[homeModuleLabelKey(entry.type)], entry.type)
        assert.ok(entry.spans.includes(entry.defaultSpan), entry.type)
    }
    for (const home of OFFICIAL_HOMES) assert.ok(catalog[home.nameKey], home.id)
})

test('widget modules keep a valid target, once per home', () => {
    const w = (key, bookmarkId, path) => ({ key, type: 'widget', span: 1, widget: { bookmarkId, path } })
    const config = normalizeHomesConfig({ homes: [{ id: 'custom-a', name: 'A', modules: [
        w('a', 1, 'twicc_widget.html'), w('b', 1, 'twicc_widget.html'), w('c', 0, 'twicc_widget.html'),
        w('d', 2, 'twicc_widgets/x/y.html'), { key: 'e', type: 'widget', span: 1 }, w('f', 2, 'twicc_widgets/s.html'),
    ] }] })
    assert.deepEqual(config.homes[0].modules.map((m) => m.key), ['a', 'f'])
    assert.deepEqual(config.homes[0].modules[1].widget, { bookmarkId: 2, path: 'twicc_widgets/s.html' })
})

test('the artifacts board is never listed as a home', () => {
    const config = normalizeHomesConfig({ homes: [{ id: ARTIFACTS_BOARD_HOME_ID, name: 'Artifacts', modules: [] }] })
    assert.equal(listHomes(config, (k) => k).some((home) => home.id === ARTIFACTS_BOARD_HOME_ID), false)
})

test('dangling widgets are dropped only with a known bookmark set', () => {
    const modules = [{ key: 'a', type: 'widget', span: 1, widget: { bookmarkId: 1, path: 'twicc_widget.html' } },
        { key: 't', type: 'timeline', span: 1 }]
    assert.equal(dropDanglingWidgets(modules, null), modules)
    assert.equal(dropDanglingWidgets(modules, undefined), modules)
    assert.deepEqual(dropDanglingWidgets(modules, new Set(['2'])).map((m) => m.key), ['t'])
    assert.deepEqual(dropDanglingWidgets(modules, new Set(['1'])).map((m) => m.key), ['a', 't'])
})

test('widget targets follow the backend rules, and a dropped repeat does not reserve its key', () => {
    const w = (key, bookmarkId, path) => ({ key, type: 'widget', span: 1, widget: { bookmarkId, path } })
    const invalid = [
        w('a', 1, 'twicc_widgets/a\\b.html'), w('b', 1, 'twicc_widgets/a..b.html'), w('c', 1, 'twicc_widgets/a.HTML'),
        w('d', 1, 'twicc_widgets/.html'), w('e', true, 'twicc_widget.html'), w('f', 1.5, 'twicc_widget.html'),
    ]
    assert.deepEqual(cloneModules(invalid), [])
    const modules = cloneModules([w('a', 1, 'twicc_widget.html'), w('b', 1, 'twicc_widget.html'), w('b', 2, 'twicc_widgets/y.html')])
    assert.deepEqual(modules.map((m) => [m.key, m.widget.bookmarkId]), [['a', 1], ['b', 2]])
})

test('the artifacts board is never a visible home nor the default home', () => {
    const board = { id: ARTIFACTS_BOARD_HOME_ID, name: 'Artifacts', hidden: false }
    const homes = [board, ...listHomes(emptyHomesConfig(), translate)]
    assert.equal(visibleHomes(homes, ARTIFACTS_BOARD_HOME_ID).some((home) => home.id === ARTIFACTS_BOARD_HOME_ID), false)
    const config = { ...emptyHomesConfig(), defaultHomeId: ARTIFACTS_BOARD_HOME_ID }
    assert.equal(resolveDefaultHomeId(config, homes), homes[1].id)
})

test('a home keeps its first MAX_MODULES_PER_HOME valid modules, like the backend', () => {
    assert.equal(MAX_MODULES_PER_HOME, 100)
    const w = (index) => ({ key: `w${index}`, type: 'widget', span: 1, widget: { bookmarkId: index + 1, path: 'twicc_widget.html' } })
    // Dropped entries (invalid, repeated key) do not count toward the limit.
    const raw = [{ key: 'bad' }, w(0), w(0), ...Array.from({ length: 105 }, (_, index) => w(index + 1))]
    const modules = cloneModules(raw)
    assert.equal(modules.length, MAX_MODULES_PER_HOME)
    assert.equal(modules[0].key, 'w0')
    assert.equal(modules.at(-1).key, `w${MAX_MODULES_PER_HOME - 1}`)
})

test('an undiscovered widget is named after its file, or its bookmark for twicc_widget.html', () => {
    assert.equal(widgetFallbackName('twicc_widgets/sales.html'), 'sales')
    assert.equal(widgetFallbackName('twicc_widgets/a b.html', 'Report'), 'a b')
    assert.equal(widgetFallbackName('twicc_widget.html', 'Report'), 'Report')
    // The bookmark not known (yet): its file name.
    assert.equal(widgetFallbackName('twicc_widget.html', null), 'twicc_widget')
    assert.equal(widgetFallbackName('twicc_widget.html', ''), 'twicc_widget')
})

test('the data-write prompt names the data/ folder of the page; a widget uses its artifact\'s folder', () => {
    assert.equal(artifactDataDirLabel('reports/sales.html'), 'reports/data/')
    assert.equal(artifactDataDirLabel('index.html'), 'data/')
    assert.equal(artifactDataDirLabel(''), 'data/')
    assert.equal(artifactDataDirLabel(null), 'data/')
    // A widget in twicc_widgets/ shares the data/ of its artifact (the server's own rule).
    assert.equal(artifactDataDirLabel('reports/twicc_widgets/kpi.html'), 'reports/data/')
    assert.equal(artifactDataDirLabel('twicc_widgets/kpi.html'), 'data/')
    assert.equal(artifactDataDirLabel('/abs/dir/twicc_widgets/kpi.html'), '/abs/dir/data/')
    assert.equal(artifactDataDirLabel('reports/twicc_widget.html'), 'reports/data/')
    // Only a folder named exactly twicc_widgets.
    assert.equal(artifactDataDirLabel('my_twicc_widgets/kpi.html'), 'my_twicc_widgets/data/')
    assert.match(readFileSync(new URL('../components/files/FilePane.vue', import.meta.url), 'utf8'),
        /getDataDirLabel: \(\) => artifactDataDirLabel\(props\.filePath\)/)
})

test('a repeated widget is dropped before its column and height are cleaned', () => {
    const reads = []
    const tracked = (key) => ({
        key, type: 'widget', span: 1, widget: { bookmarkId: 1, path: 'twicc_widget.html' },
        get column() { reads.push([key, 'column']); return null },
        get height() { reads.push([key, 'height']); return null },
    })
    const modules = cloneModules([tracked('a'), tracked('b')])
    assert.deepEqual(modules.map((module) => module.key), ['a'])
    assert.deepEqual(reads, [['a', 'column'], ['a', 'height']], 'no work on the dropped repeat')
})
