import { StrictMode } from 'react';
import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import MarkdownContent, { extractMarkdownHeadings } from './MarkdownContent';

describe('MarkdownContent', () => {
  it('keeps heading ids aligned with TOC metadata under StrictMode', () => {
    const content = '# 标题一\n\n正文\n\n## 标题二\n\n```md\n# 代码里的井号不是标题\n```\n\n### 标题三';
    const { container } = render(
      <StrictMode>
        <MarkdownContent content={content} />
      </StrictMode>,
    );

    const domIds = Array.from(container.querySelectorAll('h1,h2,h3')).map((el) => el.id);
    const tocIds = extractMarkdownHeadings(content).map((heading) => heading.id);
    expect(domIds).toEqual(['section-1', 'section-2', 'section-3']);
    expect(domIds).toEqual(tocIds);
    expect(container.textContent).toContain('代码里的井号不是标题');
  });
});
