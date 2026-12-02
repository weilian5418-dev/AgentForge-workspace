# Visual repair review — `repair-2026-12-02-f`

Date: 2026-12-02. Commit: `61c5a0a`. Mode: reference fixture, light, zh-CN, Asia/Shanghai.

## Verdict

**Not passed.** This run is an acceptance *evidence package*: capture + design overlay/diff + diagnostic ratios. It does **not** claim 12×5 visual pass or ≤0.5% regression gate.

## What was produced

| Path | Contents |
| --- | --- |
| `environment.json` | Capture metadata + `runId` |
| `current/2048/*.png` | All 12 pages @ 2048×1152 |
| `current/{1440,1280,1024,390}/*.png` | Sample pages 01/02/03/04/06/12 |
| `current/*.png` | Flat copies of 2048 (for `compare-reference`) |
| `diff-design/*-{diff,overlay}.png` + `report.json` | vs `visual/reference` |
| `anchors.json` / `states.json` | Region ratios + coverage gaps |

Capture: `CI=1 VISUAL_RUN_ID=repair-2026-12-02-f` → `e2e/reference.spec.ts` + `e2e/visual-multiview.spec.ts` → **37 passed**.

Diff: `node scripts/compare-reference.mjs --reference visual/reference --actual visual/repair-2026-12-02-f/current --out visual/repair-2026-12-02-f/diff-design` (diagnostic, no max-ratio).

## 2048 diagnostic ratios (full page)

| Page | Ratio | Hot notes |
| --- | ---: | --- |
| 01-overview | 7.06% | |
| 02-new-task | 6.33% | |
| 03-execution | **12.07%** | artifact 23.7%, composer 12.9% |
| 04-delivery-review | **13.12%** | content 14.3% |
| 05-task-library | 5.39% | |
| 06-inbox | 8.71% | |
| 07-executors | 5.99% | |
| 08-harness-profile | 5.78% | |
| 09-knowledge-library | 7.61% | |
| 10-knowledge-document | 7.23% | |
| 11-extensions | 6.18% | |
| 12-settings-system | 4.73% | lowest |

Shared header bands sit ~10–12% on every page — treat as shared shell/font raster vs generative PNG, not automatic geometry fail. Sidebar bands are lower (~3–4%).

## Multi-viewport

Sample set only (6 pages × 4 widths). Confirms capture under `data-visual-ready` without overflow fail in Playwright assertions. **Not** compared to design PNG. Remaining pages at 1440/1280/1024/390 and full state matrix are still open.

## Follow-ups (not claimed done)

1. Manual region walk on 03 artifact / 04 content / 06 approval using overlays.
2. Complete 12×5 if full matrix is required.
3. Optional: establish *implementation regression* baseline after human sign-off (separate from design PNG %).
4. State coverage (loading/empty/error/partial/permission) per page family.
