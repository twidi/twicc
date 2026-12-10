import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { isModuleEntranceEnd, isModuleMoveEnd, isWidgetFileMissing, MODULE_CONTENT_CLASS, MODULE_ENTRANCE_ANIMATION, showsWidgetFrame } from './widgetModule.js'
import { HOME_MODULE_TYPES, takesModuleProp } from './moduleRegistry.js'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const element = (...classes) => ({ classList: { contains: name => classes.includes(name) } })

test('only the entrance of a module host bumps the frames, not a card cascade inside it', () => {
    const content = element(MODULE_CONTENT_CLASS)
    assert.equal(isModuleEntranceEnd({ animationName: MODULE_ENTRANCE_ANIMATION, target: content }), true)
    assert.equal(isModuleEntranceEnd({ animationName: MODULE_ENTRANCE_ANIMATION, target: element('home-card-entering') }), false)
    assert.equal(isModuleEntranceEnd({ animationName: 'home-module-skeleton-in', target: content }), false)
    assert.equal(isModuleEntranceEnd({ animationName: MODULE_ENTRANCE_ANIMATION, target: {} }), false, 'a target without classList')
})

test('only the module\'s own transform transition is a move', () => {
    const module = {}
    assert.equal(isModuleMoveEnd({ target: module, currentTarget: module, propertyName: 'transform' }), true)
    assert.equal(isModuleMoveEnd({ target: {}, currentTarget: module, propertyName: 'transform' }), false, 'bubbled from a child')
    assert.equal(isModuleMoveEnd({ target: module, currentTarget: module, propertyName: 'opacity' }), false)
})

test('the filters match the grid wiring, the host markup and its entrance animation', () => {
    const grid = read('../components/home/HomeModuleGrid.vue')
    assert.match(grid, /@animationend="onModuleAnimationEnd"/)
    assert.match(grid, /@transitionend="onModuleTransitionEnd"/)
    assert.match(grid, /function onModuleAnimationEnd\(event\) \{[^}]*if \(isModuleEntranceEnd\(event\)\) bumpFrames\(\)/)
    assert.match(grid, /function onModuleTransitionEnd\(event\) \{[^}]*if \(isModuleMoveEnd\(event\)\) bumpFrames\(\)/)
    const host = read('../components/home/HomeModuleHost.vue')
    assert.match(host, new RegExp(`class="${MODULE_CONTENT_CLASS}"`))
    assert.match(host, new RegExp(`\\.is-entering > \\.${MODULE_CONTENT_CLASS} \\{\\s*animation: ${MODULE_ENTRANCE_ANIMATION} `))
})

test('only the widget type receives the stored module, and both the grid and the host follow it', () => {
    assert.deepEqual(HOME_MODULE_TYPES.filter(entry => takesModuleProp(entry.type)).map(entry => entry.type), ['widget'])
    assert.equal(takesModuleProp('unknown'), false)
    const grid = read('../components/home/HomeModuleGrid.vue')
    assert.match(grid, /:module="takesModuleProp\(module\.type\) \? module : null"/)
    const host = read('../components/home/HomeModuleHost.vue')
    assert.match(host, /const takesModule = takesModuleProp\(props\.type\)/)
    assert.match(host, /const componentProps = computed\(\(\) => \(takesModule \? \{ module: props\.module \} : null\)\)/)
    assert.match(host, /v-bind="componentProps"/)
})

test('a widget file is missing only once its bookmark\'s discovery says so', () => {
    const found = { path: 'twicc_widget.html' }
    assert.equal(isWidgetFileMissing({ known: true, discovered: null }), true)
    assert.equal(isWidgetFileMissing({ known: true, discovered: found }), false)
    assert.equal(isWidgetFileMissing({ known: false, discovered: null }), false, 'not discovered yet')
})

test('the frame loads for a discovered widget, or when the discovery failed with nothing known', () => {
    const found = { path: 'twicc_widget.html' }
    assert.equal(showsWidgetFrame({ known: true, discovered: found, discoveryFailed: false }), true)
    assert.equal(showsWidgetFrame({ known: false, discovered: null, discoveryFailed: false }), false, 'waits for the discovery')
    assert.equal(showsWidgetFrame({ known: false, discovered: null, discoveryFailed: true }), true, 'a failed discovery loads anyway')
    assert.equal(showsWidgetFrame({ known: true, discovered: null, discoveryFailed: true }), false, 'a known missing file: no frame on a 404')
    const module = read('../components/home/modules/ArtifactWidgetModule.vue')
    assert.match(module, /const missing = computed\(\(\) => isWidgetFileMissing\(\{ known: known\.value, discovered: discovered\.value \}\)\)/)
    assert.match(module, /const showFrame = computed\(\(\) => showsWidgetFrame\(\{/)
})
