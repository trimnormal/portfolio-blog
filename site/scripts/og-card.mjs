// Renders the social share card (Open Graph image) used by LinkedIn, Slack, iMessage, etc.
//   node scripts/og-card.mjs   ->  public/images/og-card.png (1200x627, LinkedIn's recommended size)
// Re-run after changing the text below or the headshot, then commit the PNG.
import sharp from 'sharp';
import { fileURLToPath } from 'node:url';

const W = 1200;
const H = 627;
const PHOTO = 230;
const root = (p) => fileURLToPath(new URL(`../${p}`, import.meta.url));

const svg = `
<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}">
  <rect width="100%" height="100%" fill="#fffff8"/>
  <rect x="24" y="24" width="${W - 48}" height="${H - 48}" fill="none" stroke="#888" stroke-width="3"/>
  <rect x="32" y="32" width="${W - 64}" height="${H - 64}" fill="none" stroke="#888" stroke-width="1"/>

  <text x="80" y="150" font-family="Times New Roman, Times, serif" font-size="64" font-weight="bold" fill="#111">zacharycorbishley.com</text>
  <text x="80" y="205" font-family="Times New Roman, Times, serif" font-size="34" font-style="italic" fill="#555">a cloud &amp; AI engineer's notebook</text>
  <line x1="80" y1="240" x2="${W - 80}" y2="240" stroke="#888" stroke-width="2"/>

  <text font-family="Times New Roman, Times, serif" font-size="34" fill="#111">
    <tspan x="80" y="310">Notes on AWS, infrastructure as code,</tspan>
    <tspan x="80" y="356">and building with LLMs and agents.</tspan>
  </text>
  <text x="80" y="420" font-family="Times New Roman, Times, serif" font-size="30" fill="#0000ee" text-decoration="underline">Read the blog &#187;</text>

  <text x="80" y="${H - 72}" font-family="Courier New, Courier, monospace" font-size="24" fill="#555">[ home | blog | tags | search | about | rss ]</text>
  <text x="${W - 80}" y="${H - 72}" text-anchor="end" font-family="Courier New, Courier, monospace" font-size="20" fill="#555">best viewed in any browser</text>
</svg>`;

const photo = await sharp(root('public/images/headshot.jpg'))
  .resize(PHOTO, PHOTO, { fit: 'cover', position: 'attention' })
  .extend({ top: 4, bottom: 4, left: 4, right: 4, background: '#888' }) // ridge-ish frame
  .toBuffer();

await sharp(Buffer.from(svg))
  .composite([{ input: photo, left: W - 80 - PHOTO - 8, top: 280 }])
  .png({ compressionLevel: 9 })
  .toFile(root('public/images/og-card.png'));

console.log('wrote public/images/og-card.png');
