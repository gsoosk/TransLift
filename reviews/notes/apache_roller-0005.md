# apache_roller-0005 — systematic problems

## The "reads before the first write auto-commit" fact applies within a single method, not just across nested regions

Calibration already states the app-wide fact that a programmatic region's lazy transaction begins at
the first write, and reads before it auto-commit outside the unit. This batch shows the pattern recurs
constantly even in the *simplest* single-write regions, because almost every Roller "edit" action reads
the entity it is about to update (an existence check or a lookup-by-id) one line before the write that
updates it, using the same JPAPersistenceStrategy methods (`getNamedQuery`/`load`, both
`getEntityManager(false)`) that never open a transaction:

- `MainMenu.accept` (`532af7c59158`) and `MainMenu.decline` (`9ac6aeff1e29`): the `WeblogPermission`
  lookup (`JPAUserManagerImpl.java:470`/`:491`) that finds the row to confirm/decline runs before the
  `store`/`remove` that modifies it.
- `Register.activate` (`06f9a672ec7a`): `getUserByActivationCode` finds the user before `saveUser`.
- `BookmarkEdit.save` (`1df0b9da25d7`), `Bookmarks.delete` (`5133e3f7135a`), `Bookmarks.move`
  (`f19e05e59473`), `Bookmarks.deleteFolder` (`c4b112e9b5b9`), `BookmarksImport.save`
  (`437bdf0a0520`), `CategoryEdit.save` (`d335591301fd`): the same shape, one existence/lookup read
  immediately before the write in the same manager method (`saveBookmark`, `removeBookmark`,
  `removeFolder`, `importBookmarks`, `saveWeblogCategory`).

In every one of these the extractor's own "region begins here" marker is placed at the *call site* that
eventually reaches a write (e.g. `bmgr.saveBookmark(bookmark)`), not at the actual first write inside
that call, so the draft's operations table includes the pre-write read as part of the region. Six of
this batch's sixteen corrections were exactly this: drop the leading read, keep the write(s). A fix
would need to place the "region begins" marker at the specific write statement reached (the first
`em.persist`/`em.remove`/`executeUpdate` on the path), not at the first call that can reach one.

## `strategy.store` on an already-managed entity is dirty-check, not persist, and this is the *common* case for edits, not an exception

The same "edit" actions above almost always call `strategy.store(entity)` on an object that was already
loaded earlier in the *same* HTTP request on the *same* thread-local `EntityManager` (via a Struts2
`myPrepare()`/`prepare()` method, or via `getActionWeblog()`), so `em.contains(obj)` is true and
`em.persist(obj)` in `JPAPersistenceStrategy.store` (`JPAPersistenceStrategy.java:171-178`) never
executes. The real write is JPA dirty-checking of the setter calls made earlier in the method, flushed
at the region's `flush()`/commit. This batch hit it in nine operations across eight transactions
(`532af7c59158` op2, `06f9a672ec7a` op1, `1df0b9da25d7` ops 1&3, `c4b112e9b5b9` op2, `5133e3f7135a` op3,
`f19e05e59473` ops 3&5, `d335591301fd` op3) — every single call to `JPAWeblogManagerImpl.saveWeblog`
reached in this batch turned out to be dirty-check, because its argument is always a `Weblog` already
attached via `getActionWeblog()`. Given how often `saveWeblog(weblog)` appears purely to touch
`lastModified`, a fix that recognizes "argument came from a load on the same request" (or, more
cheaply, flags every `strategy.store` call whose argument was also read earlier in the same walk) would
resolve most of these without per-transaction review.

## Two existing extractor misses recurred unchanged
- `checkPermission`'s dead `WeblogPermission` branch (reported in `apache_roller-0004.md`) recurred twice
  more: `bbbd7d0ee920` (`FrontpageSetup.save`) and `e3fba0cca918` (`Setup.execute`), both via
  `UIAction.isUserIsAdmin` passing a `GlobalPermission`.
- `DatabaseInstaller.isUpgradeRequired`'s own `setDatabaseVersion` write (`DatabaseInstaller.java:116`,
  insert into `roller_properties` on a fresh/empty database) is missing from every draft that reaches
  `isUpgradeRequired` (`a8d99a28a1e7` Install.execute, `ac84d287fc5f` Install.bootstrap): the extractor's
  walk of `getDatabaseVersion` stops at its two reads and never follows the caller's own write a few
  lines later in the same method.
