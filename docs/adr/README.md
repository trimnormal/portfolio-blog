# Architecture decision records

One short record per significant decision: context, decision, consequences, alternatives.
Rendered at `/app/docs/adr/`.

- Copy [`_template.md`](./_template.md) to the next number (`NNNN-kebab-title.md`).
- Write one when a choice would surprise a future reader, constrains later work, or was
  expensive to discover (quotas, plan limits, browser quirks).
- Don't rewrite accepted records. If a decision changes, add a new ADR, set the old one's
  `status: Superseded` and `supersededBy: adr/NNNN-…`.
- Write it as `Accepted`. The PR that introduces the change is the proposal: merging accepts it,
  closing the PR drops it. There's no `Proposed` status, and the site build (CI) rejects one.
- Check `main` for the next free number before opening the PR, and again after updating the branch.

Records 0002 to 0015 were written after the fact (December 2026) from the code, commit history
and the architecture posts, dated when each decision was made.
