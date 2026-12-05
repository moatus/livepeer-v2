"""Counted funded settlement agrees with ordinary ticket replay."""
import copy
import json
from pathlib import Path
import unittest
from reference import Ledger, Parameters


class CountedFaces(unittest.TestCase):
    def test_equivalence_and_guards(self):
        doc = json.loads((Path(__file__).resolve().parent.parent /
                          'vectors/october-main-text-v9.json').read_text())
        parameters = Parameters.from_strings(doc['parameters'])
        # Odd faces expose flooring before multiplication; exercise both pots.
        base = Ledger({}, parameters)
        base.apply(dict(step='register', action='register', round='1', node='N'))
        base.apply(dict(step='share', action='set_fee_share', round='1', node='N', kept_millionths='333333'))
        base.apply(dict(step='fund', action='fund', round='1', payer='P', node='N',
                        deposit_micro_usdc='8', earmark_micro_usdc='100'))
        face = dict(step='pay', action='redeem', round='2', created_round='1',
                    payer='P', node='N', face_micro_usdc='7')
        tickets = ['a', 'b', 'c', 'd']
        singles, counted = copy.deepcopy(base), copy.deepcopy(base)
        for ticket in tickets:
            singles.apply({**face, 'ticket': ticket})
        counted.apply_funded_faces(face, tickets)
        self.assertEqual(counted.result(), singles.result())
        self.assertEqual(counted.tickets, singles.tickets)
        self.assertEqual(counted.used, singles.used)
        for read, args in [('round_fees', (2,)), ('minted_total', ()),
                           ('future_stake', (30,)), ('staying_by_holder', ()),
                           ('node_part_totals', ()), ('part_holders', ('N', 1))]:
            self.assertEqual(getattr(counted, read)(*args), getattr(singles, read)(*args))
        for release_node in (None, 'N'):
            pending = copy.deepcopy(base)
            request = dict(step='request', action='request_release', round='1', payer='P', amount_micro_usdc='1')
            if release_node:
                request['node'] = release_node
            pending.apply(request)
            before = pending.result()
            with self.assertRaisesRegex(ValueError, 'pending release'):
                pending.apply_funded_faces(face, tickets)
            self.assertEqual(before, pending.result())
        for amount in ('30', '109'):
            with self.assertRaisesRegex(ValueError, 'fully funded'):
                base.apply_funded_faces({**face, 'face_micro_usdc': amount}, tickets)
        with self.assertRaisesRegex(ValueError, 'already used'):
            counted.apply_funded_faces(face, tickets)


if __name__ == '__main__':
    unittest.main()
