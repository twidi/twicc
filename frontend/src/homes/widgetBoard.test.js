import { test } from 'node:test'
import assert from 'node:assert/strict'
import { boardBookmarkIds, isShownBoardModule, shownWidgetBookmarkIds } from './widgetBoard.js'

const widget = (key, bookmarkId, path = 'twicc_widget.html') => ({ key, type: 'widget', span: 1, widget: { bookmarkId, path } })

test('the board filter keeps the widgets of the filtered bookmarks only', () => {
    const ids = boardBookmarkIds([{ id: 3 }, { id: '7' }])
    assert.deepEqual([...ids], ['3', '7'])
    assert.equal(isShownBoardModule(widget('widget', 3), ids), true)
    assert.equal(isShownBoardModule(widget('widget-2', 7), ids), true)
    assert.equal(isShownBoardModule(widget('widget-3', 9), ids), false)
    // A non-widget module, or a widget without a target, is never shown on the board.
    assert.equal(isShownBoardModule({ key: 'projects', type: 'projects', span: 1 }, ids), false)
    assert.equal(isShownBoardModule({ key: 'widget-4', type: 'widget', span: 1 }, ids), false)
    assert.equal(isShownBoardModule(null, ids), false)
    assert.equal(boardBookmarkIds(null).size, 0)
})

test('the shown widgets give their distinct bookmark ids in module order', () => {
    const modules = [widget('widget', 5), widget('widget-2', 2), widget('widget-3', 5, 'twicc_widgets/a.html')]
    assert.deepEqual(shownWidgetBookmarkIds(modules), [5, 2])
    assert.deepEqual(shownWidgetBookmarkIds([]), [])
})
