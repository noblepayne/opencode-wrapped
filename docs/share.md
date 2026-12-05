# Posting it

The card is a 1200×675 PNG. It scales with the window and reflows into a stacked layout below 900 px wide.

## Make your own

```sh
nix run github:noblepayne/opencode-wrapped#open
```

That renders the share-safe page and opens it. Press **Copy PNG** or **Download PNG**. No Chromium
in the closure, and no screenshot tool.

Prefer the file without a click:

```sh
nix run github:noblepayne/opencode-wrapped#card -- --share --out card.png
```

The `card` app carries Chromium, which draws the HTML. From a checkout, the same command works if
Chrome or Chromium is on `PATH`:

```sh
python3 wrapped.py card --share --out card.png
```

If a browser blocks the buttons, capture the `#card` node in devtools at a window at least 1200 wide.

`--share` is not optional for something public. Projects become `project-N`, private model ids
become `private-model-N`, and custom tool names become `custom-tool-N`; public tool and provider
names stay. `--strict` also hides tool names and omits provider detail.

The page below the card lists project names unless you passed `--share`. The card only carries them
with `--projects`, which is refused with `--share`. `--mask GLOB` hides matching repositories as
`private-project-N` while keeping their token totals.

## What not to post

- A screenshot of the page below the card, unless it came from `--share`.
- The cost split, unless you want to explain what "allowance" means. It is an estimate.
- Anything from a work machine before checking the project labels.

## Alt text

For `assets/card.png`:

> A cream card titled "opencode wrapped, 2026, 238 days", with a large 36.6B and tokens beside it.
> Beneath: 100 models and 201,414 tool calls. A bar reads 93.4% of tokens are cache reads, 34.2B of
> 36.6B. A daily grid runs April through December, densest in October and November. Five models are
> ranked by tokens and share, then five tools by calls. A footer reads 3,543 sessions, 221 active
> days, a 54-day streak, peak 14:00 local, and busiest 2026-11-02; at the right,
> "$ nix run github:noblepayne/opencode-wrapped".
