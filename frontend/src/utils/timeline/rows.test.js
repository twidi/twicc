// The local-day tests need a time zone with a daylight-saving change.
process.env.TZ = 'Europe/Paris'

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { cssPixels, declarationsOf } from '../../../tests/helpers/cssDeclarations.js'

import { formatDaySeparatorLabel } from '../date.js'
import { ROW_HEIGHT_ESTIMATES, buildTimelineRows, estimateRowHeight, isEventRowKey, isNearEnd, truncateTimelineRows } from './rows.js'

const GLOBAL = { kind: 'global' }
let nextId = 1
const ev = (occurred_at, session_id = 's1', fields = {}) => ({
    id: nextId++, kind: 'turn.started', occurred_at, session_id, project_id: 'p1', provider: 'codex', data: {}, ...fields,
})
const build = (events, extra = {}) => buildTimelineRows(events, { sessions: {}, scope: GLOBAL, ...extra })
const shape = (rows) => rows.map((row) => (row.type === 'day' ? `day:${row.dayKey}` : `${row.head ? 'H' : row.indented ? 'i' : row.instance ? 'I' : '-'}:${row.event.session_id ?? 'none'}`))

test('the list starts with a separator for the newest day and every row has a stable key', () => {
    const events = [ev('2026-10-14T12:00:00.000000Z'), ev('2026-10-14T11:00:00.000000Z')]
    const rows = build(events)
    assert.deepEqual(rows.map((row) => row.key), ['daysep-2026-10-14', `event-${events[0].id}`, `event-${events[1].id}`])
    assert.equal(rows[0].type, 'day')
})

test('an empty list has no rows', () => {
    assert.deepEqual(build([]), [])
})

test('the group head carries the identity once; the following rows of the session are indented', () => {
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', 'a'), ev('2026-10-14T12:00:02.000000Z', 'a'), ev('2026-10-14T12:00:01.000000Z', 'a'),
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'i:a', 'i:a'])
    assert.ok(rows[1].identity && rows[2].identity === null && rows[3].identity === null)
})

test('another session starts a new group, and the first session starts again after it', () => {
    const rows = build([
        ev('2026-10-14T12:00:04.000000Z', 'a'), ev('2026-10-14T12:00:03.000000Z', 'b'),
        ev('2026-10-14T12:00:02.000000Z', 'b'), ev('2026-10-14T12:00:01.000000Z', 'a'),
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'H:b', 'i:b', 'H:a'])
})

test('an instance event is never indented nor a head, and it breaks the surrounding group', () => {
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', 'a'), ev('2026-10-14T12:00:02.000000Z', null, { kind: 'backend.started', project_id: null }),
        ev('2026-10-14T12:00:01.000000Z', 'a'),
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'I:none', 'H:a'])
    assert.equal(rows[2].identity, null)
})

test('an instance row is in no block and has no project', () => {
    const rows = build([ev('2026-10-14T12:00:02.000000Z', null, { kind: 'backend.started', project_id: null })])
    assert.deepEqual([rows[1].instance, rows[1].projectRow, rows[1].inBlock, rows[1].project], [true, false, false, null])
    assert.equal(rows[1].authorRun, null, 'an instance row without author label')
})

test('a session row is in a block, neither an instance nor a project row', () => {
    const rows = build([ev('2026-10-14T12:00:02.000000Z', 'a')])
    assert.deepEqual([rows[1].instance, rows[1].projectRow, rows[1].inBlock, rows[1].project], [false, false, true, null])
})

test('a project row opens a project block of its own and splits the session blocks around it', () => {
    const peerRow = { kind: 'peer.message_sent', actor: 'user', via: 'ui' }
    const events = [
        ev('2026-10-14T12:00:03.000000Z', 's1'),
        ev('2026-10-14T12:00:02.000000Z', null, { project_id: '-p2', ...peerRow }),
        ev('2026-10-14T12:00:01.000000Z', 's1'),
    ]
    const rows = build(events)
    const project = rows.find((row) => row.event?.project_id === '-p2' && !row.event.session_id)
    assert.equal(project.projectRow, true)
    assert.equal(project.instance, false)
    assert.equal(project.inBlock, true)
    assert.deepEqual(project.project, { projectId: '-p2', showProject: true })
    assert.deepEqual([project.head, project.indented, project.last, project.rail], [true, false, true, null])
    assert.deepEqual(project.identity, { projectBlock: true, projectId: '-p2' })
    // The project block splits the s1 block: three heads, each row ends its block.
    assert.equal(rows.filter((row) => row.head).length, 3)
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:s1', 'H:none', 'H:s1'])
    assert.deepEqual(rows.map((row) => row.last ?? null), [null, true, true, true])
})

test('a project row names its project on global and workspace pages, and on a project page only for a worktree', () => {
    const events = [ev('2026-10-14T12:00:00.000000Z', null, { project_id: '-p2', kind: 'peer.message_sent' })]
    const project = (scope) => build(events, { scope })[1].project
    assert.deepEqual(project({ kind: 'global' }), { projectId: '-p2', showProject: true })
    assert.deepEqual(project({ kind: 'workspace' }), { projectId: '-p2', showProject: true })
    assert.deepEqual(project({ kind: 'project', projectId: '-p2' }), { projectId: '-p2', showProject: false })
    assert.deepEqual(project({ kind: 'project', projectId: '-p1' }), { projectId: '-p2', showProject: true })
})

test('shows the author once on a peer instance row', () => {
    const peer = { kind: 'peer.paired', precision: 'exact', actor: 'external', via: 'peer', actor_name: 'Alice', project_id: null }
    // Two rows of the same author in a row: no run outside a block, each row shows its label.
    const rows = build([ev('2026-10-14T12:00:02.000000Z', null, peer), ev('2026-10-14T12:00:01.000000Z', null, peer)])
    assert.deepEqual(rows.slice(1).map((row) => row.authorRun), ['single', 'single'])
    assert.ok(rows.slice(1).every((row) => row.instance))
})

test('consecutive project rows of one project share a block, another project opens its own', () => {
    const peer = { kind: 'peer.message_received', precision: 'exact', actor: 'external', via: 'peer', actor_name: 'Alice' }
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', null, { ...peer, project_id: '-p2' }),
        ev('2026-10-14T12:00:02.000000Z', null, { ...peer, project_id: '-p2' }),
        ev('2026-10-14T12:00:01.000000Z', null, { ...peer, project_id: '-p3' }),
    ])
    assert.deepEqual(rows.slice(1).map((row) => [row.head, row.indented, row.last]), [[true, false, false], [false, true, true], [true, false, true]])
})

test('shows the author once, under the last row of a run of peer project rows', () => {
    const peer = { kind: 'peer.message_received', precision: 'exact', actor: 'external', via: 'peer', actor_name: 'Alice', project_id: '-p2' }
    const rows = build([ev('2026-10-14T12:00:02.000000Z', null, peer), ev('2026-10-14T12:00:01.000000Z', null, peer)])
    assert.deepEqual(rows.slice(1).map((row) => row.authorRun), ['first', 'last'])
    assert.ok(rows.slice(1).every((row) => row.projectRow))
})

test('a project row cuts a turn rail and is never part of it', () => {
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', 'a', { kind: 'turn.ended' }),
        ev('2026-10-14T12:00:02.000000Z', null, { project_id: '-p2', kind: 'peer.message_sent' }),
        ev('2026-10-14T12:00:01.000000Z', 'a', { kind: 'message.user' }),
        ev('2026-10-14T12:00:00.000000Z', 'a', { kind: 'turn.started' }),
    ], { turnRail: true })
    assert.equal(rows[2].rail, null)
    assert.equal(rows[1].rail.down, 'dashed')
    assert.equal(rows[3].rail.up, 'dashed')
})

test('a day separator breaks the group: the row after it is a head again', () => {
    const rows = build([ev('2026-10-14T12:00:00.000000Z', 'a'), ev('2026-10-13T12:00:00.000000Z', 'a')])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'day:2026-10-13', 'H:a'])
})

test('the separator labels the rows BELOW it, one per local day', () => {
    const rows = build([
        ev('2026-10-14T12:00:00.000000Z', 'a'), ev('2026-10-14T08:00:00.000000Z', 'b'), ev('2026-10-12T08:00:00.000000Z', 'c'),
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'H:b', 'day:2026-10-12', 'H:c'])
})

test('the separator label is the chat one (formatDaySeparatorLabel) unless injected', () => {
    const at = '2026-10-14T12:00:00.000000Z'
    assert.equal(build([ev(at)])[0].label, formatDaySeparatorLabel(Date.parse(at)))
    const custom = build([ev(at)], { dayLabelOf: () => 'Today' })
    assert.equal(custom[0].label, 'Today')
})

test('day boundaries follow the local calendar at midnight', () => {
    const rows = build([
        ev('2026-10-24T22:00:00.000000Z'), // 00:00:00 on the 25th in Paris (UTC+2)
        ev('2026-10-24T21:59:59.999999Z'), // 23:59:59 on the 24th
    ])
    assert.deepEqual(rows.filter((row) => row.type === 'day').map((row) => row.dayKey), ['2026-10-25', '2026-10-24'])
})

test('day boundaries hold across the spring daylight-saving change (a 23-hour day)', () => {
    const rows = build([
        ev('2026-03-29T22:30:00.000000Z'), // 00:30 on the 30th (UTC+2)
        ev('2026-03-29T01:30:00.000000Z'), // 03:30 on the 29th, after the jump
        ev('2026-03-29T00:30:00.000000Z'), // 01:30 on the 29th, before the jump
        ev('2026-03-28T23:30:00.000000Z'), // 00:30 on the 29th (UTC+1)
        ev('2026-03-28T22:59:59.000000Z'), // 23:59:59 on the 28th
    ])
    assert.deepEqual(rows.filter((row) => row.type === 'day').map((row) => row.dayKey), ['2026-03-30', '2026-03-29', '2026-03-28'])
})

test('day boundaries hold across the autumn daylight-saving change (a 25-hour day)', () => {
    const rows = build([
        ev('2026-10-25T23:00:00.000000Z'), // 00:00 on the 26th (UTC+1)
        ev('2026-10-25T22:59:59.000000Z'), // 23:59:59 on the 25th
        ev('2026-10-25T01:30:00.000000Z'), // 03:30... still the 25th
        ev('2026-10-24T22:00:00.000000Z'), // 00:00 on the 25th (UTC+2)
    ])
    assert.deepEqual(rows.filter((row) => row.type === 'day').map((row) => row.dayKey), ['2026-10-26', '2026-10-25'])
})

test('a live insertion recomputes heads: a head can become a plain row and the reverse', () => {
    const a1 = ev('2026-10-14T12:00:01.000000Z', 'a')
    const b = ev('2026-10-14T12:00:00.000000Z', 'b')
    assert.deepEqual(shape(build([a1, b])), ['day:2026-10-14', 'H:a', 'H:b'])
    // A back-dated row of session b lands before the existing one: b now has a head and an indented row.
    const b2 = ev('2026-10-14T12:00:02.000000Z', 'b')
    assert.deepEqual(shape(build([b2, a1, b])), ['day:2026-10-14', 'H:b', 'H:a', 'H:b'])
    // A row of a lands between: the b group is split.
    const a2 = ev('2026-10-14T12:00:03.000000Z', 'a')
    assert.deepEqual(shape(build([a2, b2, a1, b])), ['day:2026-10-14', 'H:a', 'H:b', 'H:a', 'H:b'])
    assert.deepEqual(shape(build([b2, b])), ['day:2026-10-14', 'H:b', 'i:b'])
})

test('re-emissions of turn.ended are not collapsed: every event is its own row', () => {
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', 'a', { kind: 'turn.ended', data: { background_work: null } }),
        ev('2026-10-14T12:00:02.000000Z', 'a', { kind: 'turn.ended', data: { background_work: null } }),
        ev('2026-10-14T12:00:01.000000Z', 'a', { kind: 'turn.ended', data: { background_work: { shells: 1 } } }),
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'i:a', 'i:a'])
})

test('building rows never mutates the events', () => {
    const events = [ev('2026-10-14T12:00:00.000000Z', 'a'), ev('2026-10-14T11:00:00.000000Z', 'a')]
    const copy = JSON.parse(JSON.stringify(events))
    for (const event of events) Object.freeze(event)
    build(events)
    assert.deepEqual(events, copy)
})

test('the keys do not depend on the position: the same event keeps its key', () => {
    const e = ev('2026-10-14T12:00:00.000000Z', 'a')
    const other = ev('2026-10-14T13:00:00.000000Z', 'b')
    assert.equal(build([e]).find((row) => row.type === 'event').key, build([other, e]).find((row) => row.key === `event-${e.id}`).key)
})

test('an unreadable timestamp adds no separator and keeps the current day', () => {
    const rows = build([ev('2026-10-14T12:00:00.000000Z', 'a'), ev('garbage', 'a')])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'i:a'])
})

test('the head identity follows the scope: project name on a workspace page, not on a worktree page', () => {
    const events = [ev('2026-10-14T12:00:00.000000Z', 'a')]
    assert.equal(build(events, { scope: { kind: 'workspace' } })[1].identity.showProject, true)
    assert.equal(build(events, { scope: { kind: 'worktree', projectId: 'p1' } })[1].identity.showProject, false)
})

test('the last row of a session block carries the block end; instance rows and day separators never do', () => {
    const rows = build([
        ev('2026-10-14T12:00:06.000000Z', 'a'), ev('2026-10-14T12:00:05.000000Z', 'a'), // block a: head, then its end
        ev('2026-10-14T12:00:04.000000Z', 'b'), // block b: one row, head and end at once
        ev('2026-10-14T12:00:03.000000Z', null, { kind: 'backend.started', project_id: null }), // instance
        ev('2026-10-14T12:00:02.000000Z', 'c'), // block c, ended by the day separator below
        ev('2026-10-13T12:00:00.000000Z', 'c'), // a new block c on the previous day: the last row of the list
    ])
    assert.deepEqual(shape(rows), ['day:2026-10-14', 'H:a', 'i:a', 'H:b', 'I:none', 'H:c', 'day:2026-10-13', 'H:c'])
    assert.deepEqual(rows.map((row) => row.last ?? null), [null, false, true, true, false, true, null, true])
})

test('a live insertion recomputes the block end: the former last row of a block is not the end any more', () => {
    const a1 = ev('2026-10-14T12:00:01.000000Z', 'a')
    const a0 = ev('2026-10-14T12:00:00.000000Z', 'a')
    assert.equal(build([a1]).find((row) => row.key === `event-${a1.id}`).last, true)
    assert.equal(build([a1, a0]).find((row) => row.key === `event-${a1.id}`).last, false)
})

test('row height estimates exist per row type; an unknown type uses the event one', () => {
    assert.equal(estimateRowHeight({ type: 'day' }), ROW_HEIGHT_ESTIMATES.day)
    assert.equal(estimateRowHeight({ type: 'event' }), ROW_HEIGHT_ESTIMATES.event)
    assert.equal(estimateRowHeight({ type: 'event', head: false, indented: true, last: false }), ROW_HEIGHT_ESTIMATES.event)
    assert.equal(estimateRowHeight({ type: 'event', instance: true, head: false, last: false }), ROW_HEIGHT_ESTIMATES.event)
    assert.equal(estimateRowHeight({ type: 'top' }), ROW_HEIGHT_ESTIMATES.band)
    assert.equal(estimateRowHeight({ type: 'mystery' }), ROW_HEIGHT_ESTIMATES.event)
    assert.ok(ROW_HEIGHT_ESTIMATES.day !== ROW_HEIGHT_ESTIMATES.event)
})

test('the state item (loading, empty, not found, error, no match) has its own estimate, whatever its state', () => {
    for (const state of ['loading', 'empty', 'not-found', 'error', 'no-match']) {
        assert.equal(estimateRowHeight({ key: 'timeline-state', type: 'state', state }), ROW_HEIGHT_ESTIMATES.state)
    }
    // At least the block's own padding (TimelinePanel.vue `.timeline-state`: --wa-space-2xl above and below, 2.5rem
    // each with the default theme's --wa-space-scale: 1) and one line of text.
    const panel = readFileSync(new URL('../../components/timeline/TimelinePanel.vue', import.meta.url), 'utf8')
    assert.match(panel, /\.timeline-state \{[^}]*padding: var\(--wa-space-2xl\) var\(--wa-space-l\);/)
    assert.ok(ROW_HEIGHT_ESTIMATES.state >= 2 * 40 + 24)
})

test('a block head starts from a taller estimate (header line, top of the card); a block end adds the bottom of the card and the gap', () => {
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', 'a'), ev('2026-10-14T12:00:02.000000Z', 'a'), ev('2026-10-14T12:00:01.000000Z', 'a'),
        ev('2026-10-14T12:00:00.000000Z', 'b'),
    ])
    const [, head, middle, end, single] = rows
    assert.equal(estimateRowHeight(head), ROW_HEIGHT_ESTIMATES.head)
    assert.equal(estimateRowHeight(middle), ROW_HEIGHT_ESTIMATES.event)
    assert.equal(estimateRowHeight(end), ROW_HEIGHT_ESTIMATES.event + ROW_HEIGHT_ESTIMATES.blockEnd)
    assert.equal(estimateRowHeight(single), ROW_HEIGHT_ESTIMATES.head + ROW_HEIGHT_ESTIMATES.blockEnd)
    assert.ok(ROW_HEIGHT_ESTIMATES.head > ROW_HEIGHT_ESTIMATES.event)
    assert.ok(ROW_HEIGHT_ESTIMATES.blockEnd > 0)
})

test('the block head and block end estimates are the sizes the row CSS declares', () => {
    // Read from the rules of TimelineEventRow.vue, so a CSS change that leaves an estimate behind fails here. The Web
    // Awesome space and panel border tokens are the default theme's (themes/default.css, --wa-space-scale: 1,
    // --wa-panel-border-width: --wa-border-width-s).
    const row = readFileSync(new URL('../../components/timeline/TimelineEventRow.vue', import.meta.url), 'utf8')
    const style = row.slice(row.indexOf('<style'))
    const vars = new Map([['--wa-space-2xs', '0.25rem'], ['--wa-space-xs', '0.5rem'], ['--wa-space-s', '0.75rem'], ['--wa-space-m', '1rem'],
        ['--wa-panel-border-width', '1px']])
    for (const [name, value] of declarationsOf(style, '.timeline-row')) if (name.startsWith('--')) vars.set(name, value)
    const px = (selector, property) => {
        const value = declarationsOf(style, selector).get(property)
        assert.ok(value, `${selector} ${property}`)
        return cssPixels(value, vars)
    }
    // The head: half of the block gap above the card, the card's top border and padding, the header line.
    const headExtra = px('.timeline-row--head', 'padding-block-start')
        + px('.timeline-row--head .timeline-row-card', 'border-block-start')
        + px('.timeline-row--head .timeline-row-card', 'padding-block-start')
        + px('.timeline-row-header', 'min-height')
    assert.equal(ROW_HEIGHT_ESTIMATES.head - ROW_HEIGHT_ESTIMATES.event, headExtra)
    // The end: the card's bottom padding and border, the other half of the block gap below it.
    const endExtra = px('.timeline-row--last .timeline-row-card', 'padding-block-end')
        + px('.timeline-row--last .timeline-row-card', 'border-block-end')
        + px('.timeline-row--last', 'padding-block-end')
    assert.equal(ROW_HEIGHT_ESTIMATES.blockEnd, endExtra)
})

test('the next page is requested when the visible range is within ten rows of the end', () => {
    assert.equal(isNearEnd(100, 80), false)
    assert.equal(isNearEnd(100, 90), false)
    assert.equal(isNearEnd(100, 91), true)
    assert.equal(isNearEnd(5, 4), true)
    assert.equal(isNearEnd(0, 0), true)
    assert.equal(isNearEnd(100, 50, 60), true)
})

test('only the event rows have an event row key', () => {
    const rows = build([ev('2026-10-14T12:00:00.000000Z', 'a')])
    assert.deepEqual(rows.map((row) => isEventRowKey(row.key)), [false, true])
    assert.equal(isEventRowKey('timeline-top'), false)
    assert.equal(isEventRowKey(undefined), false)
})

// ── Turn rails ─────────────────────────────────────────────────────────────────────────────────────────────
// Events are newest first, like the list.
const turnEv = (kind, time, session = 'a') => ev(`2026-10-14T12:00:${time}.000000Z`, session, { kind })
const railOf = (rows) => rows.filter((row) => row.type === 'event').map((row) => (row.rail ? `${row.rail.role}:${row.rail.up ?? '-'}/${row.rail.down ?? '-'}` : 'none'))

test('without the option, no row has a rail', () => {
    const rows = build([turnEv('turn.ended', 30), turnEv('assistant_message.sent', 20), turnEv('turn.started', 10)])
    assert.deepEqual(rows.filter((row) => row.type === 'event').map((row) => row.rail), [null, null, null])
})

test('a turn holds its two boundaries and every event of the session between them, joined by solid lines', () => {
    const rows = build([
        turnEv('process.ended', 40), turnEv('turn.ended', 30), turnEv('assistant_message.sent', 25), turnEv('user_message.sent', 20), turnEv('turn.started', 10),
    ], { turnRail: true })
    assert.deepEqual(railOf(rows), ['none', 'end:-/solid', 'inside:solid/solid', 'inside:solid/solid', 'start:solid/-'])
})

test('the end row carries the duration from the start row', () => {
    const rows = build([turnEv('turn.ended', 40), turnEv('assistant_message.sent', 20), turnEv('turn.started', 10)], { turnRail: true })
    assert.equal(rows[1].rail.durationMs, 30000)
    assert.equal(rows[1].rail.open, false)
    assert.equal(rows[3].rail.durationMs, 30000)
})

test('a running turn (a start with no end) gets a synthetic top row that carries its clock', () => {
    const rows = build([turnEv('assistant_message.sent', 30), turnEv('user_message.sent', 20), turnEv('turn.started', 10)], { turnRail: true })
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/solid', 'inside:solid/solid', 'start:solid/-'])
    const [top, , , start] = rows.filter((row) => row.type === 'event')
    assert.equal(top.event.kind, 'turn.running')
    assert.equal(top.key, "event-turn-running-a")
    assert.equal(top.head, true, 'it opens the block, with the identity of the session')
    assert.equal(top.event.session_id, 'a')
    assert.equal(top.rail.open, true)
    assert.equal(top.rail.durationMs, null)
    assert.equal(top.rail.startedAtMs, Date.parse('2026-10-14T12:00:10.000Z'))
    assert.equal(start.rail.open, true)
})

test('a session whose last boundary is an end has no synthetic row, and the events are not changed', () => {
    const events = [turnEv('turn.ended', 30), turnEv('user_message.sent', 20), turnEv('turn.started', 10)]
    const copy = [...events]
    const rows = build(events, { turnRail: true })
    assert.equal(rows.filter((row) => row.type === 'event').length, 3)
    assert.deepEqual(events, copy)
    assert.equal(build([turnEv('turn.started', 10)], { turnRail: false }).filter((row) => row.type === 'event').length, 1)
})

test('the synthetic row comes only once per session, whatever the other sessions do', () => {
    const rows = build([turnEv('assistant_message.sent', 40, 'b'), turnEv('assistant_message.sent', 30, 'a'), turnEv('turn.started', 20, 'a'), turnEv('turn.started', 10, 'b')], { turnRail: true })
    assert.deepEqual(rows.filter((row) => row.type === 'event').filter((row) => row.event.kind === 'turn.running').map((row) => row.event.session_id), ['b', 'a'])
})

test('a turn cut by another session is dashed on both sides of the cut', () => {
    const rows = build([
        turnEv('assistant_message.sent', 40, 'a'), turnEv('assistant_message.sent', 35, 'b'), turnEv('user_message.sent', 30, 'a'), turnEv('turn.started', 20, 'a'),
    ], { turnRail: true })
    // The first block of `a` goes on below (dashed); the second one comes from above (dashed).
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/dashed', 'none', 'inside:dashed/solid', 'start:solid/-'])
})

test('a turn whose start is not on the page continues below it, dashed, and has no duration', () => {
    const rows = build([turnEv('turn.ended', 40), turnEv('assistant_message.sent', 30)], { turnRail: true })
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/dashed'])
    assert.equal(rows[1].rail.durationMs, null)
})

test('each session has its own turn: the events between its two boundaries are inside, whoever cuts the turn', () => {
    const rows = build([
        turnEv('turn.ended', 50, 'a'), turnEv('assistant_message.sent', 45, 'b'), turnEv('process.ended', 44, 'a'), turnEv('turn.started', 30, 'a'),
        turnEv('user_message.sent', 20, 'b'), turnEv('turn.started', 10, 'b'),
    ], { turnRail: true })
    // `a`'s process.ended is between its two boundaries, so it is inside; `b`'s turn is running (synthetic top row) and cut by `a`.
    assert.deepEqual(railOf(rows), ['end:-/dashed', 'end:-/solid', 'inside:solid/dashed', 'inside:dashed/solid', 'start:solid/-', 'inside:dashed/solid', 'start:solid/-'])
})

test('a day separator cuts a turn like another session does', () => {
    const rows = build([
        ev('2026-10-14T00:10:00.000000Z', 'a', { kind: 'assistant_message.sent' }), ev('2026-10-13T23:50:00.000000Z', 'a', { kind: 'turn.started' }),
    ], { turnRail: true, dayKeyOf: (ms) => new Date(ms).toISOString().slice(0, 10) })
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/dashed', 'start:dashed/-'])
})

test('an end row and a start row have their own height estimate', () => {
    const rows = build([turnEv('turn.ended', 30), turnEv('turn.started', 10)].flatMap((e, i) => (i ? [e] : [e, turnEv('user_message.sent', 20)])), { turnRail: true })
    assert.equal(estimateRowHeight(rows[1]), ROW_HEIGHT_ESTIMATES.head - ROW_HEIGHT_ESTIMATES.event + ROW_HEIGHT_ESTIMATES.turnEnd)
    assert.equal(rows[2].rail.beforeStart, true)
    assert.equal(estimateRowHeight(rows[3]), ROW_HEIGHT_ESTIMATES.turnStart + ROW_HEIGHT_ESTIMATES.blockEnd)
})

test('a session with no boundary on the page whose turn started below it is inside a running turn, started before the page', () => {
    const below = Date.parse('2026-10-14T11:59:00.000Z')
    const rows = build([turnEv('assistant_message.sent', 30), turnEv('user_message.sent', 20)], { turnRail: true, turnsBelow: { a: below } })
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/solid', 'inside:solid/dashed'])
    const top = rows.find((row) => row.type === 'event')
    assert.equal(top.rail.open, true)
    assert.equal(top.rail.startedAtMs, below)
})

test('a session with no boundary on the page and nothing below it is outside any turn', () => {
    for (const turnsBelow of [null, {}, { a: null }, { b: Date.parse('2026-10-14T11:59:00.000Z') }]) {
        const rows = build([turnEv('assistant_message.sent', 30), turnEv('user_message.sent', 20)], { turnRail: true, turnsBelow })
        assert.deepEqual(railOf(rows), ['none', 'none'])
    }
})

test('a turn whose end is on the page and whose start is below it has its duration from the server', () => {
    const rows = build([turnEv('turn.ended', 40), turnEv('assistant_message.sent', 30)], { turnRail: true, turnsBelow: { a: Date.parse('2026-10-14T11:59:30.000Z') } })
    assert.deepEqual(railOf(rows), ['end:-/solid', 'inside:solid/dashed'])
    assert.equal(rows[1].rail.durationMs, 70000)
    assert.equal(rows[1].rail.open, false)
})

test('turnsBelow is not read for a session whose turn starts on the page', () => {
    const rows = build([turnEv('turn.ended', 30), turnEv('user_message.sent', 20), turnEv('turn.started', 10)], { turnRail: true, turnsBelow: { a: Date.parse('2026-10-14T11:00:00.000Z') } })
    assert.equal(rows[1].rail.durationMs, 20000)
})

test('the two boundaries of an empty turn are not rows, but a turn with an event inside, a running one and a cut one stay', () => {
    // Newest first: `a` has an empty turn, then a turn with a message; `b` has a running turn with nothing inside yet.
    const events = [
        turnEv('turn.started', 59, 'b'), turnEv('turn.ended', 50, 'a'), turnEv('turn.started', 49, 'a'),
        turnEv('turn.ended', 40, 'a'), turnEv('assistant_message.sent', 30, 'a'), turnEv('turn.started', 20, 'a'),
    ]
    const rows = build(events, { turnRail: true })
    const kinds = rows.filter((row) => row.type === 'event').map((row) => `${row.event.session_id}:${row.event.kind}`)
    assert.deepEqual(kinds, ['b:turn.running', 'b:turn.started', 'a:turn.ended', 'a:assistant_message.sent', 'a:turn.started'])
    // Not asked for: the rows are plain.
    assert.equal(build(events).filter((row) => row.type === 'event').length, events.length)
})

test('a stopped turn is kept even with nothing inside', () => {
    const events = [ev('2026-10-14T12:00:40.000000Z', 'a', { kind: 'turn.ended', data: { stop_error: 'limit' } }), turnEv('turn.started', 10)]
    const kinds = build(events, { turnRail: true }).filter((row) => row.type === 'event').map((row) => `${row.event.kind}:${row.rail?.role}`)
    assert.deepEqual(kinds, ['turn.ended:end', 'turn.started:start'])
})

test('a turn alone with its start not on the page is kept even with nothing inside', () => {
    const rows = build([turnEv('turn.ended', 40)], { turnRail: true, turnsBelow: { a: Date.parse('2026-10-14T11:59:00.000Z') } })
    assert.equal(rows.filter((row) => row.type === 'event').length, 1)
})

test('a turn whose only inside event is its trigger stays visible', () => {
    const events = [turnEv('turn.ended', 40), turnEv('turn_trigger.received', 20), turnEv('turn.started', 10)]
    const kinds = build(events, { turnRail: true }).filter((row) => row.type === 'event').map((row) => `${row.event.kind}:${row.rail?.role}`)
    assert.deepEqual(kinds, ['turn.ended:end', 'turn_trigger.received:inside', 'turn.started:start'])
})

test('compaction events alone do not make a turn worth a rail (the turn Codex opens for a /compact)', () => {
    const events = [
        turnEv('turn.ended', 40), turnEv('compaction.completed', 30), turnEv('compaction.requested', 20), turnEv('turn.started', 10),
    ]
    const kinds = build(events, { turnRail: true }).filter((row) => row.type === 'event').map((row) => `${row.event.kind}:${row.rail ? row.rail.role : '-'}`)
    assert.deepEqual(kinds, ['compaction.completed:-', 'compaction.requested:-'])
    // With a real event in it, the turn stays, and the compaction is on its rail.
    const withMessage = [events[0], turnEv('assistant_message.sent', 35), ...events.slice(1)]
    assert.equal(build(withMessage, { turnRail: true }).filter((row) => row.type === 'event').length, 5)
})

test('a short list keeps the rows down to the Nth event, day separators included, and never ends on a separator', () => {
    const rows = build([
        ev('2026-10-15T12:00:00.000000Z', 'a'), ev('2026-10-14T12:00:02.000000Z', 'b'), ev('2026-10-14T12:00:01.000000Z', 'c'),
    ])
    assert.deepEqual(shape(truncateTimelineRows(rows, 1)), ['day:2026-10-15', 'H:a'])
    assert.deepEqual(shape(truncateTimelineRows(rows, 2)), ['day:2026-10-15', 'H:a', 'day:2026-10-14', 'H:b'])
})

test('a short list with enough room returns the rows themselves', () => {
    const rows = build([ev('2026-10-14T12:00:02.000000Z', 'a'), ev('2026-10-14T12:00:01.000000Z', 'a')])
    assert.equal(truncateTimelineRows(rows, 2), rows)
    assert.equal(truncateTimelineRows(rows, 5), rows)
    assert.deepEqual(truncateTimelineRows([], 3), [])
})

test('the cut closes the block of its last row and ends its author run, on a copy', () => {
    const peer = { kind: 'peer.message_received', precision: 'exact', actor: 'external', via: 'peer', actor_name: 'Alice', project_id: '-p2' }
    const rows = build([
        ev('2026-10-14T12:00:03.000000Z', null, peer), ev('2026-10-14T12:00:02.000000Z', null, peer), ev('2026-10-14T12:00:01.000000Z', null, peer),
    ])
    assert.deepEqual(rows.slice(1).map((row) => [row.last, row.authorRun]), [[false, 'first'], [false, 'middle'], [true, 'last']])
    assert.deepEqual(truncateTimelineRows(rows, 1).slice(1).map((row) => [row.last, row.authorRun]), [[true, 'single']])
    assert.deepEqual(truncateTimelineRows(rows, 2).slice(1).map((row) => [row.last, row.authorRun]), [[false, 'first'], [true, 'last']])
    assert.deepEqual(rows.slice(1).map((row) => [row.last, row.authorRun]), [[false, 'first'], [false, 'middle'], [true, 'last']], 'the input rows are unchanged')
})

test('the cut draws as dashed a turn line that goes on below it', () => {
    const rows = build([turnEv('turn.ended', 40), turnEv('assistant_message.sent', 30), turnEv('user_message.sent', 20), turnEv('turn.started', 10)], { turnRail: true })
    assert.deepEqual(railOf(truncateTimelineRows(rows, 2)), ['end:-/solid', 'inside:solid/dashed'])
    const beforeStart = truncateTimelineRows(rows, 3)
    assert.deepEqual(railOf(beforeStart), ['end:-/solid', 'inside:solid/solid', 'inside:solid/dashed'])
    assert.equal(beforeStart.at(-1).rail.beforeStart, false)
    assert.equal(rows[3].rail.beforeStart, true, 'the input row still leads to the start')
    assert.equal(beforeStart.at(-1).rail.durationMs, 30000, 'the turn keeps its duration')
})
