import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import { z } from 'astro/zod';

// Add a post: create src/content/posts/<slug>.md with this frontmatter.
const posts = defineCollection({
  loader: glob({ pattern: '**/*.md', base: './src/content/posts' }),
  schema: z.object({
    title: z.string(),
    summary: z.string(),
    date: z.coerce.date(),
    updated: z.coerce.date().optional(),
    tags: z.array(z.string()).default([]),
    draft: z.boolean().default(false),
  }),
});

// Developer docs and ADRs: Markdown in the repo's top-level docs/ (readable on GitHub too),
// rendered behind the /app/ sign-in at /app/docs/. README.md and _-prefixed files are GitHub-only.
const docs = defineCollection({
  loader: glob({ pattern: ['**/*.md', '!**/README.md', '!**/_*'], base: '../docs' }),
  schema: z.object({
    title: z.string(),
    summary: z.string(),
    /** Position in the docs nav (sections only). */
    order: z.number().optional(),
    // ADRs only (docs/adr/NNNN-*.md).
    status: z.enum(['Proposed', 'Accepted', 'Deprecated', 'Superseded']).optional(),
    date: z.coerce.date().optional(),
    supersededBy: z.string().optional(),
  }),
});

export const collections = { posts, docs };
