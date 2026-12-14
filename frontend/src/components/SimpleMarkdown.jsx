import React from 'react'

// Renders the small Markdown subset LLMs emit (bold, inline code, headings,
// bullet and numbered lists) as React elements. No HTML is injected, so model
// output can never become markup.
function inline(text, keyPrefix) {
  const parts = []
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s](?:[^*]*[^*\s])?\*)/g
  let last = 0, m, i = 0
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index))
    const tok = m[0]
    const key = `${keyPrefix}-${i++}`
    parts.push(tok.startsWith('**') ? <strong key={key}>{tok.slice(2, -2)}</strong>
      : tok.startsWith('`') ? <code key={key}>{tok.slice(1, -1)}</code>
        : <em key={key}>{tok.slice(1, -1)}</em>)
    last = m.index + tok.length
  }
  if (last < text.length) parts.push(text.slice(last))
  return parts
}

export default function SimpleMarkdown({ text = '' }) {
  const blocks = []
  let list = null
  const flush = () => { if (list) { blocks.push(list); list = null } }
  text.split('\n').forEach((raw, idx) => {
    const line = raw.trim()
    if (!line) { flush(); return }
    const bullet = line.match(/^[-*•]\s+(.*)$/)
    const numbered = line.match(/^\d+[.)]\s+(.*)$/)
    if (bullet || numbered) {
      const type = bullet ? 'ul' : 'ol'
      if (!list || list.type !== type) { flush(); list = { type, items: [] } }
      list.items.push(inline((bullet || numbered)[1], `li${idx}`))
      return
    }
    flush()
    const heading = line.match(/^#{1,6}\s+(.*)$/)
    blocks.push(heading
      ? { type: 'h', content: inline(heading[1], `h${idx}`) }
      : { type: 'p', content: inline(line, `p${idx}`) })
  })
  flush()
  return <div className="md">{blocks.map((b, i) => {
    if (b.type === 'ul') return <ul key={i}>{b.items.map((it, j) => <li key={j}>{it}</li>)}</ul>
    if (b.type === 'ol') return <ol key={i}>{b.items.map((it, j) => <li key={j}>{it}</li>)}</ol>
    if (b.type === 'h') return <p key={i} className="md-h">{b.content}</p>
    return <p key={i}>{b.content}</p>
  })}</div>
}
