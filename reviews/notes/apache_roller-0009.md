# apache_roller-0009 — systematic problems

Batch outcome: 11/11 valid, 3 confirmed, 8 corrected. txscan run referenced: 0c29234f0183.

- **Nested already-catalogued region, one level further than previously reported.** `WeblogRemove.remove`
  (key `2c486ea0a00d`) calls `JPAWeblogManagerImpl.removeWeblog` -> `removeWeblogContents`, which is itself
  a separately catalogued programmatic-region (`931454b97bbb`, reviewed in batch apache_roller-0001) with
  its own flush()es, including one via a *second* nested region (`JPAMediaFileManagerImpl.removeMediaFileDirectory`,
  `570c32444b0e`). The walk from `WeblogRemove.remove` pulled in all 36 operations of both nested regions;
  only `strategy.remove(weblog)` (op 9) is genuinely this root's own unit. Same class of bug as the
  "region-in-region" issue from apache_roller-0001, confirming it recurs through at least two levels of
  nesting and across different call chains (struts action -> manager -> manager), not just the
  `upgradeFileStorage`/`upgradeUploadsDir` family already reported.
- **Reads inside the region-root method itself, before its own first write, are still "outside the
  unit."** Calibration already states the unit begins at the first write, but every programmatic-region
  in this batch that calls a helper (`saveWeblogCategory`, `saveWeblogEntry`, `removeWeblogEntry`) shows the
  same shape: the helper's own leading existence/lookup reads (`getWeblogCategory(id)` existence check,
  `isDuplicateWeblogCategoryName`, `getComments`) run via `getEntityManager(false)` *before* the helper's own
  first required-tx write, even though the draft's "region begins here" marker sits on the call into the
  helper, one frame higher. Corrected in `347f07aea214`, `ac37c80e32b4`, `9f84145a3b4b`, `fafbdc3f8af3`,
  `2eb8cd72e690` (5 of 8 corrections in this batch). Worth stating in `docs/review-rules.md` or
  calibration explicitly: the lazy-begin boundary can start *inside* the marked method, not only at its
  call site.
- **`conditional` is AND-merged across call paths, so a write merged from an unconditional path plus a
  conditional one should not carry the flag — but the extractor sometimes only discovers the conditional
  path.** `CategoryCollection.deleteEntry`'s weblog persist (`da0775c1a52a`, op 3) is reached both from
  `moveWeblogCategoryContents` (JPAWeblogEntryManagerImpl.java:134, conditional on the Blogger-API category)
  and unconditionally from `removeWeblogCategory`'s own `saveWeblog` call (:400); the Code section only
  shows the first, so the op keeps a `conditional` flag it would lose if the second path were merged in.
  Likely same root cause as the `checkPermission`/`instanceof` issue from apache_roller-0004: the walk
  does not always find every call site reaching a shared leaf method (here `JPAPersistenceStrategy.store`).
- Confirms calibration's "flush() then refresh()" and "second write after flush()" patterns recur exactly
  as documented: `MediaCollection.postMedia` -> `JPAMediaFileManagerImpl.createMediaFile` (`3ff828930f33`)
  needed both its `strategy.refresh` (op 2) and its `saveWeblog` (op 3) removed, both occurring after
  `roller.flush()` at JPAMediaFileManagerImpl.java:207. No new fix needed; recorded only as confirmation
  the pattern is still present after the 0001/0003 fix rounds.
