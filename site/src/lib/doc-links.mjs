// Sätteri (Astro's Markdown processor) HAST plugin for the developer docs: repo docs/, served at /app/docs/.
// Docs link to each other and to code with repo-relative paths, which work on GitHub:
//   ./adr/0002-single-cloudfront-distribution-free-plan.md#consequences -> /app/docs/adr/0002-single-cloudfront-distribution-free-plan/#consequences
//   ../api/src/familyapi/handler.py -> https://github.com/<repo>/blob/main/api/src/familyapi/handler.py
// Only files under docs/ are touched; blog posts are left alone.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const EXTERNAL = /^([a-z][a-z0-9+.-]*:|\/|#)/i; // absolute URL, site-rooted or same-page

/** Where a repo-relative link in `sourceFile` should point on the site, or null to leave it. */
export function docHref(href, sourceFile, { repoRoot, repo, branch = 'main' }) {
  const docsRoot = path.join(repoRoot, 'docs');
  if (!sourceFile.startsWith(docsRoot + path.sep) || EXTERNAL.test(href)) return null;
  const [target, hash] = href.split('#');
  const anchor = hash ? `#${hash}` : '';
  const resolved = path.resolve(path.dirname(sourceFile), decodeURI(target));
  if (resolved.startsWith(docsRoot + path.sep) && resolved.endsWith('.md')) {
    const id = path.relative(docsRoot, resolved).slice(0, -'.md'.length).split(path.sep).join('/');
    const page = id === 'README' ? '' : id.endsWith('/README') ? `${id.slice(0, -'README'.length)}` : `${id}/`;
    return `/app/docs/${page}${anchor}`;
  }
  if (resolved.startsWith(repoRoot + path.sep)) {
    return `${repo}/blob/${branch}/${path.relative(repoRoot, resolved).split(path.sep).join('/')}${anchor}`;
  }
  return null;
}

export function docLinks({ repo, branch = 'main' }) {
  const repoRoot = path.resolve(process.cwd(), '..');
  return {
    name: 'doc-links',
    element: {
      filter: ['a'],
      visit(node, ctx) {
        const href = node.properties?.href;
        if (typeof href !== 'string' || !ctx.fileURL) return;
        const next = docHref(href, fileURLToPath(ctx.fileURL), { repoRoot, repo, branch });
        if (next !== null) ctx.setProperty(node, 'href', next);
      },
    },
  };
}
