# apache_roller-0007 — systematic problems

All 22 transactions are the MediaFile editor family (EntryRemove, FolderEdit, Maintenance,
MediaFileAdd, MediaFileBase, MediaFileEdit, MediaFileImageChooser/Dim, MediaFileView). Outcome:
13 confirmed, 8 corrected, 1 excluded.

- **Region-in-region nesting, multiple levels deep, is the dominant pattern in this batch.**
  Several JPAMediaFileManagerImpl methods (`createMediaFile`, `updateMediaFile` (both overloads),
  `updateThumbnail`, `moveMediaFiles`, `removeMediaFileDirectory`) are themselves catalogued
  programmatic regions (they call `roller.flush()` internally), and are also called from *other*
  catalogued Struts action roots in this family. The extractor's walk does not stop at these nested
  roots, so their operations are duplicated into the calling root's draft even though they commit
  independently. This is the same bug calibration and `apache_roller-0001.md` already describe, but
  here it nests two and three levels deep:
  - `fddecdfe22d0` MediaFileAdd.save -> `createMediaFile` (key `6e64f7049df5`) -> `updateThumbnail`
    (key `1072bc347f3d`): removed ops 1-3, leaving only the direct `canSave` read.
  - `49d54c006d5b` MediaFileBase.doIncludeMediaFileInGallery -> `updateMediaFile:297`
    (key `5dffd0373008`): removed the nested store+refresh, kept only the write that survives
    *after* the nested flush (a second instance of the "second write after flush()" pattern, here
    landing in the parent's own unit instead of being dropped).
  - `4ae83604b4c7` MediaFileEdit.save -> `updateMediaFile` (either overload, keys `5dffd0373008` /
    `2ae9a3b744c7`, nesting `updateThumbnail`) **and** -> `doMoveSelected` (key `fe71cb16a4eb`,
    itself nesting `moveMediaFile`/`moveMediaFiles`, key `d3ab450cd6ac`): removed 7 of 9 ops,
    leaving only the direct tag-removal write.
  - `7ff8064d48cf` MediaFileView.deleteFolder -> `removeMediaFileDirectory` (key `570c32444b0e`,
    which itself has two internal flush() calls, i.e. two sub-units): removed both of its ops.
  - `fe71cb16a4eb` MediaFileBase.doMoveSelected -> `moveMediaFile`/`moveMediaFiles`
    (key `d3ab450cd6ac`): every operation belonged to the nested region, so after removing them
    this root had zero operations of its own and was **excluded** ("no database operation at all
    after you checked") rather than merely corrected — the first time in this app's review that a
    `programmatic-region` root (as opposed to an implicit record) reduces to nothing once nested
    regions are subtracted.
- **Lazy-begin reads before the first write, inconsistently already dropped by the extractor.**
  Some drafts (`076e4dfd61d6` MediaFileAdd.myPrepare, `7254731ba7ce` MediaFileBase.doDeleteMediaFile)
  already omit reads that run before the region's first write (and even carry a
  `// <-- tx api: region begins here (...)` comment marking it), matching the calibration rule
  exactly. Other drafts in the same batch do not: `3be39da387dc` EntryRemove.remove,
  `386e4a2f3fbf` FolderEdit.save, `b4a2b470fa43` Maintenance.reset, and `fe71cb16a4eb`
  MediaFileBase.doMoveSelected (op1) all listed a pre-write read as an operation despite an
  identical situation. The fix/marker is present in the extractor for some call shapes but not
  others; reviewers still need to check this by hand per transaction.
- **Dead-code operation kept as reachable.** `fddecdfe22d0` MediaFileAdd.save: `removeMediaFileTag`
  is only reachable through `MediaFile.updateTags`'s check against `getTags()`, but the `MediaFile`
  here is always `new MediaFile()` (MediaFileAdd.java:156) whose `tagSet` starts as an empty
  `HashSet` (MediaFile.java:76), so the removal loop never has anything to iterate. Statically
  reachable, but dead in practice for this call site; removed.
- **Minor entity-label mismatches** (table correct, JPA entity name wrong), likely from the
  extractor picking the receiver's declared type rather than the query's `FROM` entity:
  `3be39da387dc` op7 (`removeByTotalLessEqual` labelled `Weblog`, should be
  `WeblogEntryTagAggregate`) and `0f93b1ca2629` op1 (`searchMediaFiles` labelled `Weblog`, should be
  `MediaFile`).
