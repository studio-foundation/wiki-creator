# CLAUDE.md — .studio/

Studio config & providers. Moved verbatim from the root CLAUDE.md Gotchas section so it loads only when working under `.studio/`.

## Gotchas

- `.studio/config.yaml` and `.studio/runs/` must not be committed. **`defaults`
  in that file drives every LLM stage except the verdict agents**
  (`section-filter`, `alias-adjudication`, `entity-status`, `entity-affiliation`,
  `entity-species`, `place-facts`, `person-facts`, `org-facts`, `relation-reconciliation`), which pin `provider: claude-code` / `model:
  claude-haiku-4-5` in their own agent yaml (STU-624): each is a
  strict-JSON verdict, some over a large roster/section list, and a small local model
  (`mistral:7b-instruct`, the current gitignored default) loses their output
  contract on big books — echoes the input, apologises, emits degenerate tokens —
  and thrashes all 3 RALPH attempts, so its safe default engages and the feature
  silently vanishes on that book. The high-volume per-item map fan-outs
  (`chapter-summaries`, `discover-relationships`, `classify-relationships`) keep
  the cheap local default — that is where the usage win lives.
  Every accuracy figure recorded in this file was measured on `claude-haiku-4-5`,
  which is what the verdict agents now pin. `--provider X` still overrides
  every agent (e.g. `--provider mock` for tests). Since `config.yaml` is
  gitignored, the committed `.studio/config.example.yaml` is the only
  referenceable statement of the default; keep the two in step.
  **The SMART and BULK tiers are `.env`-settable** (`.env.example`): the verdict
  agents read `${STUDIO_SMART_PROVIDER:-claude-code}` /
  `${STUDIO_SMART_MODEL:-claude-haiku-4-5}` from their agent yaml, and
  `defaults` reads `${STUDIO_BULK_PROVIDER}` / `${STUDIO_BULK_MODEL}`, so a run
  can retarget either tier without editing a committed file. This needed
  Studio's agent-YAML env interpolation (studio#209): every run of the
  verdict agents failed on Studio ≤0.9.0 (`Provider not found:
  ${STUDIO_SMART_PROVIDER:-claude-code}`, the literal template passed through
  unresolved) — invisibly, because their on-failure behavior is the
  safe-default fallback (see "A Long Run Persists" in the root CLAUDE.md), so
  the run completed and just never got that verdict. **Fixed in Studio 0.10.0**
  — `curl -fsSL https://raw.githubusercontent.com/studio-foundation/studio/main/install.sh | sh`
  (or `studio upgrade` on an existing binary install) to pick it up; below that version these
  agents silently no-op. `--provider X` still
  overrides every tier at once, the flag path — unaffected by this.
- **The page writer has its own tier, PAGES (STU-2321).** `wiki-page-item` (every
  page, the synopsis, event pages and the series arc) reads
  `${STUDIO_PAGES_PROVIDER:-claude-code}` / `${STUDIO_PAGES_MODEL:-claude-haiku-4-5}`,
  so a run with BULK and SMART on a local model still writes its pages on Claude.
  Measured on *Cien años de soledad* (2026-12-13), five pages read side by side: about
  7 factual errors on the local model (wrong kinship, an inverted actor, an invented
  relation), about 2 on Haiku, and `gt-validate` flagged none of the local ones.
  Set `STUDIO_PAGES_*` to a local model to run the whole build locally.
- **Map fan-out concurrency is `.env`-settable too (STU-2028).** The three BULK
  fan-outs (`chapter-summaries`, `discover-relationships`,
  `classify-relationships`) read `concurrency:
  ${STUDIO_BULK_CONCURRENCY:-4}`, `wiki-pages` reads `${STUDIO_PAGES_CONCURRENCY:-4}`; the seven SMART ones (the entity trio's
  `*-verdicts`, `place-facts-verdicts`, `person-facts-verdicts`, `org-facts-verdicts` and `relation-reconciliation-verdicts`) read
  `${STUDIO_SMART_CONCURRENCY:-4}` — each follows its agent's provider tier.
  Unset, hosted runs keep 4. A single-slot local provider needs `1`: measured
  2026-10-07 regenerating 24 wiki pages on a local gemma4 at ~16-18k-token
  prompts, `4` gave 2 successes and 26 six-minute provider timeouts in 44 min,
  `1` gave 60/60 requests and every page written. Pipeline-YAML interpolation
  is Studio ≥ 0.31.0 (STU-2149), and only `concurrency` / `timeout_ms` resolve
  there; a non-integer value fails the pipeline at load.
