# GA6 night chart report

Assignment: `d56df6825d2fd15bfde42274`

Extracted 12 exact daily revenue values into `report.json` by an unattended AI agent (Claude Code, headless). Method and reproduction steps are in `extract.txt`.

The chart was a canvas line chart of daily revenue (D01-D12) whose exact whole-dollar values are shown only as small digit images in the tooltip. The images are embedded as base64 PNGs in the page's inline script, so I decoded them from chart.html, read the digits, and cross-checked each against the point's bucket height (bucket x 5000 USD). All 12 values were consistent.

Generated 2026-12-16T21:31:54+00:00.
