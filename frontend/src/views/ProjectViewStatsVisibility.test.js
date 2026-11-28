// frontend/src/views/ProjectViewStatsVisibility.test.js
//
// A project page counts as a displayed weekly reader only while its detail
// panel is active and visible (design 2026-11-28-statistics-refresh-traffic §6):
// `ProjectView` hides the panel with `v-show` in artifacts mode and passes
// `:visible="!isArtifactsMode"`; `active` keeps its meaning.

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ref, computed, watch, nextTick } from 'vue'
import { parse } from '@vue/compiler-sfc'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const elements = node => node.children?.filter(child => child.type === 1) ?? []
function findTag(node, tag) {
    if (node.tag === tag) return node
    for (const child of elements(node)) {
        const found = findTag(child, tag)
        if (found) return found
    }
    return null
}
const attrs = node => Object.fromEntries(node.props.map(prop => prop.type === 6
    ? [prop.name, prop.value?.content ?? ''] : [prop.rawName, prop.exp?.content ?? '']))

test('ProjectView passes :visible="!isArtifactsMode" and keeps :active="!sessionId"', () => {
    const { descriptor } = parse(read('./ProjectView.vue'), { filename: 'ProjectView.vue' })
    const panel = findTag(descriptor.template.ast, 'ProjectDetailPanel')
    assert.ok(panel, 'ProjectDetailPanel is in the template')
    const props = attrs(panel)
    assert.equal(props[':visible'], '!isArtifactsMode')
    assert.equal(props[':active'], '!sessionId')
})

const panelScript = read('../components/project/ProjectDetailPanel.vue')
    .split('<script setup>')[1].split('</script>')[0]

test('ProjectDetailPanel declares a visible prop that defaults to true', () => {
    const props = panelScript.slice(panelScript.indexOf('defineProps({'), panelScript.indexOf('\n})', panelScript.indexOf('defineProps({')))
    assert.match(props, /visible:\s*\{\s*type:\s*Boolean,\s*default:\s*true,?\s*\}/)
})

function weeklyReaderBlock() {
    const start = panelScript.indexOf('let unregisterWeeklyReader = null')
    assert.notEqual(start, -1, 'weekly reader block not found')
    const marker = 'onBeforeUnmount(() => setWeeklyReader(false))'
    const end = panelScript.indexOf(marker, start)
    assert.notEqual(end, -1, 'the panel unregisters on unmount')
    return panelScript.slice(start, end + marker.length)
}

function mountBlock({ active = true, visible = true } = {}) {
    const calls = []
    const dataStore = {
        registerWeeklyReader() {
            calls.push('register')
            return () => calls.push('unregister')
        },
    }
    const state = ref({ active, visible })
    const props = { get visible() { return state.value.visible } }
    const isActive = computed(() => state.value.active)
    const unmountHooks = []
    new Function('watch', 'dataStore', 'props', 'isActive', 'onBeforeUnmount', weeklyReaderBlock())(
        watch, dataStore, props, isActive, fn => unmountHooks.push(fn))
    return { calls, state, unmount: () => unmountHooks.forEach(fn => fn()) }
}

test('a panel mounted active and visible registers a weekly reader at once', () => {
    const { calls } = mountBlock()
    assert.deepEqual(calls, ['register'])
})

test('a panel mounted inactive or hidden registers nothing', () => {
    assert.deepEqual(mountBlock({ active: false }).calls, [])
    assert.deepEqual(mountBlock({ visible: false }).calls, [])
})

test('the reader follows isActive && visible and is removed on unmount', async () => {
    const { calls, state, unmount } = mountBlock()
    state.value = { active: true, visible: false }
    await nextTick()
    assert.deepEqual(calls, ['register', 'unregister'], 'artifacts mode hides the panel')
    state.value = { active: true, visible: true }
    await nextTick()
    state.value = { active: false, visible: true }
    await nextTick()
    state.value = { active: true, visible: true }
    await nextTick()
    assert.deepEqual(calls, ['register', 'unregister', 'register', 'unregister', 'register'])
    unmount()
    unmount()
    assert.deepEqual(calls, ['register', 'unregister', 'register', 'unregister', 'register', 'unregister'],
        'one unregister on unmount')
})

test('a panel unmounted while not displayed unregisters nothing', () => {
    const { calls, unmount } = mountBlock({ visible: false })
    unmount()
    assert.deepEqual(calls, [])
})
