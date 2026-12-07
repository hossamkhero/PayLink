# Contributing

## Branches

Branch off `master`, named after you and what you're building:

```
<github-username>/FR-<n>-<short-name>     hossamkhero/FR-16-fee-calculation
<github-username>/<short-name>            hossamkhero/docs-conventions    (work with no FR)
```

Lowercase, hyphens, no spaces or brackets.

## Commits

Work on an FR names it, with the story's title in brackets:

```
FR-<n>(<title>): <what changed>           FR-16(fee calculation): add tiered internet fee
```

The title is the one in [requirements.md](docs/requirements.md) §3.0. Work tied to a story with no FR
uses its NFR (`NFR-4(new biller): ...` for US-08).

Work with no FR uses a type instead:

| Type | For |
|---|---|
| `feat:` | New code that isn't an FR on its own (shared helpers, interfaces) |
| `fix:` | A bug fix |
| `test:` | Tests only |
| `refactor:` | Same behaviour, cleaner code |
| `docs:` | Documentation and diagrams |
| `chore:` | Tooling, dependencies, CI, scaffolding |

### TDD commits

For test-first work, mark the step after the scope, so the history shows the failing test first
([TESTING.md](docs/TESTING.md)):

```
FR-16(fee calculation): red: tiered internet fee
FR-16(fee calculation): green: tiered internet fee
FR-16(fee calculation): cleanup: extract tier lookup
```

### AI

When an AI tool wrote more than half of a change, name it in the commit message (brief §5), for example
with a `Co-Authored-By:` line. Notable prompts go in [prompt-log.md](docs/prompt-log.md).

## Pull requests

- One pull request per branch, into `master`.
- Another teammate reviews every pull request before it's merged (brief §5). Don't merge your own.
- CI has to be green: lint, format, tests and the Docker build.
