# Developer docs

How zacharycorbishley.com and the family apps are built, secured and deployed. The same files
render on the site at **`/app/docs/`** (behind the family sign-in), with cross-links resolved.

| Section | What's in it |
| --- | --- |
| [Architecture](./architecture.md) | Request paths, components, data model, the household assistant |
| [Auth & security](./auth-and-security.md) | Sign-in, the session cookie, the edge gate, API checks, headers, CI permissions, privacy |
| [Build & deployment](./build-and-deploy.md) | Local dev, CI, releases, site and Terraform deploys, runbooks |
| [HTTP API reference](./api.md) | Every `/api/*` route, the agent's HTTP and WebSocket protocols |
| [Architecture decisions](./adr/README.md) | ADRs: why things are the way they are |

## Writing docs

- One Markdown file per section, with `title`, `summary` and `order` frontmatter.
- Link to other docs and to code with **repo-relative paths** (`./api.md#kitchen`,
  `../api/src/familyapi/handler.py`). They work on GitHub, and the site rewrites them to
  `/app/docs/...` and GitHub URLs (`site/src/lib/rehype-doc-links.mjs`).
- No inline HTML styles or scripts: the site's CSP blocks them. ASCII diagrams in fenced code
  blocks render fine everywhere.
- `api.md` is checked against the router: `api/tests/test_docs.py` fails if a route in
  `handler.py`'s `ROUTES` is missing from the reference, or the reference lists one that's gone.
- `README.md` and `_`-prefixed files are GitHub-only and not rendered on the site.
