// Which release (or commit) this build of the site came from, for the footer.
// CI passes SITE_RELEASE / SITE_COMMIT (see .github/workflows/deploy.yml); local builds ask git.
// Values are checked against the CalVer tag / commit formats before they go into a link.
import { execSync } from 'node:child_process';

const REPO = 'https://github.com/trimnormal/portfolio-blog';
const RELEASE = /^v\d{4}\.\d{2}\.\d{2}(\.\d+)?$/; // vYYYY.MM.DD or vYYYY.MM.DD.N (release.yml)
const COMMIT = /^[0-9a-f]{40}$/;

function git(args: string): string {
  try {
    return execSync(`git ${args}`, { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim();
  } catch {
    return '';
  }
}

const commit = [process.env.SITE_COMMIT, git('rev-parse HEAD')].find((c) => c && COMMIT.test(c)) ?? '';
const release =
  [process.env.SITE_RELEASE, ...(commit ? git(`tag --points-at ${commit}`).split('\n') : [])].find(
    (t) => t && RELEASE.test(t),
  ) ?? '';

export const buildDate = new Date().toISOString().slice(0, 10);
export const sourceUrl = REPO;
export const builtFrom: { label: string; href: string } | null = release
  ? { label: release, href: `${REPO}/releases/tag/${release}` }
  : commit
    ? { label: commit.slice(0, 7), href: `${REPO}/commit/${commit}` }
    : null;
