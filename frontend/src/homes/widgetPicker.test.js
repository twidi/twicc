import test from 'node:test'
import assert from 'node:assert/strict'
import { widgetPickerBookmarks, widgetPickerGroups } from './widgetPicker.js'

const html = { id: 4, name: 'Sales', relative_path: 'reports/sales.html' }
const other = { id: 7, name: 'Notes', relative_path: 'notes.HTM' }

test('only HTML bookmarks are asked for widgets, in the given order', () => {
    const md = { id: 5, name: 'Readme', relative_path: 'README.md' }
    assert.deepEqual(widgetPickerBookmarks([other, md, null, html]), [other, html])
    assert.deepEqual(widgetPickerBookmarks(undefined), [])
})

test('groups keep bookmarks with widgets and mark the placed ones', () => {
    const byBookmark = {
        4: [
            // The backend always names a widget (its title, else the bookmark or file name).
            { path: 'twicc_widget.html', name: 'Sales board', span: 1, height: 'normal' },
            { path: 'twicc_widgets/kpi.html', name: 'KPI', span: 2, height: 'small' },
        ],
        7: [],
    }
    const groups = widgetPickerGroups([other, html, { id: 9, name: 'Unknown', relative_path: 'x.html' }], byBookmark, new Set(['4:twicc_widgets/kpi.html']))
    assert.deepEqual(groups, [{
        bookmarkId: 4,
        name: 'Sales',
        widgets: [
            { identity: '4:twicc_widget.html', path: 'twicc_widget.html', name: 'Sales board', span: 1, height: 'normal', placed: false },
            { identity: '4:twicc_widgets/kpi.html', path: 'twicc_widgets/kpi.html', name: 'KPI', span: 2, height: 'small', placed: true },
        ],
    }])
})
