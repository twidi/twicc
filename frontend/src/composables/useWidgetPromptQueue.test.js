import assert from 'node:assert/strict'
import test from 'node:test'
import { ref } from 'vue'

import { createWidgetPromptQueue } from './useWidgetPromptQueue.js'

test('shows one prompt at a time, in registration order', () => {
    const queue = createWidgetPromptQueue()
    const a = ref(null), b = ref({ type: 'network', host: 'h' })
    const offA = queue.register('a', { prompt: a, source: { bookmarkName: 'A', widgetName: 'a' }, decide() {} })
    queue.register('b', { prompt: b, source: { bookmarkName: 'B', widgetName: 'b' }, decide() {} })
    assert.equal(queue.current.value.source.bookmarkName, 'B')
    assert.equal(queue.current.value.prompt.host, 'h')
    a.value = { type: 'network', host: 'g' }
    assert.equal(queue.current.value.source.bookmarkName, 'A')
    offA()
    assert.equal(queue.current.value.source.bookmarkName, 'B')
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
