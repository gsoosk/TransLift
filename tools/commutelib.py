"""Commutativity bookkeeping shared by commute_pairs.py, commute_check.py and commute_report.py.

A candidate is a pair of database operations of two reviewed transactions (possibly two instances of the same one)
that share a table at least one of them writes. Candidates of the same two statement sites form a group, which the
analyst judges once in reviews/<app>/commute/*.json; an override gives one pair of a group its own verdict.
A judgment counts only while its pairs_hash matches the group's current pairs, and a review only while its own
pairs_hash does. Pair ids include the operations' content, so a changed operation changes its group's pairs_hash.
Rules: docs/commutativity-rules.md."""
import collections, glob, hashlib, json, os, re
import kitlib

VERDICTS = ('disjoint-columns', 'commutes', 'conflicts', 'unclear')
PATTERNS = ('disjoint-keys', 'increment', 'conditional-increment', 'same-constant', 'fresh-key-insert', 'other')
CONFLICT_TYPES = ('read-write', 'write-write', 'return-value', 'unique-key', 'other')
REVIEW_STATUS = ('confirmed', 'fixed')
REVIEWED = ('confirmed', 'corrected', 'added')       # transaction verdicts that put a transaction in scope
JUDGMENT_KEYS = {'verdict', 'pattern', 'conflict_type', 'confidence', 'evidence', 'note', 'columns'}
GROUP_KEYS = JUDGMENT_KEYS | {'group_id', 'pairs_hash', 'callers', 'overrides', 'review', '_file'}
OVERRIDE_KEYS = JUDGMENT_KEYS | {'pair_id'}
REVIEW_KEYS = {'status', 'note', 'orig', 'pairs_hash'}
FILE_KEYS = {'table', 'groups'}
SQL_CHARS = 300
FILE_LINE = re.compile(r'[A-Za-z0-9_$./-]+:\d+')

PATTERN_TEXT = {
    'disjoint-keys': 'the two operations can never touch the same row',
    'increment': 'relative updates (x = x + n) of columns neither operation reads',
    'conditional-increment': 'relative updates whose guards come out the same in both orders',
    'same-constant': 'both write the same constant values to the same columns',
    'fresh-key-insert': 'inserts that differ only in database-generated keys (VIC3 genUUID model)',
    'other': 'another reason, explained in the pair note'}
CONFLICT_TEXT = {
    'read-write': 'one reads (or matches in a predicate) what the other writes, inserts or deletes',
    'write-write': 'both write the same columns of possibly the same row with values that can differ',
    'return-value': 'the database ends the same, but a result the code uses (row count, generated id) differs',
    'unique-key': 'both insert or claim the same unique value, so one fails depending on the order',
    'other': 'another reason, explained in the pair note'}


def _col(name):
    return name.replace('-', '_')


# column name -> meaning, for commute_pairs.csv (one row per operation pair)
PAIR_COLUMNS = [
    ('app', 'App slug (corpus/repos.tsv)'),
    ('table', 'Table the pair is filed under: the first, alphabetically, of the tables they share'),
    ('shared_tables', 'All tables the two operations share, ;-separated'),
    ('group_id', 'Statement pair: operation pairs of the same two statements (call site, call, tables) share it'),
    ('pair_id', 'Stable id of this operation pair'),
    ('shared_site', 'True when the statement pair occurs in more than one pair of transactions (callers may differ)'),
    ('same_tx', 'True when both operations belong to the same transaction (two concurrent instances of it)'),
    ('tx_a', 'Key of transaction A'), ('root_a', 'Root method of transaction A'), ('kind_a', 'Kind of transaction A'),
    ('op_a', 'Operation number in A (row n of "Database operations" in its tx-blocks file)'),
    ('at_a', 'Call site of operation A (Class:line)'), ('call_a', 'Call of operation A'),
    ('rw_a', 'R read, W write, L lock, U unknown (operation A)'),
    ('loop_a', 'Operation A runs inside a loop in this transaction'),
    ('cond_a', 'Operation A runs under a condition in this transaction'),
    ('tx_b', 'Key of transaction B'), ('root_b', 'Root method of transaction B'), ('kind_b', 'Kind of transaction B'),
    ('op_b', 'Operation number in B'), ('at_b', 'Call site of operation B'), ('call_b', 'Call of operation B'),
    ('rw_b', 'R, W, L or U (operation B)'), ('loop_b', 'Operation B runs inside a loop'),
    ('cond_b', 'Operation B runs under a condition'),
    ('verdict', 'disjoint-columns | commutes | conflicts | unclear (unclear counts as a conflict)'),
    ('pattern', 'Why it commutes: ' + '; '.join(f"{k}: {v}" for k, v in PATTERN_TEXT.items())),
    ('conflict_type', 'Why it conflicts: ' + '; '.join(f"{k}: {v}" for k, v in CONFLICT_TEXT.items())),
    ('confidence', 'high | medium | low'),
    ('group_verdict', 'Verdict of the statement pair as a whole; differs from verdict when this pair has an override'),
    ('overridden', 'True when this pair has its own verdict, different from its statement pair'),
    ('columns', 'For disjoint-columns: the columns each side touches'),
    ('evidence', 'File:line citations behind the verdict, |-separated'),
    ('note', 'The reasoning, in at most two sentences'),
    ('callers', 'For shared-site statement pairs: how the callers were compared'),
    ('review_status', 'confirmed | fixed by the reviewer agent; empty before the review'),
    ('analyst_verdict', "The analyst agent's verdict before the reviewer's fix (equals verdict when not fixed)"),
    ('review_note', "The reviewer's note")]

# column name -> meaning, for commute_summary.csv (one row per app, and TOTAL)
SUMMARY_COLUMNS = ([
    ('app', 'App slug (corpus/repos.tsv); TOTAL for the sum over all apps'),
    ('app_name', 'Application name'),
    ('stage', 'reviewed: every judgment passed the reviewer agent; analysed: analyst agent only'),
    ('tx_kinds', 'Transaction kinds taking part (default explicit)'),
    ('txs_of_kinds', 'Transactions of those kinds in the app'),
    ('txs_included', 'Of those, the reviewed ones (confirmed, corrected or added) that take part'),
    ('db_operations', 'Database operations in the included transactions'),
    ('db_operations_without_table', 'Operations whose table is unknown; they form no pairs'),
    ('conflicting_pairs', 'VIC3 Cp. Operation pairs from two transaction instances (possibly of the same transaction) '
                          'that share a table at least one of them writes'),
    ('pairs_disjoint_columns', 'Conflicting pairs that touch different columns of the shared table'),
    ('pairs_column_conflict', 'VIC3 Cv. conflicting_pairs - pairs_disjoint_columns'),
    ('pairs_commuting', 'VIC3 Cc. Pairs whose two orders leave the same data and give the same results'),
    ('pairs_not_commuting', 'Pairs with an order-dependent outcome'),
    ('pairs_unclear', 'Pairs the code did not settle; counted as not commuting'),
    ('commute_rate_pct', 'VIC3 rate Cc/Cv. pairs_commuting / pairs_column_conflict x 100'),
    ('pairs_commuting_excl_fresh_key_insert', 'pairs_commuting without the fresh-key-insert pattern'),
    ('commute_rate_excl_fresh_key_insert_pct', 'pairs_commuting_excl_fresh_key_insert / pairs_column_conflict x 100')]
    + [(f"commuting_{_col(p)}", f"Commuting pairs because {t}") for p, t in PATTERN_TEXT.items()]
    + [(f"not_commuting_{_col(c)}", f"Non-commuting pairs because {t}") for c, t in CONFLICT_TEXT.items()]
    + [('statement_pairs', 'Distinct statement pairs (the operation pairs of the same two statements form one); '
                           'the statement_pairs_* columns count them by their own verdict'),
       ('statement_pairs_disjoint_columns', 'Statement pairs that touch different columns'),
       ('statement_pairs_column_conflict', 'statement_pairs - statement_pairs_disjoint_columns'),
       ('statement_pairs_commuting', 'Statement pairs judged to commute'),
       ('statement_pairs_unclear', 'Statement pairs judged unclear'),
       ('statement_commute_rate_pct', 'statement_pairs_commuting / statement_pairs_column_conflict x 100'),
       ('statement_pairs_reviewed', 'Statement pairs the reviewer agent checked (counted at stage reviewed only)'),
       ('statement_pairs_fixed_by_reviewer', 'Statement pairs whose judgment the reviewer changed'),
       ('reviewer_fix_rate_pct', 'statement_pairs_fixed_by_reviewer / statement_pairs_reviewed x 100')])
PAIR_FIELDS = [c for c, _ in PAIR_COLUMNS]
SUMMARY_FIELDS = [c for c, _ in SUMMARY_COLUMNS]
RATE_FIELDS = ('commute_rate_pct', 'commute_rate_excl_fresh_key_insert_pct', 'statement_commute_rate_pct',
               'reviewer_fix_rate_pct')
SUM_FIELDS = [f for f in SUMMARY_FIELDS if f not in ('app', 'app_name', 'stage', 'tx_kinds') + RATE_FIELDS]


def _hash(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode('utf8')).hexdigest()[:12]


def _tables(o, field):
    return sorted(set(o.get(field) or []))


def _site(o):
    """What makes two operations the same statement: call site, call and tables."""
    return [o.get('at'), o.get('call'), _tables(o, 'reads'), _tables(o, 'writes')]


def _content(o):
    """What else a judgment depends on; part of the pair id, so a change asks for a new judgment."""
    return [o.get('op'), bool(o.get('loop')), bool(o.get('cond')), sorted(o.get('flags') or []), _hash(o.get('sql') or '')]


def _site_info(o):
    return {'op': o.get('op'), 'api': o.get('api'), 'call': o.get('call'), 'at': o.get('at'),
            'reads': _tables(o, 'reads'), 'writes': _tables(o, 'writes'),
            'sql': ' '.join((o.get('sql') or '').split())[:SQL_CHARS]}


def _side(x):
    """One operation of one pair: its transaction, its number there, and its per-occurrence marks."""
    o = x['o']
    return {'key': x['key'], 'n': x['n'], 'loop': bool(o.get('loop')), 'cond': bool(o.get('cond')),
            'flags': sorted(o.get('flags') or [])}


def pairs_hash(group):
    return _hash(sorted(p['pair_id'] for p in group['pairs']))


def in_scope(data, kinds):
    """(transactions of the given kinds, those of them with a usable review verdict)."""
    txs = [t for t in data.get('transactions', []) if t.get('kind') in kinds]
    return txs, [t for t in txs if (t.get('review') or {}).get('verdict') in REVIEWED]


def build_candidates(app, data, kinds=('explicit',), blocks=None):
    """Candidate pairs of one app's reviewed output (out_reviewed.json), grouped by statement sites, filed by table."""
    blocks = blocks or {}
    scope, txs = in_scope(data, kinds)
    ops, n_ops, n_none = [], 0, 0
    for t in txs:
        dups = collections.Counter()
        for n, o in enumerate(t.get('ops') or [], 1):
            n_ops += 1
            reads, writes = set(o.get('reads') or []), set(o.get('writes') or [])
            if not reads and not writes:
                n_none += 1
                continue
            site = _site(o)
            ident = [t['key']] + site + _content(o) + [dups[json.dumps(site)]]
            dups[json.dumps(site)] += 1
            ops.append({'key': t['key'], 'n': n, 'o': o, 'site': site, 'ident': ident, 'r': reads, 'w': writes})
    by_table = collections.defaultdict(list)
    for i, x in enumerate(ops):
        for tb in x['r'] | x['w']:
            by_table[tb].append(i)
    found = set()
    for tb, idx in by_table.items():
        for p, i in enumerate(idx):
            for j in idx[p:]:
                if tb in ops[i]['w'] or tb in ops[j]['w']:
                    found.add((i, j))
    groups = {}
    for i, j in sorted(found):
        x, y = sorted((ops[i], ops[j]), key=lambda z: json.dumps([z['site'], z['ident']]))
        shared = (x['w'] & (y['r'] | y['w'])) | (y['w'] & (x['r'] | x['w']))
        gid = _hash([x['site'], y['site']])
        g = groups.get(gid)
        if g is None:
            g = groups[gid] = {'group_id': gid, 'table': min(shared), 'shared_tables': sorted(shared),
                               'shared_site': False, 'a': _site_info(x['o']), 'b': _site_info(y['o']), 'pairs': []}
        g['pairs'].append({'pair_id': _hash([x['ident'], y['ident']]), 'a': _side(x), 'b': _side(y)})
    tables = collections.defaultdict(list)
    for g in groups.values():
        g['pairs'].sort(key=lambda p: (p['a']['key'], p['a']['n'], p['b']['key'], p['b']['n']))
        g['shared_site'] = len({(p['a']['key'], p['b']['key']) for p in g['pairs']}) > 1
        g['pairs_hash'] = pairs_hash(g)
        tables[g['table']].append(g)
    for gs in tables.values():
        gs.sort(key=lambda g: (g['a']['at'] or '', g['b']['at'] or '', g['group_id']))
    return {'app': app, 'kinds': list(kinds), 'generated_at': kitlib.now(),
            'coverage': {'in_scope': len(scope), 'reviewed': len(txs)},
            'counts': {'ops': n_ops, 'ops_without_table': n_none, 'groups': len(groups),
                       'pairs': sum(len(g['pairs']) for g in groups.values())},
            'transactions': {t['key']: {'id': t['id'], 'kind': t['kind'], 'root': t.get('root'), 'file': t.get('file'),
                                        'line': t.get('line'), 'block': blocks.get(t['key'])} for t in txs},
            'tables': dict(sorted(tables.items()))}


# --------------------------------------------------------------------------- files
def candidates_path(slug):
    return os.path.join(kitlib.commute_out_dir(slug), 'candidates.json')


def source_sha(slug):
    p = kitlib.out_rev_json(slug)
    return kitlib.sha256_file(p) if os.path.exists(p) else None


def load_candidates(slug):
    p = candidates_path(slug)
    if not os.path.exists(p):
        raise SystemExit(f"{slug}: no candidates yet: run python3 tools/commute_pairs.py {slug}")
    return kitlib.jload(p)


def blocks_problem(cands, index_mtime, source_mtime):
    """Why the analyst's input, output/<app>/tx-blocks/, cannot be used for these candidates, or None.
    index_mtime: modification time of tx-blocks/index.md (None if missing); source_mtime: of out_reviewed.json."""
    app = cands['app']
    fix = f"run python3 tools/export_blocks.py --reviewed {app} (phase 6)"
    if index_mtime is None:
        return f"{app}: no output/{app}/tx-blocks/: {fix}"
    if source_mtime is not None and index_mtime < source_mtime:
        return f"{app}: output/{app}/tx-blocks/ is older than out_reviewed.json: {fix}"
    missing = sorted(k for k, t in cands['transactions'].items() if not t.get('block'))
    if missing:
        return f"{app}: {len(missing)} transactions have no file in output/{app}/tx-blocks/ ({', '.join(missing[:5])}): {fix}"
    return None


def outdated(slug, cands):
    """A message when the candidates were built from another out_reviewed.json than the current one, else None."""
    if cands.get('source_sha256') != source_sha(slug):
        return (f"{slug}: output/{slug}/out_reviewed.json changed after the candidates were listed: "
                f"run python3 tools/commute_pairs.py {slug} --kinds {','.join(cands.get('kinds') or ['explicit'])}")
    return None


def load_judgments(slug):
    """All groups judged in reviews/<slug>/commute/*.json, each tagged with its file, and the file-level errors."""
    groups, errors = [], []
    for path in sorted(glob.glob(os.path.join(kitlib.commute_reviews_dir(slug), '*.json'))):
        rel = os.path.relpath(path, kitlib.ROOT)
        try:
            d = kitlib.jload(path)
        except (ValueError, OSError) as e:
            errors.append(f"{rel}: not valid JSON: {e}")
            continue
        if not isinstance(d, dict) or not isinstance(d.get('groups'), list):
            errors.append(f"{rel}: expected an object with a 'groups' list")
            continue
        extra = set(d) - FILE_KEYS
        if extra:
            errors.append(f"{rel}: unknown fields {', '.join(sorted(extra))}")
        for g in d['groups']:
            if isinstance(g, dict):
                groups.append(dict(g, _file=rel))
            else:
                errors.append(f"{rel}: every entry of 'groups' must be an object")
    return groups, errors


# --------------------------------------------------------------------------- validation
def _text(v):
    return isinstance(v, str) and bool(v.strip())


def _unknown(obj, allowed, where):
    extra = sorted(set(obj) - allowed)
    return [f"{where}: unknown fields {', '.join(extra)} (misspelt?)"] if extra else []


def validate_judgment(j, where):
    """Problems of the judgment fields of one group or override."""
    errs = []
    v = j.get('verdict')
    if v not in VERDICTS:
        errs.append(f"{where}: verdict must be one of {', '.join(VERDICTS)}")
    if j.get('confidence') not in kitlib.CONFIDENCE:
        errs.append(f"{where}: confidence must be one of {', '.join(kitlib.CONFIDENCE)}")
    ev = j.get('evidence')
    if not isinstance(ev, list) or not ev or not all(isinstance(e, str) and FILE_LINE.search(e) for e in ev):
        errs.append(f"{where}: evidence must be a non-empty list of strings, each citing file:line")
    if not _text(j.get('note')):
        errs.append(f"{where}: note is required")
    if v == 'commutes' and j.get('pattern') not in PATTERNS:
        errs.append(f"{where}: verdict commutes needs a pattern: {', '.join(PATTERNS)}")
    if v != 'commutes' and j.get('pattern'):
        errs.append(f"{where}: pattern goes only with verdict commutes")
    if v == 'conflicts' and j.get('conflict_type') not in CONFLICT_TYPES:
        errs.append(f"{where}: verdict conflicts needs a conflict_type: {', '.join(CONFLICT_TYPES)}")
    if v != 'conflicts' and j.get('conflict_type'):
        errs.append(f"{where}: conflict_type goes only with verdict conflicts")
    if v == 'disjoint-columns' and not _text(j.get('columns')):
        errs.append(f"{where}: verdict disjoint-columns needs 'columns' (which columns each side touches)")
    return errs


def validate_review(rv, where):
    if not isinstance(rv, dict):
        return [f"{where}: review must be an object"]
    errs = _unknown(rv, REVIEW_KEYS, f"{where} review")
    if rv.get('status') not in REVIEW_STATUS:
        errs.append(f"{where}: review.status must be one of {', '.join(REVIEW_STATUS)}")
    if not isinstance(rv.get('note', ''), str):
        errs.append(f"{where}: review.note must be a string")
    if not isinstance(rv.get('pairs_hash'), str):
        errs.append(f"{where}: review.pairs_hash must be the group's pairs_hash when it was reviewed")
    orig = rv.get('orig')
    if rv.get('status') == 'fixed' and not (isinstance(orig, dict) and orig):
        errs.append(f"{where}: a fixed group keeps the replaced fields in review.orig")
    elif orig is not None and (not isinstance(orig, dict) or set(orig) - (JUDGMENT_KEYS | {'overrides', 'callers'})):
        errs.append(f"{where}: review.orig holds only replaced judgment fields (and the old overrides list)")
    return errs


def review_current(j):
    """True when the group carries a review made for its current pairs."""
    rv = j.get('review')
    return isinstance(rv, dict) and rv.get('pairs_hash') == j.get('pairs_hash')


def check(cands, groups, reviewed=False):
    """Validate judgments against the candidates. ok means every group is judged, valid and current
    (and reviewed for its current pairs, with reviewed=True), and nothing stale is left."""
    cand = {g['group_id']: g for gs in cands['tables'].values() for g in gs}
    res = {'ok': False, 'errors': [], 'invalid': [], 'missing': {}, 'changed': {}, 'stale': [], 'unreviewed': {},
           'done': 0, 'total': len(cand)}
    seen = {}
    for j in groups:
        gid, where = j.get('group_id'), f"{j.get('_file', '?')} group {j.get('group_id')}"
        if not isinstance(gid, str):
            res['errors'].append(f"{j.get('_file', '?')}: a group without a valid group_id")
            continue
        if gid not in cand:
            res['stale'].append(f"{where}: not a candidate group (any more): remove it")
            continue
        if gid in seen:
            res['errors'].append(f"{where}: also judged in {seen[gid]}: keep one")
            continue
        seen[gid] = j.get('_file', '?')
        cg = cand[gid]
        errs = _unknown(j, GROUP_KEYS, where) + validate_judgment(j, where)
        changed = j.get('pairs_hash') != cg['pairs_hash']
        if changed:
            res['changed'].setdefault(cg['table'], []).append(gid)
        if cg['shared_site'] and not _text(j.get('callers')):
            errs.append(f"{where}: shared_site group: say in 'callers' how the callers of its pairs were compared")
        ov = j.get('overrides', [])
        if not isinstance(ov, list):
            errs.append(f"{where}: overrides must be a list")
            ov = []
        want, ovseen = {p['pair_id'] for p in cg['pairs']}, set()
        for o in ov:
            if not isinstance(o, dict) or not isinstance(o.get('pair_id'), str):
                errs.append(f"{where}: every override must be an object with a pair_id")
                continue
            pid = o['pair_id']
            if pid not in want:
                errs.append(f"{where} override {pid}: pair_id is not a pair of this group")
            elif pid in ovseen:
                errs.append(f"{where} override {pid}: overridden twice")
            ovseen.add(pid)
            errs += _unknown(o, OVERRIDE_KEYS, f"{where} override {pid}") + validate_judgment(o, f"{where} override {pid}")
        unreviewed = False
        if reviewed and not changed:
            if j.get('review') is not None:
                errs += validate_review(j['review'], where)
            if not review_current(j):
                unreviewed = True
                res['unreviewed'].setdefault(cg['table'], []).append(gid)
        res['errors'] += errs
        if errs:
            res['invalid'].append(gid)
        if not errs and not changed and not unreviewed:
            res['done'] += 1
    for gid, cg in cand.items():
        if gid not in seen:
            res['missing'].setdefault(cg['table'], []).append(gid)
    res['ok'] = not (res['errors'] or res['missing'] or res['changed'] or res['stale'] or res['unreviewed'])
    return res


# --------------------------------------------------------------------------- results
def _dict(v):
    return v if isinstance(v, dict) else {}


def _by_pair(overrides):
    """pair_id -> override, ignoring malformed entries (the check reports them)."""
    if not isinstance(overrides, list):
        return {}
    return {o['pair_id']: o for o in overrides if isinstance(o, dict) and isinstance(o.get('pair_id'), str)}


def resolve(cands, groups, with_reviews=True):
    """One row per candidate pair (PAIR_FIELDS), with the verdict that applies to it. Reviews count only when
    with_reviews is set and they were made for the group's current pairs."""
    by_id = {j.get('group_id'): j for j in groups if isinstance(j.get('group_id'), str)}
    txs, rows = cands['transactions'], []
    for table, gs in cands['tables'].items():
        for g in gs:
            j = by_id.get(g['group_id']) or {}
            rv = _dict(j.get('review')) if with_reviews and review_current(j) else {}
            orig = _dict(rv.get('orig')) if rv.get('status') == 'fixed' else {}
            ovs = _by_pair(j.get('overrides'))
            orig_ovs = _by_pair(orig['overrides']) if isinstance(orig.get('overrides'), list) else ovs
            for p in g['pairs']:
                src = ovs.get(p['pair_id']) or j
                before = orig_ovs.get(p['pair_id']) or {'verdict': orig.get('verdict', j.get('verdict'))}
                a, b = txs.get(p['a']['key'], {}), txs.get(p['b']['key'], {})
                ev = src.get('evidence')
                rows.append({
                    'app': cands['app'], 'table': table, 'shared_tables': ';'.join(g['shared_tables']),
                    'group_id': g['group_id'], 'pair_id': p['pair_id'], 'shared_site': g['shared_site'],
                    'same_tx': p['a']['key'] == p['b']['key'],
                    'tx_a': p['a']['key'], 'root_a': a.get('root'), 'kind_a': a.get('kind'), 'op_a': p['a']['n'],
                    'at_a': g['a']['at'], 'call_a': g['a']['call'], 'rw_a': g['a']['op'],
                    'loop_a': p['a'].get('loop', False), 'cond_a': p['a'].get('cond', False),
                    'tx_b': p['b']['key'], 'root_b': b.get('root'), 'kind_b': b.get('kind'), 'op_b': p['b']['n'],
                    'at_b': g['b']['at'], 'call_b': g['b']['call'], 'rw_b': g['b']['op'],
                    'loop_b': p['b'].get('loop', False), 'cond_b': p['b'].get('cond', False),
                    'verdict': src.get('verdict') or '', 'pattern': src.get('pattern') or '',
                    'conflict_type': src.get('conflict_type') or '', 'confidence': src.get('confidence') or '',
                    'group_verdict': j.get('verdict') or '', 'overridden': p['pair_id'] in ovs,
                    'columns': src.get('columns') or '',
                    'evidence': ' | '.join(e for e in ev if isinstance(e, str)) if isinstance(ev, list) else '',
                    'note': src.get('note') or '', 'callers': j.get('callers') or '',
                    'review_status': rv.get('status') or '', 'analyst_verdict': before.get('verdict') or '',
                    'review_note': rv.get('note') or ''})
    return rows


def _pct(n, d):
    return round(100 * n / d, 1) if d else None


def _rates(s):
    s['commute_rate_pct'] = _pct(s['pairs_commuting'], s['pairs_column_conflict'])
    s['commute_rate_excl_fresh_key_insert_pct'] = _pct(s['pairs_commuting_excl_fresh_key_insert'],
                                                       s['pairs_column_conflict'])
    s['statement_commute_rate_pct'] = _pct(s['statement_pairs_commuting'], s['statement_pairs_column_conflict'])
    s['reviewer_fix_rate_pct'] = _pct(s['statement_pairs_fixed_by_reviewer'], s['statement_pairs_reviewed'])
    return {f: s[f] for f in SUMMARY_FIELDS}


def summarize(app, cands, rows, stage, name=''):
    """Per-app summary (SUMMARY_COLUMNS): VIC3's Cp, Cv, Cc and rate over operation pairs (with counts per pattern
    and conflict type), and over statement pairs (by each statement pair's own verdict)."""
    v = collections.Counter(r['verdict'] for r in rows)
    pat = collections.Counter(r['pattern'] for r in rows if r['verdict'] == 'commutes')
    ct = collections.Counter(r['conflict_type'] for r in rows if r['verdict'] == 'conflicts')
    gv = collections.Counter({r['group_id']: r['group_verdict'] for r in rows}.values())
    reviewed = {r['group_id'] for r in rows if r['review_status']}
    fixed = {r['group_id'] for r in rows if r['review_status'] == 'fixed'}
    n_groups = len({r['group_id'] for r in rows})
    s = {'app': app, 'app_name': name, 'stage': stage, 'tx_kinds': ','.join(cands['kinds']),
         'txs_of_kinds': cands['coverage']['in_scope'], 'txs_included': cands['coverage']['reviewed'],
         'db_operations': cands['counts']['ops'], 'db_operations_without_table': cands['counts']['ops_without_table'],
         'conflicting_pairs': len(rows), 'pairs_disjoint_columns': v['disjoint-columns'],
         'pairs_column_conflict': len(rows) - v['disjoint-columns'], 'pairs_commuting': v['commutes'],
         'pairs_not_commuting': v['conflicts'], 'pairs_unclear': v['unclear'],
         'pairs_commuting_excl_fresh_key_insert': v['commutes'] - pat['fresh-key-insert'],
         'statement_pairs': n_groups, 'statement_pairs_disjoint_columns': gv['disjoint-columns'],
         'statement_pairs_column_conflict': n_groups - gv['disjoint-columns'],
         'statement_pairs_commuting': gv['commutes'], 'statement_pairs_unclear': gv['unclear'],
         'statement_pairs_reviewed': len(reviewed), 'statement_pairs_fixed_by_reviewer': len(fixed)}
    s.update({f"commuting_{_col(p)}": pat[p] for p in PATTERNS})
    s.update({f"not_commuting_{_col(c)}": ct[c] for c in CONFLICT_TYPES})
    return _rates(s)


def combine(summaries):
    """The TOTAL row: counts summed, rates recomputed."""
    s = {f: sum(x[f] for x in summaries) for f in SUM_FIELDS}
    s.update({'app': 'TOTAL', 'app_name': f"{len(summaries)} apps", 'stage': '',
              'tx_kinds': ','.join(sorted({k for x in summaries for k in x['tx_kinds'].split(',') if k}))})
    return _rates(s)


def column_notes():
    """Rows of commute_columns.csv: file, column, meaning."""
    return ([{'file': 'commute_summary.csv', 'column': c, 'meaning': m} for c, m in SUMMARY_COLUMNS]
            + [{'file': 'commute_pairs.csv', 'column': c, 'meaning': m} for c, m in PAIR_COLUMNS])
