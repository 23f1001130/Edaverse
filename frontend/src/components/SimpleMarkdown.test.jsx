import { render } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import SimpleMarkdown from './SimpleMarkdown.jsx'

describe('SimpleMarkdown', () => {
  it('renders bold, code and lists without raw asterisks', () => {
    const { container } = render(<SimpleMarkdown text={'**North** leads.\n\n- **East** – no `sales`\n- West – 95\n\n1. Fix nulls'} />)
    expect(container.querySelector('strong').textContent).toBe('North')
    expect(container.querySelectorAll('ul li')).toHaveLength(2)
    expect(container.querySelector('ol li').textContent).toBe('Fix nulls')
    expect(container.querySelector('code').textContent).toBe('sales')
    expect(container.textContent).not.toContain('**')
  })

  it('renders italics but leaves multiplication alone', () => {
    const { container } = render(<SimpleMarkdown text={'The *churn* file. Try a * b and `x * y`.'} />)
    expect(container.querySelector('em').textContent).toBe('churn')
    expect(container.textContent).toContain('a * b')
    expect(container.querySelector('code').textContent).toBe('x * y')
  })

  it('never turns model output into HTML', () => {
    const { container } = render(<SimpleMarkdown text={'<img src=x onerror=alert(1)> **<b>hi</b>**'} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).toContain('<img src=x onerror=alert(1)>')
  })
})
