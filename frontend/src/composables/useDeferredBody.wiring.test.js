// Run with: node --test src/composables/useDeferredBody.wiring.test.js (from the frontend dir)
// Every component that defers an overlay body with useDeferredBody must wire it so that the body
// exists before the first frame of the first opening:
// - the template renders the body under `v-if` on the returned flag;
// - an overlay whose open state is not passed to useDeferredBody (an imperative `open = true`,
//   `show()`, or a Web Awesome anchor / trigger) binds the host's `wa-show` to the mount function,
//   directly or through a handler that calls it;
// - every imperative opener of such a host (`host.open = true`, `host.show()`, through the host
//   ref or a local alias of it) calls the mount function before it, in the same function.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'

const SRC = fileURLToPath(new URL('..', import.meta.url))

function vueFiles(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : vueFiles(path)
        return entry.name.endsWith('.vue') ? [path] : []
    })
}

// The first argument of a call, split at the first top-level comma.
function firstArgument(args) {
    let depth = 0
    for (let i = 0; i < args.length; i++) {
        const char = args[i]
        if ('([{'.includes(char)) depth++
        else if (')]}'.includes(char)) depth--
        else if (char === ',' && depth === 0) return args.slice(0, i).trim()
    }
    return args.trim()
}

// `const { bodyMounted: a, mountBody: b } = useDeferredBody(args)` → { flag, mount, hasOpenSource }
function deferredCalls(script) {
    const calls = []
    for (const match of script.matchAll(/const \{([^}]*)\} = useDeferredBody\((.*)\)\s*$/gm)) {
        const names = Object.fromEntries(match[1].split(',').map(part => part.trim()).filter(Boolean).map(part => {
            const [key, alias] = part.split(':').map(value => value.trim())
            return [key, alias || key]
        }))
        const source = firstArgument(match[2])
        calls.push({ flag: names.bodyMounted, mount: names.mountBody, hasOpenSource: source !== '' && source !== 'null' })
    }
    return calls
}

function functionBody(script, name) {
    const start = script.search(new RegExp(`function ${name}\\s*\\(`))
    if (start < 0) return ''
    const open = script.indexOf('{', start)
    let depth = 0
    for (let i = open; i < script.length; i++) {
        if (script[i] === '{') depth++
        else if (script[i] === '}' && --depth === 0) return script.slice(open, i + 1)
    }
    return ''
}

// The `ref` of the overlay host (wa-dialog / wa-popover / wa-dropdown) that holds `v-if="flag"`.
const HOST_TAGS = new Set(['wa-dialog', 'wa-drawer', 'wa-popover', 'wa-dropdown'])
function hostRefOf(ast, flag) {
    let found
    const walk = (node, hosts) => {
        if (found !== undefined || !node) return
        const props = node.props ?? []
        if (props.some(prop => prop.name === 'if' && prop.exp?.content === flag)) {
            const host = hosts.at(-1)
            found = host ? (host.props.find(prop => prop.type === 6 && prop.name === 'ref')?.value?.content ?? null) : null
            return
        }
        const nextHosts = HOST_TAGS.has(node.tag) ? [...hosts, node] : hosts
        for (const child of node.children ?? []) walk(child, nextHosts)
    }
    walk(ast, [])
    return found ?? null
}

// Every `X.open = true` / `X.show()` where X is the host ref (`ref.value`, `ref.value?`) or a local
// alias of it (`const pop = ref.value`): the source text from the enclosing function to the opener.
function imperativeOpeners(script, hostRef) {
    const aliases = [...script.matchAll(new RegExp(`const (\\w+) = ${hostRef}\\.value\\b`, 'g'))].map(match => match[1])
    const targets = [`${hostRef}\\.value\\??`, ...aliases.map(alias => `\\b${alias}`)]
    const opener = new RegExp(`(?:${targets.join('|')})\\.(?:open = true|show\\(\\))`, 'g')
    return [...script.matchAll(opener)].map(match => {
        const before = script.slice(0, match.index)
        const start = Math.max(before.lastIndexOf('function '), before.lastIndexOf('=> {'))
        return { opener: match[0], region: script.slice(start, match.index) }
    })
}

const users = vueFiles(SRC).filter(path => readFileSync(path, 'utf8').includes('useDeferredBody('))
let checkedOpeners = 0

test('the deferred overlay bodies are found', () => {
    assert.ok(users.length >= 10, `only ${users.length} components use useDeferredBody`)
})

for (const path of users) {
    const name = path.slice(SRC.length)
    test(`${name} renders its deferred body under v-if and mounts it before the first frame`, () => {
        const { descriptor } = parse(readFileSync(path, 'utf8'))
        const script = descriptor.scriptSetup?.content ?? ''
        const template = descriptor.template?.content ?? ''
        const calls = deferredCalls(script)
        assert.ok(calls.length > 0, 'useDeferredBody result is destructured')
        const showHandlers = [...template.matchAll(/@wa-show(?:\.self)?="([\w$]+)"/g)].map(match => match[1])
        for (const { flag, mount, hasOpenSource } of calls) {
            assert.ok(flag, 'bodyMounted is used')
            assert.match(template, new RegExp(`v-if="${flag}"`), `the body renders under v-if="${flag}"`)
            if (hasOpenSource) continue
            assert.ok(mount, 'mountBody is used when the open state is not passed')
            const bound = showHandlers.some(handler =>
                handler === mount || new RegExp(`\\b${mount}\\(\\)`).test(functionBody(script, handler)))
            assert.ok(bound, `wa-show calls ${mount}() (safety net for opens outside the component)`)
            const hostRef = hostRefOf(descriptor.template.ast, flag)
            if (!hostRef) continue
            for (const { opener, region } of imperativeOpeners(script, hostRef)) {
                checkedOpeners++
                assert.match(region, new RegExp(`\\b${mount}\\(\\)`), `${opener} is preceded by ${mount}()`)
            }
        }
    })
}

test('the imperative openers are found and checked', () => {
    // MessageSnippetsDialog, ProjectEditDialog, SearchOverlay, TerminalSnippetsDialog (open()),
    // WorkspaceManageDialog (open(), openForWorkspace(), openNew()), AgentSettingsPopover (shortcut),
    // ProjectView (selector command).
    assert.ok(checkedOpeners >= 9, `only ${checkedOpeners} openers checked`)
})
