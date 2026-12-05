# opencode-wrapped

A year-in-review for your OpenCode sessions, built from the local database: a shareable 1200×675 card, a readable HTML page, and the JSON behind both.

![The share card](assets/card.png)

It reads the store offline, without an account, and writes nothing back.

## What you get

- **A card**: a 1200×675 PNG for a post or a chat. Total tokens, cache share, a daily heatmap, the top five models and the top five tools. It scales with the window and reflows below 900 px.
- **A page**: the card on top, then months, activity, models with their provider split, tools, projects, the token source split, and compactions.
- **JSON**: the same numbers, if you want to draw something else.

## Requirements

An OpenCode store and Python 3.10+ (or Nix). The main store must be v2; a v1 store can be merged with `--legacy-store`. The database is opened read-only and the tool makes no network calls. Your OpenCode config is read only to resolve model aliases.

## Run

Print the report:

```sh
nix run github:noblepayne/opencode-wrapped
```

Make the card, two ways:

```sh
nix run github:noblepayne/opencode-wrapped#open
```

Opens the page in your browser. Press **Copy PNG** or **Download PNG** there. This app has no browser dependency of its own.

```sh
nix run github:noblepayne/opencode-wrapped#card -- --out card.png
```

Writes the 1200×675 PNG directly. This app carries Chromium, which is what draws the HTML.

From a checkout, with no third-party packages:

```sh
git clone https://github.com/noblepayne/opencode-wrapped
cd opencode-wrapped && python3 wrapped.py
```

`python3 wrapped.py card` works the same as `#card` if Chrome or Chromium is on `PATH`. `--demo` uses a fixed sample, so you can see the layout without a store.

## Scope

The report covers one calendar year by default: the year of your newest session. `--year 2025` picks another; `--all` covers the whole store.

`--legacy-store PATH` adds a v1 store for the months before the v2 database. It accepts the JSON `storage/` directory, its `.tar.gz`, or a v1 or hybrid SQLite database. Repeatable. Read only. A session present in both stores is taken from v2.

## Privacy

| Flag | Effect |
| --- | --- |
| `--share` | Projects become `project-N`, private model ids become `private-model-N`, and custom tool names become `custom-tool-N`. Public tool and provider names stay; a non-public provider is shown as `private`. |
| `--share --strict` | Also hides tool names as `custom-tool-N` and omits the per-model provider split. |
| `--mask GLOB` | Hides matching repositories as `private-project-N`, keeping their token totals. Repeatable; shell-style globs. |
| `--projects` | Put the top three project names on the card. Refused with `--share`. |

- Project labels are directory basenames by default, never full paths.
- Share-mode JSON includes `"redacted": true`.
- Redaction happens while statistics are generated. The text and HTML renderers do not make unredacted JSON safe to share.

## The JSON

`python3 wrapped.py stats` prints it. `--out FILE` works for any command.

- A key is never `null`. Optional keys are omitted when the value is unknown; a present key always has the type in `contract.json`.
- An empty scope has no `range`, no `busiest_day` and no `peak_hour`, rather than invented values.
- `by_source` is absent unless you pass `--cost`.
- A session with no timestamp cannot be attributed to a calendar year, so it appears only with `--all`.

## Cost, optionally

`--cost` adds a split by billing source. It is off by default: the store records accounting cost, not cash.

| Source | Rule |
| --- | --- |
| Local | Provider name contains `local`, `ollama`, `lmstudio`, `vllm`, `thunder`, `muse` or `llamacpp`. |
| Allowance | `opencode-go` with a recorded cost. |
| Paid | A recorded cost on any other provider. Cash and credit balance look the same in the store. |
| Free | No recorded cost. |
| Unknown | Model metadata unusable. |

There is no per-provider price table. The recorded cost already says whether a model was free, and the rule works for providers this tool has never seen.

## Limits

- Days and hours are local to the machine that ran it, so two machines can disagree about "busiest day".
- Two v2 stores are not merged. One run reads one v2 database, plus any `--legacy-store` paths.

## License

MIT.
