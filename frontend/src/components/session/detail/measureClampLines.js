// MarkdownContent stacks these boxes vertically. Its .markdown-block wrappers
// use display: contents, so use the rendered box for geometry.
const markdownBlock = '.text-content > .markdown-content-wrapper > .markdown-body > .markdown-block'
const flowBoxes = [
    `${markdownBlock} > *`,
    `${markdownBlock} > :is(ol, ul) > li`,
    `${markdownBlock} > table > :is(thead, tbody, tfoot) > tr`,
    '.text-content > .markdown-content-wrapper > .markdown-raw',
].join(', ')
const proseBlocks = 'p, h1, h2, h3, h4, h5, h6, ol, ul, li, blockquote, .markdown-raw'
const proseElements = `${proseBlocks}, a, b, code, del, em, i, mark, s, small, span, strong`

function flowsDownTo(element, ancestor) {
    while (element !== ancestor && element.matches(proseElements)) element = element.parentElement
    return element === ancestor
}

function hiddenTextBranch(parent, text, bottom) {
    const box = parent.closest(flowBoxes)
    if (!box) return null
    // Inside ordinary prose the remaining lines follow this one, even when
    // the containing paragraph, list or quote starts above the cutoff.
    if (box.matches(proseBlocks) && flowsDownTo(parent, box)) return text
    if (box.getBoundingClientRect().top >= bottom) return text
    // A scrollable pre or a tall cell can pass the cutoff while its next
    // sibling is still visible. Resume the text walk after that branch.
    const branch = parent.closest('td, th, pre')
    return branch && box.contains(branch) && flowsDownTo(parent, branch) ? branch : null
}

// A whole-node Range materializes every wrapped line. Read long text in
// growing slices so the caller can stop after the visible prefix.
const firstSliceLength = 256
function* longTextRects(range, node) {
    let start = 0
    let end = firstSliceLength
    while (start < node.length) {
        range.setStart(node, start)
        range.setEnd(node, Math.min(end, node.length))
        yield* range.getClientRects()
        start = end
        end *= 2
    }
}

// Measure the first line even if attachments push it past the budget. When
// clipped, also find the last full line for the fade and the scroll anchor.
export function measureClampLines(el, overflowing) {
    const firstText = el.querySelector('.text-content')
    if (!firstText) return { firstLineBottom: null, lastLine: null }
    const bounds = el.getBoundingClientRect()
    let firstLineBottom = null
    let lastLine = null
    let line = null
    function recordLine() {
        firstLineBottom ??= line.bottom
        if (line.bottom <= bounds.height && (!lastLine || line.bottom > lastLine.bottom)) {
            lastLine = { ...line, trailingSpace: bounds.height - line.bottom }
        }
    }

    const range = document.createRange()
    const texts = document.createTreeWalker(el, NodeFilter.SHOW_ELEMENT, {
        acceptNode: node => node.classList.contains('text-content') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP,
    })
    // nextSibling skips the previous text subtree, including its unmeasured tail.
    texts.currentNode = firstText
    for (let text = firstText; text; text = texts.nextSibling()) {
        if (line && text.getBoundingClientRect().top >= bounds.bottom) break
        const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT, {
            acceptNode: node => (/\S/.test(node.data) && !node.parentElement?.closest('.markdown-toolbar, .markdown-toc')
                ? NodeFilter.FILTER_ACCEPT
                : NodeFilter.FILTER_SKIP),
        })
        for (let node = walker.nextNode(); node; node = walker.nextSibling()) {
            range.selectNodeContents(node)
            const rects = node.length <= firstSliceLength ? range.getClientRects() : longTextRects(range, node)
            let lineHeight
            let branch
            for (const rect of rects) {
                if (!rect.width || !rect.height) continue
                if (lineHeight === undefined) {
                    const style = getComputedStyle(node.parentElement)
                    lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.2
                }
                const center = rect.top + rect.height / 2 - bounds.top
                const top = Math.floor(center - lineHeight / 2)
                const bottom = Math.ceil(center + lineHeight / 2)
                // Keep all inline fragments of the current line together.
                if (line && center > line.top && center < line.bottom) {
                    line.top = Math.min(line.top, top)
                    line.bottom = Math.max(line.bottom, bottom)
                    continue
                }
                if (line) {
                    recordLine()
                    if (!overflowing) return { firstLineBottom, lastLine: null }
                    if (top >= bounds.height && branch === undefined) {
                        branch = hiddenTextBranch(node.parentElement, text, bounds.bottom)
                    }
                }
                line = { top, bottom }
                if (branch) break
            }
            if (branch === text) break
            if (branch) walker.currentNode = branch
        }
    }
    if (line) recordLine()
    return { firstLineBottom, lastLine }
}
