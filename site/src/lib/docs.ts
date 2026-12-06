import { getCollection, type CollectionEntry } from 'astro:content';

export type Doc = CollectionEntry<'docs'>;

export const DOCS_ROOT = '/app/docs/';

export function docUrl(doc: Doc): string {
  return `${DOCS_ROOT}${doc.id}/`;
}

export function isAdr(doc: Doc): boolean {
  return doc.id.startsWith('adr/');
}

/** Top-level sections (architecture, auth & security, ...) in nav order. */
export async function getSections(): Promise<Doc[]> {
  const docs = await getCollection('docs', (doc) => !isAdr(doc));
  return docs.sort((a, b) => (a.data.order ?? 99) - (b.data.order ?? 99) || a.id.localeCompare(b.id));
}

/** Architecture decision records, by number. */
export async function getAdrs(): Promise<Doc[]> {
  const adrs = await getCollection('docs', isAdr);
  return adrs.sort((a, b) => a.id.localeCompare(b.id));
}

/** "adr/0003-bff-session-cookie" -> "0003". */
export function adrNumber(doc: Doc): string {
  return doc.id.slice('adr/'.length).split('-')[0];
}
