import assert from 'node:assert/strict'
import test from 'node:test'
import { ref } from 'vue'

import { createWidgetPromptQueue } from './useWidgetPromptQueue.js'

test('shows one prompt at a time; a removed or replaced entry leaves the queue', () => {
    const queue = createWidgetPromptQueue()
    const a = ref({ type: 'network', host: 'g' }), b = ref({ type: 'network', host: 'h' })
    const offA = queue.register('a', { prompt: a, source: { bookmarkName: 'A', widgetName: 'a' }, decide() {} })
    queue.register('b', { prompt: b, source: { bookmarkName: 'B', widgetName: 'b' }, decide() {} })
    assert.equal(queue.current.value.source.bookmarkName, 'A')
    assert.equal(queue.current.value.prompt.host, 'g')
    offA()
    assert.equal(queue.current.value.source.bookmarkName, 'B')
    assert.equal(queue.current.value.prompt.host, 'h')
    // A replacement under the same id queues its pending prompt after the others.
    const a2 = ref({ type: 'network', host: 'g2' })
    const offA2 = queue.register('a', { prompt: a2, source: { bookmarkName: 'A2', widgetName: 'a' }, decide() {} })
    const b2 = ref({ type: 'network', host: 'h2' })
    queue.register('b', { prompt: b2, source: { bookmarkName: 'B2', widgetName: 'b' }, decide() {} })
    assert.equal(queue.current.value.source.bookmarkName, 'A2')
    // The stale removal of the first 'a' does nothing; the replaced 'b' no longer counts.
    offA()
    b.value = { type: 'network', host: 'h3' }
    assert.equal(queue.current.value.source.bookmarkName, 'A2')
    offA2()
    assert.equal(queue.current.value.source.bookmarkName, 'B2')
})

test('keeps the shown prompt until it settles, then shows the next arrival', () => {
    const queue = createWidgetPromptQueue()
    const a = ref(null), b = ref(null), c = ref(null)
    const source = name => ({ bookmarkName: name, widgetName: name.toLowerCase() })
    queue.register('a', { prompt: a, source: source('A'), decide() {} })
    queue.register('b', { prompt: b, source: source('B'), decide() {} })
    queue.register('c', { prompt: c, source: source('C'), decide() {} })
    b.value = { type: 'network', host: 'hb' }
    assert.equal(queue.current.value.source.bookmarkName, 'B')
    // A (registered before B) and then C ask while B's dialog is open: B stays.
    c.value = { type: 'network', host: 'hc' }
    a.value = { type: 'network', host: 'ha' }
    assert.equal(queue.current.value.source.bookmarkName, 'B')
    // B settles: the oldest pending request (C) shows next, then A.
    b.value = null
    assert.equal(queue.current.value.source.bookmarkName, 'C')
    c.value = null
    assert.equal(queue.current.value.source.bookmarkName, 'A')
})

test('is empty when no registered prompt is pending', () => {
    const queue = createWidgetPromptQueue()
    assert.equal(queue.current.value, null)
    const b = ref({ type: 'network', host: 'h' })
    const decisions = []
    const offB = queue.register('b', { prompt: b, source: { bookmarkName: 'B', widgetName: 'b' }, decide: d => decisions.push(d) })
    queue.current.value.decide('session')
    assert.deepEqual(decisions, ['session'])
    b.value = null
    assert.equal(queue.current.value, null)
    offB()
    offB()
    assert.equal(queue.current.value, null)
})

test('the prompt dialog names the widget and its bookmark', async () => {
    const { readFile } = await import('node:fs/promises')
    const { createRequire } = await import('node:module')
    const { pathToFileURL } = await import('node:url')
    const { parse, compileScript } = await import('@vue/compiler-sfc')
    const { createSSRApp, h } = await import('vue')
    const { renderToString } = await import('vue/server-renderer')
    const { createAppI18n } = await import('../i18n/index.js')
    const source = await readFile(new URL('../components/artifacts/ArtifactBrokerPrompt.vue', import.meta.url), 'utf8')
    const isCustomElement = tag => tag.startsWith('wa-')
    const { descriptor } = parse(source, { templateParseOptions: { isCustomElement } })
    const vueUrl = pathToFileURL(createRequire(import.meta.url).resolve('vue')).href
    const code = compileScript(descriptor, { id: 'prompt', inlineTemplate: true,
        templateOptions: { ssr: true, compilerOptions: { isCustomElement } } }).content
        .replace(/from (['"])vue\1/g, `from '${vueUrl}'`)
        .replace(/from (['"])vue\/server-renderer\1/g, `from '${import.meta.resolve('vue/server-renderer')}'`)
        .replace(/from (['"])vue-i18n\1/g, `from '${import.meta.resolve('vue-i18n')}'`)
    const { default: Prompt } = await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`)
    const render = async props => {
        const app = createSSRApp({ render: () => h(Prompt, props) })
        app.use(createAppI18n())
        return renderToString(app)
    }
    const prompt = { type: 'network', host: 'https://h.example', ip: '1.2.3.4', kind: 'public' }
    const html = await render({ prompt, source: { bookmarkName: 'Board', widgetName: 'Clock' } })
    assert.match(html, /Widget “Clock” of “Board” asks:/)
    assert.doesNotMatch(await render({ prompt, source: null }), /broker-prompt-source/)
})
