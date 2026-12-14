# apache_roller-0010 — systematic problems

Reported by the reviewer of batch apache_roller-0010 in its hand-back and recorded here by the
orchestrator. txscan at the time: 55c84539a215. Batch outcome: 11/11 valid, 3 confirmed, 8 corrected.

- **Constructor overloads are matched by argument count, not type.** In `ab7a64a31643`
  (RollerAtomServlet.service), `new GlobalPermission(singletonList(...))` at WeblogEntry.java:915 — the
  `List<String>` constructor, which touches no database — was matched to `GlobalPermission(User)`,
  misattributing a `userrole` read to that call site. The read is still real in substance, because
  JPAUserManagerImpl.checkPermission constructs `new GlobalPermission(user)` itself, so the operation was
  kept and confidence lowered to medium rather than removing it. Worth a fix if a further round opens:
  resolve constructor overloads by parameter type, as the servlet-signature fix now does for methods.
  Related to the per-call-site type-narrowing gap in [apache_roller-0004].
- **Pre-begin reads inside the region-root method itself.** Several explicit-region roots carry reads that
  run before the method's own first write, because Java evaluates a read passed as a method argument, or a
  read-only helper runs first (`createAnchor`, `getComments`, `requireTemplate`'s `getTemplate`). The
  "region begins here" marker lands on the whole statement or call rather than the actual first write
  line. Same root cause as the lazy-begin rule already in reviews/apache_roller/calibration.md, one level
  more subtle: inside the region root rather than in its caller. Corrected per transaction in
  62fca6053e10, 89103a5bf561, 568d9edea658 and 2724bfbd714e.
- **Writes that never commit.** In `ab7a64a31643` the DELETE path's own writes (ops 10 and 19) never reach
  a flush() and are rolled back by PersistenceSessionFilter at end of request — the same no-flush pattern
  recorded for GlobalCommentManagement.delete in [apache_roller-0004]. Recorded in the boundary rather
  than removed, since the statements do execute.
