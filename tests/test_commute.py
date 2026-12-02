"""Tests for the commutativity phase: python3 -m unittest discover -s tests -v"""
import json, os, subprocess, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import commutelib  # noqa: E402


def op(code, at, call, reads=(), writes=()):
    return {'op': code, 'api': 'mybatis', 'call': call, 'at': at, 'reads': list(reads), 'writes': list(writes),
            'flags': [], 'loop': False, 'cond': False, 'sql': 'UPDATE  stock\n SET qty = qty - 1'}


def tx(key, kind, verdict, ops):
    return {'id': f"app:{key}", 'key': key, 'kind': kind, 'subkind': 'declarative', 'root': f"Svc.{key}",
            'file': 'Svc.java', 'line': 1, 'ops': ops, 'review': {'verdict': verdict}}


def data(*txs):
    return {'transactions': list(txs)}


MAIN = data(
    tx('k1', 'explicit', 'confirmed', [op('W', 'A:10', 'decStock', writes=['stock'])]),
    tx('k2', 'explicit', 'corrected', [op('R', 'B:5', 'getStock', reads=['stock']),
                                       op('W', 'B:9', 'insertOrder', writes=['orders']),
                                       op('U', 'B:12', 'mystery')]),
    tx('k3', 'explicit', None, [op('W', 'A:10', 'decStock', writes=['stock'])]),
    tx('k4', 'implicit', 'confirmed', [op('W', 'A:10', 'decStock', writes=['stock'])]),
    tx('k5', 'explicit', 'confirmed', [op('R', 'C:1', 'listOrders', reads=['orders'])]),
)


def groups_of(c):
    return [g for gs in c['tables'].values() for g in gs]


def pair_set(c):
    return {(p['a']['key'], p['a']['n'], p['b']['key'], p['b']['n']) for g in groups_of(c) for p in g['pairs']}


def judge(g, verdict='conflicts', **kw):
    j = {'group_id': g['group_id'], 'pairs_hash': g['pairs_hash'], 'verdict': verdict, 'confidence': 'high',
         'evidence': ['Svc.java:10'], 'note': 'n', '_file': 'reviews/app/commute/t.json'}
    if verdict == 'conflicts':
        j['conflict_type'] = 'read-write'
    j.update(kw)
    return j


class Candidates(unittest.TestCase):
    def setUp(self):
        self.c = commutelib.build_candidates('app', MAIN)

    def test_self_pair_only_for_writes(self):
        ps = pair_set(self.c)
        self.assertIn(('k1', 1, 'k1', 1), ps)
        self.assertNotIn(('k2', 1, 'k2', 1), ps)
        self.assertNotIn(('k5', 1, 'k5', 1), ps)

    def test_read_read_not_candidate_and_counts(self):
        self.assertEqual(len(pair_set(self.c)), 4)
        self.assertEqual(self.c['counts']['pairs'], 4)
        self.assertEqual(self.c['counts']['groups'], 4)

    def test_scope_kinds_and_review(self):
        self.assertEqual(self.c['coverage'], {'in_scope': 4, 'reviewed': 3})
        self.assertEqual(set(self.c['transactions']), {'k1', 'k2', 'k5'})
        both = commutelib.build_candidates('app', MAIN, kinds=('explicit', 'implicit'))
        self.assertIn('k4', both['transactions'])

    def test_ids_stable(self):
        again = commutelib.build_candidates('app', data(*reversed(MAIN['transactions'])))
        ids = lambda c: sorted(p['pair_id'] for g in groups_of(c) for p in g['pairs'])
        self.assertEqual(ids(self.c), ids(again))
        self.assertEqual(sorted(g['group_id'] for g in groups_of(self.c)),
                         sorted(g['group_id'] for g in groups_of(again)))

    def test_ops_without_table_counted(self):
        self.assertEqual(self.c['counts']['ops'], 5)
        self.assertEqual(self.c['counts']['ops_without_table'], 1)

    def test_filed_under_first_shared_table(self):
        c = commutelib.build_candidates('app', data(
            tx('k6', 'explicit', 'confirmed', [op('W', 'D:1', 'saveAll', writes=['orders', 'audit'])])))
        (g,) = groups_of(c)
        self.assertEqual(g['table'], 'audit')
        self.assertEqual(g['shared_tables'], ['audit', 'orders'])

    def test_shared_site_group(self):
        c = commutelib.build_candidates('app', data(
            tx('k7', 'explicit', 'confirmed', [op('W', 'S:1', 'persist', writes=['weblog'])]),
            tx('k8', 'explicit', 'confirmed', [op('W', 'S:1', 'persist', writes=['weblog'])])))
        (g,) = groups_of(c)
        self.assertEqual(len(g['pairs']), 3)
        self.assertTrue(g['shared_site'])

    def test_sql_collapsed(self):
        g = self.c['tables']['stock'][0]
        self.assertEqual(g['a']['sql'], 'UPDATE stock SET qty = qty - 1')

    def test_pair_id_changes_with_content(self):
        changed = json.loads(json.dumps(MAIN))
        changed['transactions'][0]['ops'][0]['loop'] = True          # a reviewer marked k1's write as in a loop
        c2 = commutelib.build_candidates('app', changed)
        self.assertEqual(sorted(g['group_id'] for g in groups_of(self.c)), sorted(g['group_id'] for g in groups_of(c2)))
        before = {g['group_id']: g['pairs_hash'] for g in groups_of(self.c)}
        after = {g['group_id']: g['pairs_hash'] for g in groups_of(c2)}
        self.assertEqual(sum(before[k] != after[k] for k in before), 2)   # the two stock groups that involve k1

    def test_blocks_problem(self):
        blocks = {'k1': 'output/app/tx-blocks/explicit/00001_Svc.k1.md', 'k2': 'b2', 'k5': 'b5'}
        c = commutelib.build_candidates('app', MAIN, blocks=blocks)
        self.assertIsNone(commutelib.blocks_problem(c, index_mtime=20.0, source_mtime=10.0))
        self.assertIn('no output/app/tx-blocks/', commutelib.blocks_problem(c, None, 10.0))
        self.assertIn('older than out_reviewed.json', commutelib.blocks_problem(c, 5.0, 10.0))
        partial = commutelib.build_candidates('app', MAIN, blocks={'k1': 'b1'})
        self.assertIn('2 transactions have no file', commutelib.blocks_problem(partial, 20.0, 10.0))

    def test_pair_sides_carry_loop(self):
        looped = op('W', 'S:1', 'persist', writes=['weblog'])
        looped['loop'] = True
        c = commutelib.build_candidates('app', data(
            tx('k7', 'explicit', 'confirmed', [op('W', 'S:1', 'persist', writes=['weblog'])]),
            tx('k8', 'explicit', 'confirmed', [looped])))
        (g,) = groups_of(c)
        sides = {(s['key'], s['loop']) for p in g['pairs'] for s in (p['a'], p['b'])}
        self.assertEqual(sides, {('k7', False), ('k8', True)})


class Files(unittest.TestCase):
    """load_judgments and outdated() against a throw-away kit root."""

    def setUp(self):
        import tempfile
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.patches = [mock.patch.object(commutelib.kitlib, 'ROOT', root),
                        mock.patch.object(commutelib.kitlib, 'REVIEWS', os.path.join(root, 'reviews'))]
        for p in self.patches:
            p.start()
        os.makedirs(os.path.join(root, 'reviews', 'app', 'commute'))
        os.makedirs(os.path.join(root, 'output', 'app'))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def write(self, rel, text):
        with open(os.path.join(self.tmp.name, rel), 'w') as fh:
            fh.write(text)

    def test_invalid_json_reported(self):
        self.write('reviews/app/commute/t.json', '{"table": "t", "groups": [')
        self.write('reviews/app/commute/u.json', '{"table": "u", "groups": [{"group_id": "g"}], "extra": 1}')
        groups, errors = commutelib.load_judgments('app')
        self.assertEqual([g['group_id'] for g in groups], ['g'])
        self.assertTrue(any('not valid JSON' in e for e in errors))
        self.assertTrue(any('unknown fields extra' in e for e in errors))

    def test_outdated_candidates(self):
        self.write('output/app/out_reviewed.json', '{"transactions": []}')
        c = {'kinds': ['explicit'], 'source_sha256': commutelib.source_sha('app')}
        self.assertIsNone(commutelib.outdated('app', c))
        self.write('output/app/out_reviewed.json', '{"transactions": [], "x": 1}')
        self.assertIn('commute_pairs.py', commutelib.outdated('app', c))


class Check(unittest.TestCase):
    def setUp(self):
        self.c = commutelib.build_candidates('app', MAIN)
        self.gs = groups_of(self.c)

    def run_check(self, judgments, reviewed=False):
        return commutelib.check(self.c, judgments, reviewed)

    def test_valid_group_passes(self):
        res = self.run_check([judge(g) for g in self.gs])
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['done'], 4)

    def test_missing_group_reported(self):
        res = self.run_check([judge(g) for g in self.gs[1:]])
        self.assertFalse(res['ok'])
        self.assertEqual(sum(len(v) for v in res['missing'].values()), 1)

    def test_pattern_required_for_commutes(self):
        res = self.run_check([judge(self.gs[0], 'commutes')] + [judge(g) for g in self.gs[1:]])
        self.assertTrue(any('pattern' in e for e in res['errors']))
        ok = self.run_check([judge(self.gs[0], 'commutes', pattern='increment')] + [judge(g) for g in self.gs[1:]])
        self.assertTrue(ok['ok'], ok)

    def test_evidence_needs_file_line(self):
        res = self.run_check([judge(self.gs[0], evidence=['see the code'])] + [judge(g) for g in self.gs[1:]])
        self.assertTrue(any('evidence' in e for e in res['errors']))

    def test_shared_site_needs_callers(self):
        c = commutelib.build_candidates('app', data(
            tx('k7', 'explicit', 'confirmed', [op('W', 'S:1', 'persist', writes=['weblog'])]),
            tx('k8', 'explicit', 'confirmed', [op('W', 'S:1', 'persist', writes=['weblog'])])))
        (g,) = groups_of(c)
        self.assertTrue(any('callers' in e for e in commutelib.check(c, [judge(g)])['errors']))
        self.assertTrue(commutelib.check(c, [judge(g, callers='both persist a new Weblog')])['ok'])

    def test_override_pair_not_in_group_rejected(self):
        bad = judge(self.gs[0], overrides=[dict(judge(self.gs[0]), pair_id='nope')])
        res = self.run_check([bad] + [judge(g) for g in self.gs[1:]])
        self.assertTrue(any('not a pair of this group' in e for e in res['errors']))

    def test_group_in_two_files_rejected(self):
        dup = dict(judge(self.gs[0]), _file='reviews/app/commute/t.2.json')
        res = self.run_check([judge(g) for g in self.gs] + [dup])
        self.assertTrue(any('also judged in' in e for e in res['errors']))

    def test_changed_group_needs_rejudging(self):
        res = self.run_check([judge(self.gs[0], pairs_hash='old')] + [judge(g) for g in self.gs[1:]])
        self.assertFalse(res['ok'])
        self.assertEqual(sum(res['changed'].values(), []), [self.gs[0]['group_id']])

    def test_vanished_group_is_stale(self):
        res = self.run_check([judge(g) for g in self.gs] + [dict(judge(self.gs[0]), group_id='gone')])
        self.assertFalse(res['ok'])
        self.assertEqual(len(res['stale']), 1)

    def test_review_required_when_reviewed(self):
        res = self.run_check([judge(g) for g in self.gs], reviewed=True)
        self.assertFalse(res['ok'])
        self.assertEqual(sum(len(v) for v in res['unreviewed'].values()), 4)
        fixed_no_orig = [judge(g, review={'status': 'fixed', 'note': 'x', 'pairs_hash': g['pairs_hash']})
                         for g in self.gs]
        self.assertTrue(any('review.orig' in e for e in self.run_check(fixed_no_orig, reviewed=True)['errors']))
        good = [judge(g, review=review(g)) for g in self.gs]
        self.assertTrue(self.run_check(good, reviewed=True)['ok'])

    def test_review_outdated_after_rejudging(self):
        # the analyst re-judged the group for new pairs; the old review must not count
        old = [judge(g, review=dict(review(g), pairs_hash='before')) for g in self.gs]
        res = self.run_check(old, reviewed=True)
        self.assertFalse(res['ok'])
        self.assertEqual(sum(len(v) for v in res['unreviewed'].values()), 4)
        rows = commutelib.resolve(self.c, old)
        self.assertEqual({r['review_status'] for r in rows}, {''})

    def test_unknown_fields_rejected(self):
        g = self.gs[0]
        typo = judge(g, overides=[dict(judge(g), pair_id=g['pairs'][0]['pair_id'])])
        res = self.run_check([typo] + [judge(x) for x in self.gs[1:]])
        self.assertFalse(res['ok'])
        self.assertTrue(any('overides' in e for e in res['errors']))

    def test_malformed_types_do_not_crash(self):
        g = self.gs[0]
        bad = [dict(judge(g), group_id=['x']),
               judge(self.gs[1], overrides=[dict(judge(self.gs[1]), pair_id=['y'])]),
               judge(self.gs[2], review='looks fine'),
               judge(self.gs[3], review={'status': 'fixed', 'note': '', 'pairs_hash': self.gs[3]['pairs_hash'],
                                         'orig': 'commutes'})]
        res = self.run_check(bad, reviewed=True)
        self.assertFalse(res['ok'])
        self.assertTrue(res['errors'])
        commutelib.resolve(self.c, bad)


def review(g, status='confirmed', **kw):
    return dict({'status': status, 'note': '', 'pairs_hash': g['pairs_hash']}, **kw)


class Report(unittest.TestCase):
    def setUp(self):
        self.c = commutelib.build_candidates('app', MAIN)
        self.by_pair = {}
        for g in groups_of(self.c):
            (p,) = g['pairs']
            self.by_pair[(p['a']['key'], p['a']['n'], p['b']['key'], p['b']['n'])] = g

    def judgments(self, fix=False):
        g1, g2 = self.by_pair[('k1', 1, 'k1', 1)], self.by_pair[('k1', 1, 'k2', 1)]
        g3, g4 = self.by_pair[('k2', 2, 'k2', 2)], self.by_pair[('k2', 2, 'k5', 1)]
        j1 = judge(g1, 'commutes', pattern='increment', review=review(g1))
        if fix:
            j1['review'] = review(g1, 'fixed', note='relative update', orig={'verdict': 'conflicts'})
        return [j1, judge(g2, 'disjoint-columns', columns='qty vs. name', review=review(g2)),
                judge(g3, 'commutes', pattern='fresh-key-insert', review=review(g3)),
                judge(g4, 'unclear', review=review(g4))]

    def test_counts_cp_cv_cc_rate(self):
        rows = commutelib.resolve(self.c, self.judgments())
        s = commutelib.summarize('app', self.c, rows, 'reviewed')
        self.assertEqual((s['conflicting_pairs'], s['pairs_column_conflict'], s['pairs_commuting'],
                          s['pairs_unclear']), (4, 3, 2, 1))
        self.assertEqual(s['commute_rate_pct'], 66.7)
        self.assertEqual(s['commute_rate_excl_fresh_key_insert_pct'], 33.3)
        self.assertEqual((s['commuting_increment'], s['commuting_fresh_key_insert']), (1, 1))
        self.assertEqual(list(s), commutelib.SUMMARY_FIELDS)

    def test_every_column_has_a_meaning(self):
        notes = commutelib.column_notes()
        self.assertEqual([n['column'] for n in notes if n['file'] == 'commute_summary.csv'], commutelib.SUMMARY_FIELDS)
        self.assertEqual([n['column'] for n in notes if n['file'] == 'commute_pairs.csv'], commutelib.PAIR_FIELDS)
        self.assertTrue(all(n['meaning'].strip() for n in notes))
        self.assertEqual(len(set(commutelib.SUMMARY_FIELDS)), len(commutelib.SUMMARY_FIELDS))

    def test_override_wins(self):
        js = self.judgments()
        g = self.by_pair[('k1', 1, 'k1', 1)]
        js[0]['overrides'] = [dict(judge(g), pair_id=g['pairs'][0]['pair_id'])]
        rows = {r['pair_id']: r for r in commutelib.resolve(self.c, js)}
        r = rows[g['pairs'][0]['pair_id']]
        self.assertEqual((r['verdict'], r['conflict_type'], r['overridden']), ('conflicts', 'read-write', True))

    def test_fix_rate_and_analyst_verdict(self):
        rows = commutelib.resolve(self.c, self.judgments(fix=True))
        s = commutelib.summarize('app', self.c, rows, 'reviewed')
        self.assertEqual((s['statement_pairs_reviewed'], s['statement_pairs_fixed_by_reviewer'],
                          s['reviewer_fix_rate_pct']), (4, 1, 25.0))
        fixed = [r for r in rows if r['review_status'] == 'fixed']
        self.assertEqual([(r['verdict'], r['analyst_verdict']) for r in fixed], [('commutes', 'conflicts')])
        self.assertEqual(list(rows[0]), commutelib.PAIR_FIELDS)

    def test_combine_total(self):
        s = commutelib.summarize('app', self.c, commutelib.resolve(self.c, self.judgments()), 'reviewed')
        t = commutelib.combine([s, s])
        self.assertEqual((t['app'], t['conflicting_pairs'], t['pairs_commuting'], t['commute_rate_pct']),
                         ('TOTAL', 8, 4, 66.7))


class Guard(unittest.TestCase):
    def guard(self, agent, tool, tool_input):
        payload = json.dumps({'agent_type': agent, 'tool_name': tool, 'tool_input': tool_input, 'cwd': ROOT})
        env = dict(os.environ, CLAUDE_PROJECT_DIR=ROOT)
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'guard_paths.py')], input=payload,
                           capture_output=True, text=True, env=env)
        return r.returncode

    def test_guard_allows_commute_files(self):
        for agent in ('java-tx-commute-analyst', 'java-tx-commute-reviewer'):
            with self.subTest(agent=agent):
                ok = os.path.join(ROOT, 'reviews', 'macrozheng_mall', 'commute', 'oms_order.json')
                self.assertEqual(self.guard(agent, 'Write', {'file_path': ok}), 0)
                bad = os.path.join(ROOT, 'reviews', 'macrozheng_mall', 'tx', 'x.json')
                self.assertEqual(self.guard(agent, 'Write', {'file_path': bad}), 2)
                self.assertEqual(self.guard(agent, 'Bash', {'command': 'python3 tools/commute_check.py macrozheng_mall'}), 0)
                self.assertEqual(self.guard(agent, 'Bash', {'command': 'python3 tools/commute_pairs.py macrozheng_mall'}), 2)
                self.assertEqual(self.guard(agent, 'Bash', {'command': 'cat x > reviews/a/commute/t.json'}), 2)

    def test_tx_reviewer_unchanged(self):
        self.assertEqual(self.guard('java-tx-reviewer', 'Bash', {'command': 'python3 tools/review_batch.py check b'}), 0)
        self.assertEqual(self.guard('java-tx-reviewer', 'Bash', {'command': 'python3 tools/commute_check.py app'}), 2)


if __name__ == '__main__':
    unittest.main()
