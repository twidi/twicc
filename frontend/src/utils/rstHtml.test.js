import test from 'node:test'
import assert from 'node:assert/strict'
import { codeFence, codeLanguage, rstLinkKind, tocEntries } from './rstHtml.js'

test('a link of an RST preview opens outside, jumps inside the document, or is dropped', () => {
    for (const href of ['https://example.com/a', 'http://example.com', '//example.com', 'mailto:a@example.com']) {
        assert.equal(rstLinkKind(href), 'external', href)
    }
    assert.equal(rstLinkKind('#install'), 'anchor')
    // A relative target would only move the application to a page that does not exist.
    for (const href of ['guide.rst', '../README.rst', '/projects', 'usage.html#run']) {
        assert.equal(rstLinkKind(href), 'none', href)
    }
})

test('the language of a docutils literal block is read from its classes', () => {
    assert.equal(codeLanguage(['code', 'python', 'literal-block']), 'python')
    assert.equal(codeLanguage(['code', 'literal-block']), '')
    // A plain `::` block is not a code block.
    assert.equal(codeLanguage(['literal-block']), null)
})

test('the fence of a code block is longer than any fence inside it', () => {
    assert.equal(codeFence('print(1)\n', 'python'), '```python\nprint(1)\n```')
    assert.equal(codeFence('```\ninner\n````', 'md'), '`````md\n```\ninner\n````\n`````')
})

test('the table of contents lists the headings with their level and their text', () => {
    const heading = (tagName, textContent) => ({ tagName, textContent })
    assert.deepEqual(
        tocEntries([heading('H1', ' Title '), heading('H2', 'Two\n  lines'), heading('H3', '')]),
        [{ level: 1, text: 'Title' }, { level: 2, text: 'Two lines' }, { level: 3, text: '' }],
    )
})
