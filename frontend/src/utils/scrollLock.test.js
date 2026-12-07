import test from 'node:test'
import assert from 'node:assert/strict'
import { lockScroll } from './scrollLock.js'

function scroller({ top = 100, left = 0, overflowY = 'auto', ownerDocument } = {}) {
    return Object.assign(new EventTarget(), { scrollTop: top, scrollLeft: left, style: { overflowX: '', overflowY }, ownerDocument })
}

test('a locked container hides its overflow and undoes a scroll the browser applies', () => {
    const list = scroller()
    const lock = lockScroll([list])
    assert.equal(list.style.overflowY, 'hidden')
    assert.equal(list.style.overflowX, 'hidden')
    list.scrollTop = 160
    list.dispatchEvent(new Event('scroll'))
    assert.equal(list.scrollTop, 100, 'a scroll event restores the position')
    list.scrollTop = 175
    list.scrollLeft = 30
    lock.keep()
    assert.equal(list.scrollTop, 100, 'keep() restores it too (a touch move)')
    assert.equal(list.scrollLeft, 0)
    lock.release()
    assert.equal(list.style.overflowY, 'auto', 'the overflow comes back')
    assert.equal(list.style.overflowX, '')
    list.scrollTop = 300
    list.dispatchEvent(new Event('scroll'))
    assert.equal(list.scrollTop, 300, 'a released container scrolls freely')
})

test('scrollBy moves a locked container on purpose, and the lock keeps the new position', () => {
    const list = scroller()
    const lock = lockScroll([list])
    assert.equal(lock.scrollBy(list, 0, 24), true)
    assert.equal(list.scrollTop, 124)
    list.scrollTop = 200
    list.dispatchEvent(new Event('scroll'))
    assert.equal(list.scrollTop, 124, 'the purposeful position is the new pin')
    lock.release()
    assert.equal(list.scrollTop, 124, 'released where the drag left it')
})

test('scrollBy reports a container that cannot move', () => {
    const list = scroller()
    Object.defineProperty(list, 'scrollTop', { get: () => 0, set() {} })
    const lock = lockScroll([list])
    assert.equal(lock.scrollBy(list, 0, -10), false)
    lock.release()
})

test('the page listens on its document, where its scroll events fire', () => {
    const doc = new EventTarget()
    const page = scroller({ ownerDocument: doc, overflowY: '' })
    doc.scrollingElement = page
    const lock = lockScroll([page, page, null])
    page.scrollTop = 140
    doc.dispatchEvent(new Event('scroll'))
    assert.equal(page.scrollTop, 100)
    lock.release()
    assert.equal(page.style.overflowY, '')
    page.scrollTop = 140
    doc.dispatchEvent(new Event('scroll'))
    assert.equal(page.scrollTop, 140)
})
