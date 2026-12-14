# apache_roller-0008 — systematic problems

Batch outcome: 20/20 valid, 13 confirmed, 7 corrected.

- **Region-in-region nesting, two levels deep.** `ThemeEdit.save` (key `c6d4c7cfebe9`) calls
  `ThemeManagerImpl.importTheme` (ThemeEdit.java:140), which is itself already catalogued as a
  separate programmatic region (`3e038428fbf9`, batch apache_roller-0002) that commits several
  times on its own (one flush per created directory/file, plus `createThemeMediaFile` and
  `updateThumbnail`'s own internal flushes). The extractor's walk into `importTheme` does not stop
  at that nested region root, so `ThemeEdit.save`'s draft picked up 8 of its 11 operations
  (WeblogTemplate/CustomTemplateRendition/MediaFile reads and writes) from the nested region. This
  is the same class of bug reviews/notes/apache_roller-0001.md already reported for
  `upgradeFileStorage`/`upgradeUploadsDir`, just one call deeper (editor action -> theme import ->
  per-resource flushes); worth noting since it shows the pattern recurs through ordinary UI
  entry points, not only maintenance/upgrade code.
- **`strategy.store(Object)` pulling in writes from an unrelated, same-named call site.**
  `TemplateEdit.save` (key `0905891cc39d`) was drafted with a `CustomTemplateRendition` write
  (op 4) that has no path from this root at all: `TemplateEdit.save` only reaches
  `JPAWeblogManagerImpl.saveTemplate` (WeblogTemplate) and `saveWeblog` (Weblog); the
  `CustomTemplateRendition` write only happens via `StylesheetEdit`'s unrelated
  `saveTemplateRendition` call sites elsewhere in the app. Because `JPAPersistenceStrategy.store`
  takes a generic `Object` and the extractor infers the entity per call site globally rather than
  per reachable path, it attached an unreachable entity/table pair to this transaction. Different
  from calibration's note that `strategy.store`/`strategy.remove` *lose* the table for
  Object-typed arguments — here the table is present but wrong for this specific root. Likely the
  same root cause (the extractor resolves the generic sink's effects once, not per caller), so a
  fix would need per-call-site static type narrowing at the `store`/`remove` sink, same as the
  `checkPermission` instanceof-branch fix reviews/notes/apache_roller-0004.md already asked for.
- Two drafts (`Templates.remove` key `4a24b90b4e1b`, `WeblogConfig.save` key `ee9fb472cd78`) call a
  `getTemplate(weblog, id)` / `getWeblogCategory(weblog, id)` lookup whose `getSingleResult()` has
  no `<-- DB R` marker in the draft at all, unlike every other structurally identical
  `JPAWeblogManagerImpl`/`JPAWeblogEntryManagerImpl` lookup method in this batch. Did not matter for
  either verdict (both reads sit before the lazy transaction begin anyway), but the missing marker
  itself looks like a gap in the extractor's DB-call detection for this specific pair of methods.
