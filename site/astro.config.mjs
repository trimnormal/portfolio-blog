import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';
import { satteri } from '@astrojs/markdown-satteri';
import { docLinks } from './src/lib/doc-links.mjs';

export default defineConfig({
  site: 'https://zacharycorbishley.com',
  trailingSlash: 'always',
  build: {
    format: 'directory',
    // Keep CSS in files so the CSP can stay at style-src 'self'.
    inlineStylesheets: 'never',
  },
  // Plain monospace code blocks: fits the theme and avoids inline style attributes (CSP).
  markdown: {
    syntaxHighlight: false,
    // Developer docs (repo docs/) link with repo-relative paths; map them to site/GitHub URLs.
    processor: satteri({ hastPlugins: [docLinks({ repo: 'https://github.com/trimnormal/portfolio-blog' })] }),
  },
  devToolbar: { enabled: false },
  integrations: [
    sitemap({ filter: (page) => !page.includes('/app/') }),
  ],
});
