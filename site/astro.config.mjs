import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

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
  },
  devToolbar: { enabled: false },
  integrations: [
    sitemap({ filter: (page) => !page.includes('/app/') }),
  ],
});
