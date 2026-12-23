"""The cache prices are written twice, in plugin/hooks/guard.ts (the band's figure) and in cc_token_audit.py (the audit): they must agree."""
import os
import re
import unittest

import cc_token_audit

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'guard.ts')
_ROW = r"\[\s*'([a-z0-9-]+)'\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*\]"


def guard_prices():
    """(PRICES in order as (key, write1h, read), SONNET5, HAIKU55_LONG) read from guard.ts."""
    with open(GUARD, encoding='utf-8') as f:
        src = f.read()
    named = {m[1]: (m[2], float(m[3]), float(m[4])) for m in re.finditer(r'const (\w+): Row = ' + _ROW, src)}
    body = re.search(r'const PRICES: Row\[\] = \[(.*?)\n\]', src, re.S)[1]
    rows = [named[m[2]] if m[2] else (m[3], float(m[4]), float(m[5])) for m in re.finditer(r'((\w+)|' + _ROW + ')', body)
            if m[2] is None or m[2] in named]
    return rows, named['SONNET5'], named['HAIKU55_LONG']


def first(rows, model, fallback):
    return next((r for r in rows if r[0] in model), fallback)


class PricesTest(unittest.TestCase):
    def test_guard_and_the_audit_price_the_cache_the_same(self):
        rows, sonnet5, haiku_long = guard_prices()
        self.assertGreater(len(rows), 5)
        audit = [(k, p[2], p[3]) for k, p in cc_token_audit.PRICES]
        audit_default = next((k, p[2], p[3]) for k, p in cc_token_audit.PRICES if k == 'sonnet-5')
        # every model either side names, and one neither knows, gets the same 1-hour write and read price
        for model in {k for k, *_ in rows} | {k for k, *_ in audit} | {'claude-unknown-9'}:
            with self.subTest(model=model):
                self.assertEqual(first(rows, model, sonnet5)[1:], first(audit, model, audit_default)[1:])
        self.assertEqual(haiku_long[1:], (cc_token_audit.HAIKU55_LONG[2], cc_token_audit.HAIKU55_LONG[3]))

    def test_fable_and_mythos_5_2_and_5_1_have_their_own_price(self):
        # 'fable-5' would otherwise catch claude-fable-5-2 and price its cache reads at $1 instead of $0.20
        rows, sonnet5, _ = guard_prices()
        audit = [(k, p) for k, p in cc_token_audit.PRICES]
        for model, read, full in (('claude-fable-5-2', .2, (8, 10, 16, .2, 40)), ('claude-mythos-5-2', .2, (8, 10, 16, .2, 40)),
                                  ('claude-fable-5-1', .25, (10, 12.5, 20, .25, 50)), ('claude-mythos-5-1', .25, (10, 12.5, 20, .25, 50))):
            with self.subTest(model=model):
                self.assertEqual(first(rows, model, sonnet5)[2], read)
                self.assertEqual(next(p for k, p in audit if k in model), full)

    def test_a_newer_version_of_a_known_model_is_not_priced_as_the_older_one_in_silence(self):
        price = cc_token_audit.price
        self.assertEqual(price('claude-opus-5-6', 1), ((4, 5, 8, .2, 20), True))
        self.assertEqual(price('claude-sonnet-5-6', 1), ((2, 2.5, 4, .1, 10), True))
        for model in ('claude-opus-5-7', 'claude-opus-5-7-20270101', 'claude-opus-5-7[1m]'):
            self.assertEqual(price(model, 1), ((4, 5, 8, .2, 20), False), model)  # the newest opus we know
        for model in ('claude-opus-5-5-20261001', 'claude-opus-5-5[1m]', 'claude-opus-5-20260101', 'claude-haiku-4-5'):
            self.assertTrue(price(model, 1)[1], model)

    def test_a_newer_family_member_is_guessed_by_its_family_not_as_sonnet(self):
        price = cc_token_audit.price
        self.assertEqual(price('claude-haiku-5-6', 5000), ((.1, .125, .2, .01, .5), False))
        self.assertEqual(price('claude-haiku-6', 200_000), (cc_token_audit.HAIKU55_LONG, False))
        self.assertEqual(price('claude-opus-6', 1), ((4, 5, 8, .2, 20), False))
        self.assertEqual(price('claude-sonnet-6', 1), ((2, 2.5, 4, .1, 10), False))
        self.assertEqual(price('claude-unknown-9', 1), (cc_token_audit.SON5, False))


if __name__ == '__main__':
    unittest.main()
