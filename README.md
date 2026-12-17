# GA6 night chart report

Assignment: `d56df6825d2fd15bfde42274`

Extracted 12 exact daily revenue values into `report.json` by an unattended AI agent (Claude Code, headless). Method and reproduction steps are in `extract.txt`.

The chart was a canvas line chart of daily USD revenue for 12 date codes (D01-D12). The exact values are not in the DOM as text. They are base64 PNG images of the digits, embedded in the page's `points` array. I decoded each image with a small Node script and read the digits, then cross-checked them against the coarse bucket heights. The previous report's values matched, so the earlier grading error was a server-side redirect error and not a data problem.

Generated 2026-12-17T00:11:19+00:00.
