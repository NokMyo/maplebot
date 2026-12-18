# Dashboard refresh v1.2.1 — approved UI

The owner reviewed the five mockups and asked to implement them. The existing Discord embeds (rather than image-rendered cards or a new UI framework) are the chosen approach, retaining accessible text and live links.

- Server B: login separately, worlds arranged as two compact inline columns with world name above status/ping, legend below with a compact observed-channel qualifier, no normal attribution footer. The title links to the provider. Keep unknown/stale/down semantics and failure warning.
- Sunday: prominent status, Korean date and separate time, official link above original full embed image; preserve official posters up to the platform's ten-embed limit and signal additional images; previous-event/empty fallback. Discord controls image dimensions.
- Maintenance: compact status/date, start and planned end side by side, progress and relative time separated, official notice link. Do not infer actual completion from planned times.
- Event: short headings '곧 종료', '진행 중', '진행 예정'; name/link above date, extra blank space between rows. Keep existing eligibility and deadline order.
- Patch: recent three grouped versions old-to-new, latest at bottom with only latest marker and blue color; older gray. Shorter date and heading/link layout; preserve multiple notices, available summaries, and failure warnings; explicit official-list fallback when oversized links cannot fit.
- No new dependencies, database changes, commands, scraping changes, or interval changes. Update VERSION and README. Verify real embed payloads and full suite; publish atomic commit to main without overwriting concurrent changes.
- Discord client determines actual inline layout, image dimensions and theme colors. Sample data is never sent to live boards.
